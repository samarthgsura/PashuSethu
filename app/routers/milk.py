"""Daily milk entry: one row per animal per day. A sudden drop in milk is often the first sign that an animal is sick."""
from datetime import date, timedelta
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import security as sec
from ..database import get_db
from ..records import Day, Id, Refused, find_animal, india_today
from .livestock import Limit, PathId, farmer_only, get_animal, save

router = APIRouter(tags=["milk"], dependencies=[Depends(sec.needs_database)])

# Row Level Security already hides other people's rows. This says it a second time, like every other API here. It also starts
# from the person's own animals: otherwise PostgreSQL would ask "is this one mine?" for every animal in the state.
MINE = {"admin": "true",
        "farmer": "m.animal_id = ANY (ARRAY(SELECT animal_id FROM animals WHERE farmer_id = :me)) AND m.farmer_id = :me",
        "paravet": "m.animal_id = ANY (ARRAY(SELECT animal_id FROM paravet_care WHERE paravet_id = :me))"}

def find_drops(db: Session, user: sec.User, limit: int, only: str = "", **values) -> list[dict]:
    """The worst ones are picked first. Names are then looked up for those few, not for every animal."""
    rows = db.execute(text(f"""
        SELECT m.animal_id, a.species, a.ear_tag, f.name AS owner, f.phone AS owner_phone, m.check_date AS day,
               m.litres::float AS litres, m.usual::float AS usual, m.percent
        FROM (SELECT * FROM notify.milk_drop m WHERE {MINE[user.role]} {only} ORDER BY m.percent DESC, m.animal_id LIMIT :n) m
        JOIN animals a USING (animal_id, farmer_id) JOIN farmers f USING (farmer_id) ORDER BY m.percent DESC, m.animal_id"""),
        {"me": user.id, "n": limit, **values})
    return [dict(r._mapping) for r in rows]


class MilkEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    animal_id: Id
    litres: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False, description="Total for the day")]
    eating: Optional[StrictBool] = Field(None, description="Is it eating normally?")
    fever: Optional[StrictBool] = None


class MilkDay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: Optional[Day] = Field(None, description="Empty = today")
    entries: Annotated[list[MilkEntry], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def each_animal_once(self):
        if len({e.animal_id for e in self.entries}) < len(self.entries):
            raise ValueError("The same animal is in the list twice.")
        return self


@router.put("/milk")
def save_milk(body: MilkDay, db: Session = Depends(get_db), user: sec.User = Depends(farmer_only)):
    """A farmer saves the day's milk for one animal or the whole herd. Saving the same day again corrects it.

    All entries are saved, or none. `drops` lists the animals that gave at least 30% less than usual."""
    day = body.day or india_today()

    def work():
        for e in sorted(body.entries, key=lambda e: e.animal_id):
            cow = find_animal(db, user, e.animal_id)
            if db.execute(text("SELECT status FROM animals WHERE animal_id = :a"), {"a": e.animal_id}).scalar() != "active":
                raise Refused("not_active", f"Animal {e.animal_id} is sold or dead.")
            db.execute(text("""
                INSERT INTO daily_checkins (farmer_id, animal_id, check_date, milk_total_litres, eating, fever)
                VALUES (:f, :a, :d, :m, :e, :v)
                ON CONFLICT (animal_id, check_date) DO UPDATE
                SET milk_total_litres = excluded.milk_total_litres, eating = excluded.eating, fever = excluded.fever"""),
                {"f": cow.farmer_id, "a": cow.animal_id, "d": day, "m": e.litres, "e": e.eating, "v": e.fever})
    save(db, user, work)
    ids = [e.animal_id for e in body.entries]
    return {"day": day, "saved": len(ids),
            "drops": find_drops(db, user, len(ids), "AND m.check_date = :d AND m.animal_id = ANY(:ids)", d=day, ids=ids)}


@router.get("/milk/drops")
def milk_drops(limit: Limit = 50, db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """Animals whose newest milk (today or yesterday) is at least 30% below their usual, worst first.

    Usual = the average of the 7 days before, with at least 3 entries. It is a sign to check the animal, not a diagnosis."""
    rows = find_drops(db, user, limit)
    return {"count": len(rows), "drops": rows}


@router.get("/milk")
def read_milk(animal_id: Optional[Annotated[int, Query(ge=1, le=2_147_483_647)]] = None,
              days: Annotated[int, Query(ge=1, le=365, description="How many days, today included")] = 30,
              on: Annotated[Optional[date], Query(description="Only this day")] = None, limit: Limit = 100,
              db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """Milk entries you may see, newest day first. With animal_id you also get the average per entered day."""
    if animal_id:
        get_animal(db, user, animal_id)  # 404 for somebody else's animal
    today = india_today()
    values = {"me": user.id, "a": animal_id, "start": on or today - timedelta(days=days - 1), "stop": on or today}
    where = f"{MINE[user.role]} AND m.check_date BETWEEN :start AND :stop AND (CAST(:a AS int) IS NULL OR m.animal_id = :a)"
    rows = [dict(r._mapping) for r in db.execute(text(f"""
        SELECT m.checkin_id, m.animal_id, m.check_date AS day, m.milk_total_litres::float AS litres, m.eating, m.fever
        FROM daily_checkins m WHERE {where} ORDER BY m.check_date DESC, m.animal_id LIMIT :n"""), {**values, "n": limit})]
    answer = {"count": len(rows), "entries": rows}
    if animal_id:
        answer["average"] = db.execute(text(f"SELECT round(avg(m.milk_total_litres), 1)::float FROM daily_checkins m WHERE {where}"), values).scalar()
    return answer


@router.delete("/milk/{checkin_id}")
def remove_milk(checkin_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(farmer_only)):
    """Remove a wrong entry, for example one for the wrong animal."""
    def work():
        if not db.execute(text("DELETE FROM daily_checkins WHERE checkin_id = :i AND farmer_id = :me RETURNING 1"),
                          {"i": checkin_id, "me": user.id}).scalar():
            raise Refused("not_found", "Entry not found.")
    save(db, user, work)
    return {"deleted": checkin_id}
