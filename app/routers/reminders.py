"""Vaccine reminder APIs."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import audit, reminders, sms
from .. import security as sec
from ..database import get_db

router = APIRouter(tags=["reminders"], dependencies=[Depends(sec.needs_database)])
person = sec.allow_roles("farmer", "paravet")


def sms_is_on(db: Session, user: sec.User) -> bool:
    return bool(db.execute(text("SELECT sms FROM notify.settings WHERE role = :r AND user_id = :u"),
                           {"r": user.role, "u": user.id}).scalar())


@router.get("/reminders")
def my_reminders(db: Session = Depends(get_db), user: sec.User = Depends(person)):
    """Vaccines due in the next 7 days or overdue, and whether you get SMS about them."""
    items = reminders.due_for(db, user.role, user.id)
    return {"count": len(items), "sms": sms_is_on(db, user), "reminders": items}


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sms: StrictBool


@router.put("/reminders/settings")
def change_settings(body: Settings, db: Session = Depends(get_db), user: sec.User = Depends(person)):
    """Switch your own SMS reminders on or off. They are off until you ask for them."""
    sec.limit(db, f"write:{user.role}:{user.id}", 60, 60)
    db.execute(text("INSERT INTO notify.settings (role, user_id, sms) VALUES (:r, :u, :s) "
                    "ON CONFLICT (role, user_id) DO UPDATE SET sms = excluded.sms, changed_at = clock_timestamp()"),
               {"r": user.role, "u": user.id, "s": body.sms})
    db.commit()
    return {"sms": body.sms}


@router.get("/admin/reminders")
def preview(db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """Who would get an SMS now, and what it would say. Nothing is sent."""
    people = reminders.waiting(db)
    return {"waiting": len(people), "sms_left_today": reminders.left_to_send(db), "people": [
        {"name": p["name"], "role": p["role"], "phone": f"******{p['phone'][-4:]}", "text": p["text"]} for p in people]}


@router.post("/admin/reminders/send")
def send_now(db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """Sends up to 10 waiting reminders. Pressing it twice never sends the same one twice."""
    if not sms.ready():
        raise HTTPException(503, "SMS is not set up on this server.")
    sec.limit(db, f"reminders:{admin.id}", 10, 60)
    result = reminders.send(db)
    if result["sent"] or result["failed"]:
        audit.write(db, admin.id, "alert", "vaccinations", None,
                    f"vaccine reminders: {result['sent']} sent, {result['failed']} failed")
        db.commit()
    return result
