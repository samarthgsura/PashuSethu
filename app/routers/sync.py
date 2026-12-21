"""Offline sync for the phone apps. Version 1.

push: the phone sends what it saved while offline, many records at once. Each record gets its own answer.
pull: the phone gets only what changed since its last sync (its "cursor"), a page at a time.
"""
import base64
import gzip
import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import security as sec
from ..access import allowed
from ..database import get_db
from ..devices import SignedRequest, phone_user, signed_request
from ..models import Animal
from ..records import (CLASHES, DATA, AnimalCheck, AnimalEdit, Id, Refused, ReportIn, TreatmentIn, VaccinationIn, add_report,
                       add_treatment, add_vaccination, check_animal, delete_record, edit_animal, one_writer_at_a_time, words)
from ..share import AnimalShare, share_animal

router = APIRouter(prefix="/v1/sync", tags=["offline sync"], dependencies=[Depends(sec.needs_database)])

MAX_OPERATIONS = 100
MAX_DEVICES = 3


# ---------- What a phone may send ----------
class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op_id: uuid.UUID  # made once by the phone, and kept the same on every retry


class AddVaccination(Operation, VaccinationIn):
    type: Literal["vaccination.add"]


class AddTreatment(Operation, TreatmentIn):
    type: Literal["treatment.add"]


class AddReport(Operation, ReportIn):
    type: Literal["health_report.add"]


class EditAnimal(Operation, AnimalEdit):
    type: Literal["animal.edit"]
    animal_id: Id


class CheckAnimal(Operation, AnimalCheck):
    type: Literal["animal.check"]
    animal_id: Id


class ShareAnimal(Operation, AnimalShare):
    type: Literal["animal.share"]


class DeleteRecord(Operation):
    type: Literal["record.delete"]
    table: Literal["vaccinations", "treatments", "health_reports"]
    record_id: Id
    base_version: Id


OPERATION = TypeAdapter(Annotated[Union[AddVaccination, AddTreatment, AddReport, EditAnimal, CheckAnimal, ShareAnimal,
                                        DeleteRecord],
                                  Field(discriminator="type")])


# ---------- Which changes a phone may get ----------
MINE = {"farmer": "r.farmer_id = :u",
        "paravet": "EXISTS (SELECT 1 FROM paravet_care c WHERE c.animal_id = r.animal_id "
                   "AND c.farmer_id = r.farmer_id AND c.paravet_id = :u)"}


# ---------- Saving one operation ----------
HANDLERS = {"vaccination.add": add_vaccination, "treatment.add": add_treatment, "health_report.add": add_report,
            "animal.edit": edit_animal, "animal.check": check_animal, "animal.share": share_animal,
            "record.delete": delete_record}


def save(db: Session, asked: SignedRequest, raw: object) -> dict:
    """One operation = one transaction. The record and its receipt are saved together, or neither is."""
    op_id = raw.get("op_id") if isinstance(raw, dict) else None
    answer = {"op_id": op_id[:64] if isinstance(op_id, str) else None}
    try:
        op = OPERATION.validate_python(raw)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"] if p not in HANDLERS)
        return {**answer, "status": "rejected", "code": "bad_data", "reason": f"{where or 'record'}: {first['msg']}"[:200]}
    user, me = asked.user, {"r": asked.user.role, "u": asked.user.id, "o": op.op_id}
    body_hash = hashlib.sha256(op.model_dump_json().encode()).hexdigest()
    try:
        one_writer_at_a_time(db)
        old = db.execute(text("SELECT body_hash, result FROM sync.operations "
                              "WHERE role = :r AND user_id = :u AND op_id = :o"), me).first()
        if old:
            if old.body_hash != body_hash:
                raise Refused("op_id_reused", "This op_id was used for something else.")
            db.commit()
            return {**answer, **old.result, "duplicate": True}
        table, record_id = HANDLERS[op.type](db, user, op)
        row = db.execute(text("SELECT version, changed_at FROM sync.records WHERE table_name = :t AND record_id = :i"),
                         {"t": table, "i": record_id}).one()
        result = {"status": "applied", "table": table, "record_id": record_id, "version": row.version,
                  "saved_at": row.changed_at.isoformat()}
        db.execute(text("INSERT INTO sync.operations (role, user_id, op_id, device_id, body_hash, result) "
                        "VALUES (:r, :u, :o, :d, :h, CAST(:j AS jsonb))"),
                   {**me, "d": asked.device_id, "h": body_hash, "j": json.dumps(result)})
        db.commit()
        return {**answer, **result, "duplicate": False}
    except Refused as e:
        db.rollback()
        return {**answer, **e.answer}
    except IntegrityError as e:
        db.rollback()
        code, reason = CLASHES.get(e.orig.diag.constraint_name, ("not_allowed", "The database refused this record."))
        return {**answer, "status": "rejected", "code": code, "reason": reason}


# ---------- Devices ----------
class NewDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: words(60)
    public_key: Annotated[str, Field(max_length=64, description="Ed25519 public key, base64")]


