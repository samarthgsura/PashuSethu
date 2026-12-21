"""Animal, vaccination and paravet APIs, for when the app is online. Offline sync saves through the same rules."""
from datetime import date
from types import SimpleNamespace
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from .. import security as sec
from ..access import allowed
from ..database import get_db
from ..models import Animal, Farmer, Paravet, ParavetCare, Vaccination, Vaccine
from ..records import (CLASHES, AnimalCheck, AnimalEdit, Id, Refused, VaccinationIn, add_vaccination, check_animal,
                       delete_record, edit_animal,
                       india_today, one_writer_at_a_time)

router = APIRouter(dependencies=[Depends(sec.needs_database)])
PathId = Annotated[int, Path(ge=1, le=2_147_483_647)]
AfterId = Annotated[int, Query(ge=0, le=2_147_483_647, description="For the next page: the last id you got")]
Limit = Annotated[int, Query(ge=1, le=200)]
farmer_only, paravet_only = sec.allow_roles("farmer"), sec.allow_roles("paravet")
CODES = {"not_found": 404, "not_allowed": 403}  # every other refusal is 409


def save(db: Session, user: sec.User, work):
    """One transaction: everything in `work` is saved, or nothing is."""
    sec.limit(db, f"write:{user.role}:{user.id}", 60, 60)
    try:
        one_writer_at_a_time(db)
        result = work()
        db.commit()
        return result
    except Refused as e:
        db.rollback()
        a = e.answer
        detail = a["reason"] if a["status"] == "rejected" else {
            "message": a["reason"], "server_version": a["server_version"], "server_copy": a["server_copy"]}
        raise HTTPException(CODES.get(a["code"], 409), detail)
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, CLASHES.get(e.orig.diag.constraint_name, ("", "The database refused this record."))[1])


def undo(db: Session, user: sec.User, table: str, record_id: int) -> None:
    """Deletes a record its writer made by mistake. Phones that sync later remove it too."""
    def work():
        version = db.execute(text("SELECT version FROM sync.records WHERE table_name = :t AND record_id = :i"),
                             {"t": table, "i": record_id}).scalar()
        return delete_record(db, user, SimpleNamespace(table=table, record_id=record_id, base_version=version or 0))
    save(db, user, work)


def show(db: Session, rows) -> list[dict]:
    """rows: (animal, owner's name). All versions are read in one query."""
    ids = [cow.animal_id for cow, _ in rows]
    versions = dict(db.execute(text("SELECT record_id, version FROM sync.records WHERE table_name = 'animals' "
                                    "AND record_id = ANY(:ids)"), {"ids": ids}).all())
    checkers = dict(db.execute(text("SELECT a.animal_id, p.name FROM animals a JOIN paravets p ON p.paravet_id = a.checked_by "
                                    "WHERE a.animal_id = ANY(:ids)"), {"ids": ids}).all())
    return [{"animal_id": cow.animal_id, "ear_tag": cow.ear_tag, "species": cow.species, "status": cow.status,
             "name": cow.name, "sex": cow.sex, "born_on": cow.born_on,
             "checked": cow.checked_at is not None, "checked_at": cow.checked_at, "checked_by": checkers.get(cow.animal_id),
             "farmer_id": cow.farmer_id, "owner": owner, "version": versions[cow.animal_id]} for cow, owner in rows]


def get_animal(db: Session, user: sec.User, animal_id: int):
    """Someone else's animal gives the same 404 as a missing one."""
    row = db.execute(allowed(select(Animal, Farmer.name).join(Farmer, Farmer.farmer_id == Animal.farmer_id)
                             .where(Animal.animal_id == animal_id), Animal, user)
                     .execution_options(populate_existing=True)).first()
    if row is None:
        raise HTTPException(404, "Animal not found")
    return row


def carers(db: Session, cow) -> list[dict]:
    """The active paravets who look after this animal."""
    return [dict(p._mapping) for p in db.execute(
        text("SELECT p.paravet_id, p.name, p.phone, p.cadre FROM paravet_care c JOIN paravets p USING (paravet_id) "
             "WHERE c.animal_id = :a AND c.farmer_id = :f AND p.status = 'active' ORDER BY p.name"),
        {"a": cow.animal_id, "f": cow.farmer_id})]


# ---------- Animals ----------
class NewAnimal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    species: Literal["cow", "buffalo", "goat", "sheep"]
    name: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40,
                                                    pattern=r"^[^\x00-\x1f\x7f]*$")]] = None
    sex: Optional[Literal["female", "male"]] = None
    born_on: Optional[date] = Field(None, description="Birth date, roughly is fine")

    @field_validator("born_on")
    @classmethod
    def not_future(cls, day):
        if day is not None and not date(1990, 1, 1) <= day <= india_today():
            raise ValueError("The birth date can't be in the future.")
        return day


