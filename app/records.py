"""The rules for saving a record. The normal APIs and offline sync both use these, so they can never disagree."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import security as sec
from .access import allowed
from .models import Animal

INDIA = timezone(timedelta(hours=5, minutes=30))


def india_today() -> date:
    """The date in India, even when the server runs in another country."""
    return datetime.now(INDIA).date()


# ---------- Checking what was typed ----------
def happened(day: date) -> date:
    today = india_today()
    if not today - timedelta(days=365) <= day <= today:
        raise ValueError("The date must be within the last year and not in the future.")
    return day


def words(most: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=most,
                                            pattern=r"^[^\x00-\x1f\x7f]*$")]


Id = Annotated[int, Field(ge=1, le=2_147_483_647, strict=True)]
Day = Annotated[date, AfterValidator(happened)]


Batch = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30, pattern=r"^[^\x00-\x1f\x7f]*$")]
Dose = Annotated[Decimal, Field(gt=0, le=100, max_digits=5, decimal_places=2, allow_inf_nan=False)]


class VaccinationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    animal_id: Id
    vaccine_id: Id
    given_on: Day
    batch: Optional[Batch] = Field(None, description="Vaccine batch number, from the vial")
    dose_ml: Optional[Dose] = Field(None, description="Amount given, in mL")


class TreatmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    animal_id: Id
    medicine: words(100)
    treated_on: Day
    report_id: Optional[Id] = None


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    animal_id: Id
    symptoms: words(200)
    urgency: Literal["urgent", "can_wait"] = "can_wait"


class AnimalEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_version: Id  # the version the person was looking at
    status: Optional[Literal["active", "sold", "dead"]] = None
    ear_tag: Optional[Annotated[str, Field(pattern=r"^[0-9]{12}$")]] = None

    @model_validator(mode="after")
    def something_to_change(self):
        if self.status is None and self.ear_tag is None:
            raise ValueError("Nothing to change.")
        return self


class AnimalCheck(BaseModel):
    """The paravet, standing at the animal, scans the tag on its ear."""
    model_config = ConfigDict(extra="forbid")
    ear_tag: Annotated[str, Field(pattern=r"^[0-9]{12}$", description="The tag scanned on the animal's ear")]


# ---------- Reading a record ----------
# The live copy of a record, built by PostgreSQL in the same query that reads the change order.
DATA = """CASE r.table_name
    WHEN 'animals' THEN (SELECT jsonb_build_object('animal_id', a.animal_id, 'farmer_id', a.farmer_id, 'owner', f.name,
        'ear_tag', a.ear_tag, 'species', a.species, 'status', a.status, 'name', a.name, 'sex', a.sex, 'born_on', a.born_on,
        'village', vi.name, 'checked_at', a.checked_at)
        FROM animals a JOIN farmers f USING (farmer_id) LEFT JOIN villages vi ON vi.village_id = f.village_id
        WHERE a.animal_id = r.record_id)
    WHEN 'vaccinations' THEN (SELECT jsonb_build_object('animal_id', v.animal_id, 'vaccine_id', v.vaccine_id,
        'given_on', v.given_on, 'next_due', v.next_due, 'paravet', p.name, 'batch', v.batch, 'dose_ml', v.dose_ml)
        FROM vaccinations v JOIN paravets p USING (paravet_id) WHERE v.vaccination_id = r.record_id)
    WHEN 'treatments' THEN (SELECT jsonb_build_object('animal_id', t.animal_id, 'report_id', t.report_id,
        'medicine', t.medicine, 'treated_on', t.treated_on, 'paravet', p.name)
        FROM treatments t JOIN paravets p USING (paravet_id) WHERE t.treatment_id = r.record_id)
    WHEN 'health_reports' THEN (SELECT jsonb_build_object('animal_id', h.animal_id, 'symptoms', h.symptoms,
        'urgency', h.urgency, 'created_at', h.created_at)
        FROM health_reports h WHERE h.report_id = r.record_id)
END"""


# ---------- Saving ----------
def one_writer_at_a_time(db: Session) -> None:
    """Held until commit. Take it before reading a version, so two people can't both pass the check."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('pashusetu.sync'))"))


class Refused(Exception):
    def __init__(self, code: str, reason: str, status: str = "rejected", **extra):
        self.answer = {"status": status, "code": code, "reason": reason, **extra}


def find_animal(db: Session, user: sec.User, animal_id: int):
    """Somebody else's animal gives the same answer as a missing one."""
    cow = db.execute(allowed(select(Animal.animal_id, Animal.farmer_id).where(Animal.animal_id == animal_id),
                             Animal, user)).first()
    if cow is None:
        raise Refused("not_found", "Animal not found.")
    return cow


def only(user: sec.User, role: str) -> None:
    if user.role != role:
        raise Refused("not_allowed", f"Only a {role} can do this.")


def check_version(db: Session, table: str, record_id: int, base_version: int) -> None:
    row = db.execute(text(f"SELECT r.version, {DATA} AS data FROM sync.records r "
                          "WHERE r.table_name = :t AND r.record_id = :i"), {"t": table, "i": record_id}).one()
    if row.version != base_version:
        raise Refused("version_conflict", "Someone changed this first. Show the user both copies.", "conflict",
                      server_version=row.version, server_copy=row.data)


