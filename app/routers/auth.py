"""Login: OTP by SMS for farmers and paravets, password + authenticator app for admins."""
import hmac
import secrets
from typing import Annotated, Literal, Optional

import pyotp
import segno
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, sms
from .. import security as sec
from ..database import get_db
from ..models import Farmer, Paravet, Village

OTP_MINUTES, OTP_TRIES = 5, 3
BAD_CODE = "That code is wrong or has expired."

MFA_SECONDS = 5 * 60

router = APIRouter(prefix="/auth", tags=["login"], dependencies=[Depends(sec.needs_database)])

Phone = Annotated[str, Field(max_length=20, examples=["9876512345"]), AfterValidator(sec.clean_phone)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]


class StrictModel(BaseModel):
    """Refuses any field we did not ask for."""
    model_config = ConfigDict(extra="forbid")


class OtpRequest(StrictModel):
    phone: Phone
    role: Literal["farmer", "paravet"] = "farmer"
    purpose: Literal["login", "signup"] = "login"


class OtpVerify(OtpRequest):
    otp: Annotated[str, Field(pattern=r"^[0-9]{6}$")]
    name: Optional[Name] = Field(None, description="Only for signup")
    village_id: Optional[int] = Field(None, ge=1, le=2_147_483_647, description="Only for signup")

    @model_validator(mode="after")
    def signup_needs_name(self):
        if self.purpose == "signup" and not self.name:
            raise ValueError("Enter your name.")
        return self


class AdminLogin(StrictModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=3, max_length=100)]
    password: Annotated[str, Field(min_length=1, max_length=128)]


class MfaCode(StrictModel):
    code: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class PasswordChange(StrictModel):
    current_password: Annotated[str, Field(min_length=1, max_length=128)]
    new_password: Annotated[str, Field(min_length=1, max_length=128)]


def mfa_cookie() -> str:
    return sec.cookie_name() + "_mfa"


def find_account(db: Session, role: str, phone: str):
    model = Farmer if role == "farmer" else Paravet
    return db.scalar(select(model).where(model.phone == phone))