@router.get("/animals", tags=["animals"])
def list_animals(status: Optional[Literal["active", "sold", "dead"]] = None,
                 ear_tag: Optional[Annotated[str, Query(pattern=r"^[0-9]{1,12}$", description="All or the first digits")]] = None,
                 without_paravet: Annotated[bool, Query(description="Only animals nobody looks after. Admins only")] = False,
                 checked: Annotated[Optional[bool], Query(description="false = only animals waiting for a paravet's check")] = None,
                 after_id: AfterId = 0, limit: Limit = 50,
                 db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """Farmers get their own animals, paravets the ones in their care, admins all."""
    query = allowed(select(Animal, Farmer.name).join(Farmer, Farmer.farmer_id == Animal.farmer_id)
                    .where(Animal.animal_id > after_id), Animal, user)
    if status:
        query = query.where(Animal.status == status)
    if ear_tag:
        query = query.where(Animal.ear_tag.startswith(ear_tag))
    if without_paravet:  # the same rule as the number on the dashboard
        if user.role != "admin":
            raise HTTPException(403, "Only an admin can use this filter.")
        query = query.where(Animal.status == "active", ~select(ParavetCare).join(Paravet, Paravet.paravet_id == ParavetCare.paravet_id).where(
            ParavetCare.animal_id == Animal.animal_id, ParavetCare.farmer_id == Animal.farmer_id, Paravet.status == "active").exists())
    if checked is not None:
        query = query.where(Animal.checked_at.is_not(None) if checked else Animal.checked_at.is_(None))
    rows = db.execute(query.order_by(Animal.animal_id).limit(limit)).all()
    return {"count": len(rows), "animals": show(db, rows)}


@router.post("/animals", status_code=201, tags=["animals"])
def add_animal(body: NewAnimal, db: Session = Depends(get_db), user: sec.User = Depends(farmer_only)):
    """A farmer adds their own animal. The owner is always the person logged in. A paravet of the farmer's village gets it
    at once, to check it and link the ear tag. "paravets" is empty when the village has none, or is not chosen yet."""
    def work():
        new_id = db.execute(
            text("INSERT INTO animals (farmer_id, species, name, sex, born_on) VALUES (:f, :s, :n, :x, :b) RETURNING animal_id"),
            {"f": user.id, "s": body.species, "n": body.name, "x": body.sex, "b": body.born_on}).scalar_one()
        db.execute(text("SELECT auth.find_paravets(village_id, farmer_id, :a) FROM farmers WHERE farmer_id = :f"),
                   {"a": new_id, "f": user.id})
        return new_id
    new_id = save(db, user, work)
    cow, owner = get_animal(db, user, new_id)
    return {**show(db, [(cow, owner)])[0], "paravets": carers(db, cow)}


@router.get("/animals/{animal_id}", tags=["animals"])
def one_animal(animal_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """One animal, with the paravets who look after it."""
    cow, owner = get_animal(db, user, animal_id)
    return {**show(db, [(cow, owner)])[0], "paravets": carers(db, cow)}


@router.patch("/animals/{animal_id}", tags=["animals"])
def change_animal(animal_id: PathId, body: AnimalEdit, db: Session = Depends(get_db),
                  user: sec.User = Depends(sec.allow_roles("farmer", "paravet"))):
    """Mark as sold or dead, or link a new ear tag (paravets only). 409 if someone changed it after you opened it."""
    save(db, user, lambda: edit_animal(db, user, SimpleNamespace(animal_id=animal_id, **body.model_dump())))
    return show(db, [get_animal(db, user, animal_id)])[0]


@router.post("/animals/{animal_id}/check", tags=["animals"])
def check(animal_id: PathId, body: AnimalCheck, db: Session = Depends(get_db), user: sec.User = Depends(paravet_only)):
    """At the animal, scan the tag on its ear. A new animal gets this tag; a tagged one must match. Offline: sync "animal.check"."""
    save(db, user, lambda: check_animal(db, user, SimpleNamespace(animal_id=animal_id, ear_tag=body.ear_tag)))
    return show(db, [get_animal(db, user, animal_id)])[0]


# ---------- Vaccinations ----------
@router.get("/vaccines", tags=["vaccinations"], dependencies=[Depends(sec.current_user)])
def list_vaccines(db: Session = Depends(get_db)):
    """The vaccine menu, and how many months each one lasts."""
    return {"vaccines": [{"vaccine_id": v.vaccine_id, "disease": v.disease, "repeat_months": v.repeat_months}
                         for v in db.scalars(select(Vaccine).order_by(Vaccine.vaccine_id))]}


def vaccination_rows(user: sec.User):
    return allowed(select(Vaccination, Vaccine.disease, Paravet.name)
                   .join(Vaccine, Vaccine.vaccine_id == Vaccination.vaccine_id)
                   .join(Paravet, Paravet.paravet_id == Vaccination.paravet_id), Vaccination, user)


def show_dose(row) -> dict:
    v, disease, paravet = row
    return {"vaccination_id": v.vaccination_id, "animal_id": v.animal_id, "vaccine": disease, "given_on": v.given_on,
            "next_due": v.next_due, "paravet": paravet, "batch": v.batch, "dose_ml": v.dose_ml}


@router.get("/vaccinations", tags=["vaccinations"])
def list_vaccinations(animal_id: Optional[Annotated[int, Query(ge=1, le=2_147_483_647)]] = None,
                      after_id: AfterId = 0, limit: Limit = 50,
                      db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """Doses given to the animals you may see."""
    query = vaccination_rows(user).where(Vaccination.vaccination_id > after_id)
    if animal_id:
        query = query.where(Vaccination.animal_id == animal_id)
    rows = db.execute(query.order_by(Vaccination.vaccination_id).limit(limit)).all()
    return {"count": len(rows), "vaccinations": [show_dose(r) for r in rows]}


@router.post("/vaccinations", status_code=201, tags=["vaccinations"])
def give_vaccine(body: VaccinationIn, db: Session = Depends(get_db), user: sec.User = Depends(paravet_only)):
    """Record a dose. The server fills in the owner, the paravet and the next due date."""
    _, new_id = save(db, user, lambda: add_vaccination(db, user, body))
    return show_dose(db.execute(vaccination_rows(user).where(Vaccination.vaccination_id == new_id)).one())


@router.delete("/vaccinations/{vaccination_id}", tags=["vaccinations"])
def remove_vaccination(vaccination_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(paravet_only)):
    """Undo a wrong entry. Only the paravet who wrote it can."""
    undo(db, user, "vaccinations", vaccination_id)
    return {"deleted": vaccination_id}


# ---------- Paravets ----------
@router.get("/paravets/me", tags=["paravets"])
def my_profile(db: Session = Depends(get_db), user: sec.User = Depends(paravet_only)):
    """The paravet's own profile, with today's numbers."""
    row = db.execute(text("""
        SELECT p.paravet_id, p.name, p.phone, p.cadre, v.name AS village,
            (SELECT count(*) FROM paravet_care c WHERE c.paravet_id = p.paravet_id) AS animals_in_care,
            (SELECT count(*) FROM vaccinations d WHERE d.paravet_id = p.paravet_id) AS doses_given,
            (SELECT count(*) FROM notify.newest_dose d JOIN paravet_care c USING (animal_id, farmer_id)
             WHERE c.paravet_id = p.paravet_id AND d.next_due <= :today) AS doses_due
        FROM paravets p LEFT JOIN villages v USING (village_id) WHERE p.paravet_id = :i"""), {"i": user.id, "today": india_today()}).one()
    return dict(row._mapping)


class Care(BaseModel):
    model_config = ConfigDict(extra="forbid")
    animal_id: Id


@router.post("/admin/paravets/{paravet_id}/animals", status_code=201, tags=["paravets"])
def assign_animal(paravet_id: PathId, body: Care, db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """Put an animal in a paravet's care. Until then the paravet can't see it."""
    def work():
        if db.execute(text("SELECT status FROM paravets WHERE paravet_id = :p FOR SHARE"), {"p": paravet_id}).scalar() != "active":
            raise Refused("not_found", "No approved paravet has this id.")
        farmer_id = db.execute(text("SELECT farmer_id FROM animals WHERE animal_id = :a"), {"a": body.animal_id}).scalar()
        if farmer_id is None:
            raise Refused("not_found", "Animal not found.")
        added = db.execute(text("INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_by) "
                                "VALUES (:a, :f, :p, :by) ON CONFLICT DO NOTHING RETURNING 1"),
                           {"a": body.animal_id, "f": farmer_id, "p": paravet_id, "by": admin.id}).scalar()
        if not added:
            raise Refused("already_assigned", "This animal is already in this paravet's care.")
        audit.write(db, admin.id, "assign", "paravet_care", f"{body.animal_id}-{farmer_id}-{paravet_id}")
    save(db, admin, work)
    return {"paravet_id": paravet_id, "animal_id": body.animal_id, "assigned": True}


@router.delete("/admin/paravets/{paravet_id}/animals/{animal_id}", tags=["paravets"])
def unassign_animal(paravet_id: PathId, animal_id: PathId, db: Session = Depends(get_db),
                    admin: sec.User = Depends(sec.admin_only)):
    """Take an animal out of a paravet's care. Old records keep the paravet's name."""
    def work():
        farmer_id = db.execute(text("DELETE FROM paravet_care WHERE paravet_id = :p AND animal_id = :a RETURNING farmer_id"),
                               {"p": paravet_id, "a": animal_id}).scalar()
        if farmer_id is None:
            raise Refused("not_found", "This animal is not in this paravet's care.")
        audit.write(db, admin.id, "delete", "paravet_care", f"{animal_id}-{farmer_id}-{paravet_id}")
    save(db, admin, work)
    return {"paravet_id": paravet_id, "animal_id": animal_id, "assigned": False}