def add_vaccination(db: Session, user: sec.User, op):
    only(user, "paravet")
    cow = find_animal(db, user, op.animal_id)
    new_id = db.execute(text("""
        INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on, next_due, batch, dose_ml)
        SELECT :a, :f, vaccine_id, :p, CAST(:d AS date), (CAST(:d AS date) + make_interval(months => repeat_months))::date, :b, :m
        FROM vaccines WHERE vaccine_id = :v RETURNING vaccination_id"""),
        {"a": cow.animal_id, "f": cow.farmer_id, "p": user.id, "d": op.given_on, "v": op.vaccine_id,
         "b": op.batch, "m": op.dose_ml}).scalar()
    if new_id is None:
        raise Refused("not_found", "Vaccine not found.")
    return "vaccinations", new_id


def add_treatment(db: Session, user: sec.User, op):
    only(user, "paravet")
    cow = find_animal(db, user, op.animal_id)
    if op.report_id and not db.execute(text("SELECT 1 FROM health_reports WHERE report_id = :r AND animal_id = :a "
                                            "AND farmer_id = :f"),
                                       {"r": op.report_id, "a": cow.animal_id, "f": cow.farmer_id}).scalar():
        raise Refused("not_found", "That sick report is not about this animal.")
    return "treatments", db.execute(text("""
        INSERT INTO treatments (animal_id, farmer_id, paravet_id, report_id, treated_on, medicine)
        VALUES (:a, :f, :p, :r, :d, :m) RETURNING treatment_id"""),
        {"a": cow.animal_id, "f": cow.farmer_id, "p": user.id, "r": op.report_id, "d": op.treated_on,
         "m": op.medicine}).scalar_one()


def add_report(db: Session, user: sec.User, op):
    only(user, "farmer")
    cow = find_animal(db, user, op.animal_id)
    return "health_reports", db.execute(text("""
        INSERT INTO health_reports (animal_id, farmer_id, symptoms, urgency)
        VALUES (:a, :f, :s, :u) RETURNING report_id"""),
        {"a": cow.animal_id, "f": cow.farmer_id, "s": op.symptoms, "u": op.urgency}).scalar_one()


def edit_animal(db: Session, user: sec.User, op):
    find_animal(db, user, op.animal_id)
    if op.ear_tag:
        only(user, "paravet")
    check_version(db, "animals", op.animal_id, op.base_version)
    db.execute(text("UPDATE animals SET status = COALESCE(:s, status), ear_tag = COALESCE(:e, ear_tag) "
                    "WHERE animal_id = :a"), {"s": op.status, "e": op.ear_tag, "a": op.animal_id})
    return "animals", op.animal_id


def check_animal(db: Session, user: sec.User, op):
    """Not checked yet -> checked. An animal without a tag gets the scanned one. Checking twice changes nothing."""
    only(user, "paravet")
    find_animal(db, user, op.animal_id)  # only the animals in this paravet's care
    cow = db.execute(text("SELECT ear_tag, status, checked_at FROM animals WHERE animal_id = :a"), {"a": op.animal_id}).one()
    if cow.status != "active":
        raise Refused("not_active", "This animal is sold or dead.")
    if cow.ear_tag and cow.ear_tag != op.ear_tag:
        raise Refused("wrong_tag", "This is not the tag of this animal. Check that you are at the right animal.")
    if cow.checked_at is None:
        db.execute(text("UPDATE animals SET ear_tag = :e, checked_at = clock_timestamp(), checked_by = :p WHERE animal_id = :a"),
                   {"e": op.ear_tag, "p": user.id, "a": op.animal_id})
    return "animals", op.animal_id


DELETABLE = {"vaccinations": ("vaccination_id", "paravet_id", "paravet"),
             "treatments": ("treatment_id", "paravet_id", "paravet"),
             "health_reports": ("report_id", "farmer_id", "farmer")}


def delete_record(db: Session, user: sec.User, op):
    """Only the person who wrote a record can remove it. sync.records keeps a tombstone."""
    key, owner, role = DELETABLE[op.table]  # fixed names from above, never from the phone
    only(user, role)
    row = db.execute(text(f"SELECT animal_id FROM {op.table} WHERE {key} = :i AND {owner} = :u"),
                     {"i": op.record_id, "u": user.id}).first()
    if row is None:
        raise Refused("not_found", "Record not found, or someone else wrote it.")
    find_animal(db, user, row.animal_id)
    check_version(db, op.table, op.record_id, op.base_version)
    db.execute(text(f"DELETE FROM {op.table} WHERE {key} = :i"), {"i": op.record_id})
    return op.table, op.record_id


CLASHES = {"outbreak_open_once": ("already_open", "There is already an open alert for this disease and village."),
           "vaccinations_once_a_day": ("already_recorded", "This dose is already recorded for that day."),
           "animals_ear_tag_key": ("ear_tag_used", "That ear tag is already on another animal."),
           "animal_check": ("not_allowed", "Only a paravet who looks after this animal can check it, once."),
           "treatments_report_id_fkey": ("in_use", "A treatment was given for this report, so it can't be deleted.")}