@router.post("/devices", status_code=201)
def register_device(body: NewDevice, request: Request, db: Session = Depends(get_db),
                    user: sec.User = Depends(phone_user)):
    """Do this right after login. A stolen login can't add a new phone later, because it is too old."""
    sec.limit(db, f"device:{user.role}:{user.id}", 10, 60 * 60)
    claims = sec.read_jwt(request.cookies.get(sec.cookie_name(), ""), "session")
    if claims["iat"] < time.time() - 10 * 60:
        raise HTTPException(403, "Please log in again to add this phone.")
    try:
        key = base64.b64decode(body.public_key, validate=True)
        Ed25519PublicKey.from_public_bytes(key)
    except ValueError:
        raise HTTPException(400, "The public key is not valid.")
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"devices:{user.role}:{user.id}"})
    if db.execute(text("SELECT count(*) FROM sync.devices WHERE role = :r AND user_id = :u"),
                  {"r": user.role, "u": user.id}).scalar() >= MAX_DEVICES:
        raise HTTPException(409, f"You already have {MAX_DEVICES} phones. Remove one first.")
    device_id = uuid.uuid4()
    added = db.execute(text("INSERT INTO sync.devices (device_id, role, user_id, name, public_key) "
                            "VALUES (:d, :r, :u, :n, :k) ON CONFLICT (public_key) DO NOTHING RETURNING 1"),
                       {"d": device_id, "r": user.role, "u": user.id, "n": body.name, "k": key}).scalar()
    db.commit()
    if not added:
        raise HTTPException(409, "This key is already registered. Make a new one.")
    return {"device_id": device_id, "name": body.name}


@router.get("/devices")
def my_devices(db: Session = Depends(get_db), user: sec.User = Depends(phone_user)):
    rows = db.execute(text("SELECT device_id, name, created_at, last_sync FROM sync.devices "
                           "WHERE role = :r AND user_id = :u ORDER BY created_at"), {"r": user.role, "u": user.id})
    return {"devices": [dict(r._mapping) for r in rows]}


@router.delete("/devices/{device_id}")
def remove_device(device_id: uuid.UUID, request: Request, db: Session = Depends(get_db),
                  user: sec.User = Depends(phone_user)):
    """Lost phone: it can't sync any more, and every other login of yours is ended."""
    gone = db.execute(text("DELETE FROM sync.devices WHERE device_id = :d AND role = :r AND user_id = :u RETURNING 1"),
                      {"d": device_id, "r": user.role, "u": user.id}).scalar()
    if not gone:
        raise HTTPException(404, "Phone not found.")
    sec.end_other_sessions(request, db, user)
    db.commit()
    return {"removed": device_id}


# ---------- Push and pull ----------
EXAMPLE = {"operations": [{"op_id": "3f0e6f0e-2a55-4c39-9d0b-5a2f6c1b7e11", "type": "vaccination.add",
                           "animal_id": 1, "vaccine_id": 2, "given_on": "2026-12-15"}]}


@router.post("/push", openapi_extra={"requestBody": {"required": True,
                                                     "content": {"application/json": {"example": EXAMPLE}}}})
def push(asked: SignedRequest = Depends(signed_request), db: Session = Depends(get_db)):
    """Send up to 100 offline records. Safe to repeat: a record that is already saved is never saved twice."""
    try:
        body = json.loads(asked.body)
        operations = body["operations"]
        if set(body) != {"operations"} or not isinstance(operations, list):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise HTTPException(422, 'Send {"operations": [...]}.')
    if not 1 <= len(operations) <= MAX_OPERATIONS:
        raise HTTPException(422, f"Send 1 to {MAX_OPERATIONS} operations at a time.")
    return {"schema_version": 1, "results": [save(db, asked, raw) for raw in operations]}


@router.get("/pull")
def pull(request: Request, cursor: int = Query(0, ge=0, le=9_000_000_000_000_000),
         limit: int = Query(200, ge=1, le=500),
         asked: SignedRequest = Depends(signed_request), db: Session = Depends(get_db)):
    """Only what changed after `cursor`. Save the rows and the new cursor together, then ask again while has_more."""
    user = asked.user
    newest = db.execute(text("SELECT COALESCE(max(seq), 0) FROM sync.records")).scalar_one()
    if cursor > newest:  # the server went back to an older backup
        raise HTTPException(410, "Start again from cursor 0.")
    rows = db.execute(text(f"""
        SELECT r.table_name, r.record_id, r.version, r.seq, r.deleted, r.changed_at, {DATA} AS data
        FROM sync.records r WHERE r.seq > :c AND r.seq <= :top AND {MINE[user.role]}
        ORDER BY r.seq LIMIT :n"""), {"c": cursor, "top": newest, "u": user.id, "n": limit + 1}).all()
    more, rows = len(rows) > limit, rows[:limit]
    page = {"schema_version": 1, "server_time": datetime.now(timezone.utc),
            "cursor": rows[-1].seq if more else newest, "has_more": more,
            "changes": [{"table": r.table_name, "record_id": r.record_id, "version": r.version, "deleted": r.deleted,
                         "changed_at": r.changed_at, "data": r.data} for r in rows]}
    if not more:
        # The phone deletes every animal that is not in this list: given away, or no longer in this paravet's care.
        page["animal_ids"] = db.scalars(allowed(select(Animal.animal_id), Animal, user)
                                        .order_by(Animal.animal_id)).all()
        page["vaccines"] = [dict(v._mapping) for v in db.execute(
            text("SELECT vaccine_id, disease, repeat_months FROM vaccines ORDER BY vaccine_id"))]
        db.execute(text("UPDATE sync.devices SET last_sync = clock_timestamp() WHERE device_id = :d"),
                   {"d": asked.device_id})
        db.commit()
    body = json.dumps(jsonable_encoder(page), separators=(",", ":"), ensure_ascii=False).encode()
    headers = {"Vary": "Accept-Encoding"}
    if len(body) > 1000 and "gzip" in request.headers.get("accept-encoding", "").lower():
        body, headers["Content-Encoding"] = gzip.compress(body, 6), "gzip"
    return Response(body, media_type="application/json", headers=headers)
