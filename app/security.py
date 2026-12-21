"""Login building blocks: hashing, strong passwords, authenticator codes, JWT sessions, rate limits, roles."""
import base64
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from .database import DEMO, get_db, tell_database
from .sms import is_dev

SESSION_SECONDS = {"farmer": 30 * 24 * 3600, "paravet": 30 * 24 * 3600, "admin": 8 * 3600}

# Argon2id, about 19 MB of memory per check; at most 4 checks at once so logins can't exhaust the server.
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
_hash_slots = threading.BoundedSemaphore(4)
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


@dataclass
class User:
    role: str
    id: int
    name: str


# ---------- phones, OTPs, passwords ----------
def clean_phone(raw: str) -> str:
    """'+91 98765 12345' -> '9876512345' (the form stored in farmers and paravets)."""
    match = re.fullmatch(r"(?:\+?91|0)?([6-9][0-9]{9})", re.sub(r"[\s-]", "", raw))
    if not match:
        raise ValueError("Enter a valid 10-digit Indian mobile number.")
    return match.group(1)


def auth_secret() -> bytes:
    secret = os.environ.get("AUTH_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(503, "Login is not set up: AUTH_SECRET is missing or too short.")
    return secret.encode()


def hash_otp(phone: str, role: str, purpose: str, otp: str) -> str:
    return hmac.new(auth_secret(), f"otp|{role}|{purpose}|{phone}|{otp}".encode(), hashlib.sha256).hexdigest()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


COMMON = ("password", "qwerty", "admin", "welcome", "letmein", "iloveyou", "pashusetu", "123456", "abcdef")


def check_new_password(password: str, name: str, email: str) -> None:
    """Raises ValueError unless the password is strong."""
    if not 12 <= len(password) <= 128:
        raise ValueError("Use 12 to 128 characters.")
    if not all(re.search(kind, password) for kind in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]")):
        raise ValueError("Use a small letter, a capital letter, a number and a symbol.")
    low = password.lower()
    personal = [w for w in re.split(r"[^a-z0-9]+", f"{name} {email.split('@')[0]}".lower()) if len(w) >= 4]
    if any(word in low for word in (*COMMON, *personal)) or len(set(low)) < 6:
        raise ValueError("That is too easy to guess. Avoid names, common words and repeated letters.")


def check_password(stored: str | None, password: str) -> bool:
    """Always does one full hash, so a wrong email takes as long as a wrong password."""
    with _hash_slots:
        try:
            _hasher.verify(stored or _DUMMY_HASH, password)
            return stored is not None
        except InvalidHashError:  # e.g. the demo placeholder hash
            try:
                _hasher.verify(_DUMMY_HASH, password)
            except VerificationError:
                pass
            return False
        except VerificationError:
            return False


# ---------- authenticator app (TOTP) ----------
def _derived_key(purpose: str) -> bytes:
    """A separate key for each job, all made from AUTH_SECRET."""
    return hmac.new(auth_secret(), f"key|{purpose}".encode(), hashlib.sha256).digest()


def _box() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_derived_key("mfa")))


def start_mfa_setup(db: Session, admin_id: int) -> str | None:
    """A fresh secret for an admin who has not finished setup, or None if they already use the app."""
    secret = pyotp.random_base32()
    saved = db.execute(text("""
        INSERT INTO auth.admin_mfa AS m (admin_id, secret_enc) VALUES (:a, :s)
        ON CONFLICT (admin_id) DO UPDATE SET secret_enc = excluded.secret_enc WHERE NOT m.confirmed
        RETURNING 1"""), {"a": admin_id, "s": _box().encrypt(secret.encode()).decode()}).scalar()
    db.commit()
    return secret if saved else None


def use_mfa_code(db: Session, admin_id: int, code: str) -> str | None:
    """None if the code is wrong or was used before. Otherwise 'setup' (first time) or 'ok'. Does not commit."""
    row = db.execute(text("SELECT secret_enc, confirmed FROM auth.admin_mfa WHERE admin_id = :a"),
                     {"a": admin_id}).first()
    if row is None:
        return None
    try:
        totp = pyotp.TOTP(_box().decrypt(row.secret_enc.encode()).decode())
    except InvalidToken:
        raise HTTPException(503, "AUTH_SECRET has changed. Reset the authenticator with set_admin_password.py.")
    now = int(time.time()) // 30
    for step in (now - 1, now, now + 1):  # allows a phone clock that is up to 30 seconds off
        if hmac.compare_digest(totp.generate_otp(step), code):
            fresh = db.execute(text("UPDATE auth.admin_mfa SET last_step = :s, confirmed = true "
                                    "WHERE admin_id = :a AND last_step < :s AND secret_enc = :e RETURNING 1"),
                               {"a": admin_id, "s": step, "e": row.secret_enc}).scalar()
            return ("ok" if row.confirmed else "setup") if fresh else None
    return None


# ---------- JWT ----------
ISSUER = "pashusetu"


def make_jwt(purpose: str, subject: str, jti: str, seconds: int) -> str:
    now = int(time.time())
    return jwt.encode({"iss": ISSUER, "aud": purpose, "sub": subject, "jti": jti, "iat": now, "exp": now + seconds},
                      _derived_key("jwt"), algorithm="HS256")


def read_jwt(token: str, purpose: str) -> dict | None:
    """Checks the signature, algorithm, issuer, purpose and expiry. Anything wrong gives None."""
    try:
        return jwt.decode(token, _derived_key("jwt"), algorithms=["HS256"], issuer=ISSUER, audience=purpose,
                          options={"require": ["iss", "aud", "sub", "jti", "iat", "exp"]})
    except jwt.InvalidTokenError:
        return None


