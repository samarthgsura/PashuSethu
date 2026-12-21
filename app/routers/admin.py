"""Admin console APIs: approve paravets and read the audit log. Admins only, after both login steps."""
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import audit
from ..database import get_db
from ..models import Admin, AuditLog, Paravet, Village
from ..security import User, admin_only, needs_database

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(needs_database), Depends(admin_only)])

Id = Annotated[int, Path(ge=1, le=2_147_483_647)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200,
                                          pattern=r"^[^\x00-\x1f\x7f]*$")]

# decision -> (status it must have now, status it gets)
MOVES = {"approve": (("pending", "blocked"), "active"),
         "reject": (("pending",), "blocked"),
         "block": (("active",), "blocked")}


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject", "block"]
    reason: Optional[Reason] = None

    @model_validator(mode="after")
    def bad_news_needs_a_reason(self):
        if self.decision != "approve" and not self.reason:
            raise ValueError("Give a reason.")
        return self


@router.get("/paravets")
def list_paravets(status: Literal["pending", "active", "blocked"] = "pending",
                  limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    """Paravets by status. 'pending' is the approval queue, oldest first."""
    rows = db.execute(select(Paravet, Village.name).outerjoin(Village, Village.village_id == Paravet.village_id)
                      .where(Paravet.status == status).order_by(Paravet.paravet_id).limit(limit)).all()
    return {"status": status, "count": len(rows), "paravets": [
        {"paravet_id": p.paravet_id, "name": p.name, "phone": p.phone, "cadre": p.cadre,
         "village": village, "status": p.status} for p, village in rows]}


@router.post("/paravets/{paravet_id}/decision")
def decide(paravet_id: Id, body: Decision, db: Session = Depends(get_db), admin: User = Depends(admin_only)):
    """Approve, reject or block. The change and its audit entry are one transaction: both are saved, or neither."""
    paravet = db.scalar(select(Paravet).where(Paravet.paravet_id == paravet_id)
                        .with_for_update().execution_options(populate_existing=True))  # second admin waits here
    if paravet is None:
        raise HTTPException(404, "Paravet not found")
    allowed_from, new_status = MOVES[body.decision]
    if paravet.status not in allowed_from:
        raise HTTPException(409, f"Can't {body.decision}: this paravet is already {paravet.status}.")
    old_status, paravet.status = paravet.status, new_status
    if body.decision == "approve":
        paravet.approved_by = admin.id
    else:
        db.execute(text("DELETE FROM auth.sessions WHERE role = 'paravet' AND user_id = :i"), {"i": paravet_id})
    db.flush()
    audit.write(db, admin.id, body.decision, "paravets", paravet_id, body.reason)
    if body.decision == "approve" and paravet.village_id:  # animals waiting in this village have a paravet now
        db.execute(text("SELECT auth.find_paravets(:v)"), {"v": paravet.village_id})
    db.commit()
    return {"paravet_id": paravet_id, "from": old_status, "status": new_status}


@router.get("/audit-log")
def read_audit_log(limit: int = Query(50, ge=1, le=200),
                   before_id: Optional[int] = Query(None, ge=1, le=2_147_483_647, description="For the next page"),
                   db: Session = Depends(get_db)):
    """Who did what, newest first. There is no API to edit or delete entries, and the database refuses it too."""
    query = select(AuditLog, Admin.name).join(Admin, Admin.admin_id == AuditLog.admin_id)
    if before_id:
        query = query.where(AuditLog.log_id < before_id)
    rows = db.execute(query.order_by(AuditLog.log_id.desc()).limit(limit)).all()
    return {"count": len(rows), "entries": [
        {"log_id": e.log_id, "admin": name, "action": e.action, "table": e.table_name, "record_id": e.record_id,
         "details": e.details, "at": e.created_at} for e, name in rows]}


@router.get("/audit-log/verify")
def verify_audit_log(db: Session = Depends(get_db)):
    """Checks every entry's seal, to show that nobody has changed the diary."""
    return audit.verify(db)