@router.post("/otp/request", status_code=202)
def request_otp(body: OtpRequest, request: Request, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Send a 6-digit code. Says so if the number has no account yet (login) or already has one (signup)."""
    if not sms.ready():
        raise HTTPException(503, "SMS is not set up on this server.")
    # This also limits how many numbers a stranger can check for an account.
    sec.limit(db, f"otp:ip:{sec.client_ip(request)}", 10, 15 * 60)
    exists = find_account(db, body.role, body.phone) is not None
    if body.purpose == "login" and not exists:
        raise HTTPException(404, f"This number doesn't have a {body.role} account. Please create an account first.")
    if body.purpose == "signup" and exists:
        raise HTTPException(409, f"This number already has a {body.role} account. Please log in.")

    otp = f"{secrets.randbelow(1_000_000):06d}"
    sec.limit(db, f"otp:phone:{body.phone}", 3, 30 * 60)
    sec.limit(db, "otp:everyone", 200, 24 * 3600)  # caps the daily SMS bill
    db.execute(text("""
        INSERT INTO auth.otp_challenges (phone, role, purpose, otp_hash, expires_at)
        VALUES (:p, :r, :u, :h, clock_timestamp() + make_interval(mins => :m))
        ON CONFLICT (phone, role, purpose) DO UPDATE
        SET otp_hash = excluded.otp_hash, attempts = 0, expires_at = excluded.expires_at"""),
        {"p": body.phone, "r": body.role, "u": body.purpose, "m": OTP_MINUTES,
         "h": sec.hash_otp(body.phone, body.role, body.purpose, otp)})
    db.commit()
    tasks.add_task(sms.send_sms, body.phone,
                   f"PashuSetu code: {otp}. Valid for {OTP_MINUTES} minutes. Do not share it with anyone.")
    return {"message": f"We sent a code to this number. It works for {OTP_MINUTES} minutes."}


@router.post("/otp/verify")
def verify_otp(body: OtpVerify, request: Request, response: Response, db: Session = Depends(get_db)):
    """Check the code. For signup, the account is created only now, after the phone is proven."""
    given = sec.hash_otp(body.phone, body.role, body.purpose, body.otp)
    sec.limit(db, f"verify:ip:{sec.client_ip(request)}", 30, 15 * 60)
    if body.purpose == "signup" and body.village_id and db.get(Village, body.village_id) is None:
        raise HTTPException(400, "That village doesn't exist.")

    # Use up one try in a single step BEFORE comparing, so many guesses at once can't beat the limit.
    key = {"p": body.phone, "r": body.role, "u": body.purpose}
    stored = db.execute(text("""
        UPDATE auth.otp_challenges SET attempts = attempts + 1
        WHERE phone = :p AND role = :r AND purpose = :u
          AND attempts < :most AND expires_at > clock_timestamp()
        RETURNING otp_hash"""), {**key, "most": OTP_TRIES}).scalar()
    db.commit()
    if stored is None or not hmac.compare_digest(stored, given):
        raise HTTPException(400, BAD_CODE)
    used = db.execute(text("DELETE FROM auth.otp_challenges WHERE phone = :p AND role = :r AND purpose = :u "
                           "AND otp_hash = :h RETURNING 1"), {**key, "h": stored}).scalar()
    if not used:  # someone else used the same code a moment ago
        db.rollback()
        raise HTTPException(400, BAD_CODE)

    account = find_account(db, body.role, body.phone)
    if body.purpose == "signup":
        if account:
            db.commit()
            raise HTTPException(409, "This number already has an account. Please log in.")
        account = (Farmer if body.role == "farmer" else Paravet)(
            name=body.name, phone=body.phone, village_id=body.village_id)
        db.add(account)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "This number already has an account. Please log in.")
    elif account is None:
        db.commit()
        raise HTTPException(400, BAD_CODE)

    name = account.name
    if body.role == "paravet":
        db.flush()
        db.refresh(account)
        if account.status != "active":
            pending = account.status == "pending"
            db.commit()
            if body.purpose == "signup":
                response.status_code = 202
                return {"logged_in": False, "message": "Registered. An admin must approve you before you can log in."}
            raise HTTPException(403, "Waiting for admin approval." if pending else "This account is blocked.")
        user_id = account.paravet_id
    else:
        user_id = account.farmer_id
    sec.start_session(request, response, db, body.role, user_id)
    return {"logged_in": True, "role": body.role, "id": user_id, "name": name}


@router.post("/admin/login")
def admin_login(body: AdminLogin, request: Request, response: Response, db: Session = Depends(get_db)):
    """Step 1 of 2. A right password does NOT log you in: it only lets you try the authenticator code."""
    sec.limit(db, f"admin:ip:{sec.client_ip(request)}", 10, 15 * 60)
    sec.limit(db, f"admin:email:{body.email}", 10, 15 * 60)
    admin = db.execute(text("SELECT admin_id, name, password_hash FROM admins WHERE lower(email) = :e"),
                       {"e": body.email}).first()
    if not sec.check_password(admin.password_hash if admin else None, body.password):
        raise HTTPException(401, "Wrong email or password.")
    db.execute(text("DELETE FROM auth.rate_limits WHERE key = :k"), {"k": f"admin:email:{body.email}"})
    secret = sec.start_mfa_setup(db, admin.admin_id)  # also commits
    sec.put_cookie(response, mfa_cookie(), sec.make_jwt("mfa", str(admin.admin_id), secrets.token_urlsafe(16),
                                                        MFA_SECONDS), MFA_SECONDS)
    if secret is None:
        return {"logged_in": False, "next": "code"}
    uri = pyotp.TOTP(secret).provisioning_uri(name=body.email, issuer_name="PashuSetu")
    return {"logged_in": False, "next": "setup", "secret": secret,
            "qr": segno.make(uri).svg_data_uri(scale=5, light="#fff")}


@router.post("/admin/mfa")
def admin_mfa(body: MfaCode, request: Request, response: Response, db: Session = Depends(get_db)):
    """Step 2 of 2: the 6-digit code from the authenticator app. The first right code also finishes setup."""
    claims = sec.read_jwt(request.cookies.get(mfa_cookie(), ""), "mfa")
    if claims is None:
        raise HTTPException(401, "Enter your email and password first.")
    admin_id = int(claims["sub"])
    sec.limit(db, f"mfa:admin:{admin_id}", 5, 15 * 60)
    name = db.execute(text("SELECT name FROM admins WHERE admin_id = :i"), {"i": admin_id}).scalar()
    result = sec.use_mfa_code(db, admin_id, body.code) if name else None
    if result is None:
        if name:
            audit.write(db, admin_id, "mfa_failed", "admins", admin_id)  # someone knows the password: worth noting
            db.commit()
        raise HTTPException(401, "That code is wrong or was already used. Wait for the next one.")
    if result == "setup":
        audit.write(db, admin_id, "mfa_setup", "admins", admin_id)
    audit.write(db, admin_id, "login", "admins", admin_id)
    db.execute(text("DELETE FROM auth.rate_limits WHERE key = :k"), {"k": f"mfa:admin:{admin_id}"})
    sec.start_session(request, response, db, "admin", admin_id)
    sec.drop_cookie(response, mfa_cookie())
    return {"logged_in": True, "role": "admin", "id": admin_id, "name": name}


@router.post("/admin/password")
def change_password(body: PasswordChange, request: Request, response: Response, db: Session = Depends(get_db),
                    user: sec.User = Depends(sec.admin_only)):
    """Change your own password. Every login of yours is ended, on all devices."""
    sec.limit(db, f"password:admin:{user.id}", 5, 15 * 60)
    admin = db.execute(text("SELECT email, password_hash FROM admins WHERE admin_id = :i"), {"i": user.id}).one()
    if not sec.check_password(admin.password_hash, body.current_password):
        raise HTTPException(401, "The current password is wrong.")
    try:
        sec.check_new_password(body.new_password, user.name, admin.email)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if body.new_password == body.current_password:
        raise HTTPException(400, "Choose a different password.")
    db.execute(text("UPDATE admins SET password_hash = :h WHERE admin_id = :i"),
               {"h": sec.hash_password(body.new_password), "i": user.id})
    db.execute(text("DELETE FROM auth.sessions WHERE role = 'admin' AND user_id = :i"), {"i": user.id})
    audit.write(db, user.id, "password", "admins", user.id)
    db.commit()
    sec.drop_cookie(response, sec.cookie_name())
    return {"logged_in": False, "message": "Password changed. Please log in again."}


@router.get("/me")
def me(user: sec.User = Depends(sec.current_user)):
    """Who am I logged in as?"""
    return user


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    sec.end_session(request, db)
    db.commit()
    sec.drop_cookie(response, sec.cookie_name())
    sec.drop_cookie(response, mfa_cookie())
    return {"logged_in": False}