# ---------- HTTPS ----------
def is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    behind_proxy = int(os.environ.get("TRUSTED_PROXY_HOPS") or 0) > 0
    return behind_proxy and request.headers.get("x-forwarded-proto", "").lower() == "https"


# ---------- rate limits ----------
def client_ip(request: Request) -> str:
    """Behind a proxy, set TRUSTED_PROXY_HOPS to how many proxies add to X-Forwarded-For. Default: trust none."""
    hops = int(os.environ.get("TRUSTED_PROXY_HOPS") or 0)
    chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if hops and len(chain) >= hops:
        return chain[-hops][:64]
    return request.client.host if request.client else "unknown"


def limit(db: Session, key: str, most: int, seconds: int) -> None:
    """Count this try in one atomic step, and stop with 429 once there are too many."""
    row = db.execute(text("""
        INSERT INTO auth.rate_limits AS r (key, hits, resets_at)
        VALUES (:key, 1, clock_timestamp() + make_interval(secs => :s))
        ON CONFLICT (key) DO UPDATE SET
            hits      = CASE WHEN r.resets_at <= clock_timestamp() THEN 1 ELSE r.hits + 1 END,
            resets_at = CASE WHEN r.resets_at <= clock_timestamp() THEN excluded.resets_at ELSE r.resets_at END
        RETURNING hits, GREATEST(1, ceil(extract(epoch FROM resets_at - clock_timestamp())))::int AS wait"""),
                     {"key": key[:160], "s": seconds}).one()
    db.commit()
    if row.hits > most:
        raise HTTPException(429, "Too many tries. Please wait and try again later.",
                            headers={"Retry-After": str(row.wait)})


# ---------- sessions ----------
def cookie_name() -> str:
    return "pashusetu" if is_dev() else "__Host-pashusetu"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def put_cookie(response: Response, name: str, value: str, seconds: int) -> None:
    response.set_cookie(name, value, max_age=seconds, path="/", httponly=True, secure=not is_dev(), samesite="strict")


def drop_cookie(response: Response, name: str) -> None:
    response.delete_cookie(name, path="/", httponly=True, secure=not is_dev(), samesite="strict")


def end_session(request: Request, db: Session) -> None:
    claims = read_jwt(request.cookies.get(cookie_name(), ""), "session")
    if claims:
        db.execute(text("DELETE FROM auth.sessions WHERE token_hash = :h"), {"h": _token_hash(claims["jti"])})


def end_other_sessions(request: Request, db: Session, user: User) -> None:
    claims = read_jwt(request.cookies.get(cookie_name(), ""), "session")
    db.execute(text("DELETE FROM auth.sessions WHERE role = :r AND user_id = :u AND token_hash <> :h"),
               {"r": user.role, "u": user.id, "h": _token_hash(claims["jti"])})


def start_session(request: Request, response: Response, db: Session, role: str, user_id: int) -> None:
    """A brand-new signed JWT every time. Its ID is also kept here, so logging out or blocking works at once."""
    end_session(request, db)
    for table, column in (("sessions", "expires_at"), ("otp_challenges", "expires_at"), ("rate_limits", "resets_at")):
        db.execute(text(f"DELETE FROM auth.{table} WHERE {column} < clock_timestamp()"))
    jti = secrets.token_urlsafe(32)
    db.execute(text("INSERT INTO auth.sessions (token_hash, role, user_id, expires_at) "
                    "VALUES (:h, :r, :u, clock_timestamp() + make_interval(secs => :s))"),
               {"h": _token_hash(jti), "r": role, "u": user_id, "s": SESSION_SECONDS[role]})
    db.commit()
    token = make_jwt("session", f"{role}:{user_id}", jti, SESSION_SECONDS[role])
    put_cookie(response, cookie_name(), token, SESSION_SECONDS[role])


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Who is asking? 401 if nobody is logged in. Checked on every request, so a blocked paravet is out at once."""
    if DEMO:  # only the made-up rows in demo.py can be reached here
        return User("admin", 0, "Demo")
    claims = read_jwt(request.cookies.get(cookie_name(), ""), "session")
    if claims:
        row = db.execute(text("""
            SELECT s.role, s.user_id, COALESCE(f.name, p.name, a.name) AS name
            FROM auth.sessions s
            LEFT JOIN farmers  f ON s.role = 'farmer'  AND f.farmer_id  = s.user_id
            LEFT JOIN paravets p ON s.role = 'paravet' AND p.paravet_id = s.user_id AND p.status = 'active'
            LEFT JOIN admins   a ON s.role = 'admin'   AND a.admin_id   = s.user_id
            WHERE s.token_hash = :h AND s.expires_at > clock_timestamp()"""), {"h": _token_hash(claims["jti"])}).first()
        if row and row.name is not None and claims["sub"] == f"{row.role}:{row.user_id}":
            tell_database(db, row.role, row.user_id)
            return User(row.role, row.user_id, row.name)
    raise HTTPException(401, "Please log in first.")


def allow_roles(*roles: str):
    """Role-based access: Depends(allow_roles("admin")) lets only those roles in."""
    def check(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, f"Only for: {', '.join(roles)}.")
        return user
    return check


admin_only = allow_roles("admin")


def needs_database() -> None:
    if DEMO:
        raise HTTPException(503, "This needs the database. This online demo shows sample data only.")
