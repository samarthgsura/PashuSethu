"""Villages and outbreak alerts on the map (PostGIS). Distances are real metres on the globe."""
import json
import time
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import audit, outbreak_sms, sms
from .. import security as sec
from ..database import get_db
from ..records import Id, Refused, words
from .livestock import PathId, save

router = APIRouter(dependencies=[Depends(sec.needs_database)])
person = sec.allow_roles("farmer", "paravet")
Radius = Annotated[int, Field(ge=1, le=100, strict=True)]
Lat = Annotated[float, Field(ge=6, le=38, allow_inf_nan=False)]   # India
Lon = Annotated[float, Field(ge=68, le=98, allow_inf_nan=False)]

# ---------- Villages ----------
_first_page: dict = {}  # the plain village list changes rarely, so it is kept for a minute
CACHE_SECONDS = 60


@router.get("/villages", tags=["villages"])
def list_villages(q: Optional[Annotated[str, Query(min_length=1, max_length=50, description="First letters")]] = None,
                  lat: Optional[Annotated[float, Query(ge=6, le=38)]] = None,
                  lon: Optional[Annotated[float, Query(ge=68, le=98)]] = None,
                  limit: Annotated[int, Query(ge=1, le=200)] = 100,
                  db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """Villages by name, or the nearest ones if you send lat and lon."""
    if (lat is None) != (lon is None):
        raise HTTPException(422, "Send both lat and lon.")
    plain = q is None and lat is None and limit == 100
    if plain and _first_page.get("until", 0) > time.monotonic():
        return _first_page["answer"]
    near = "ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography"
    rows = db.execute(text(f"""
        SELECT village_id, name, ST_Y(location::geometry) AS lat, ST_X(location::geometry) AS lon
               {f", round((ST_Distance(location, {near}) / 1000)::numeric, 1)::float AS distance_km" if lat is not None else ""}
        FROM villages WHERE (CAST(:q AS text) IS NULL OR starts_with(lower(name), lower(:q)))
              {"AND location IS NOT NULL" if lat is not None else ""}
        ORDER BY {f"location <-> {near}" if lat is not None else "name"}, village_id LIMIT :n"""),
        {"q": q, "n": limit, **({"lat": lat, "lon": lon} if lat is not None else {})})
    answer = {"villages": [dict(r._mapping) for r in rows]}
    if plain:
        _first_page.update(answer=answer, until=time.monotonic() + CACHE_SECONDS)
    return answer


class NewVillage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: words(100)
    lat: Lat
    lon: Lon


@router.post("/admin/villages", status_code=201, tags=["villages"])
def add_village(body: NewVillage, db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """Put a village on the map. The same name within 2 km counts as the same village."""
    def work():
        spot = {"n": body.name, "lat": body.lat, "lon": body.lon}
        here = "ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography"
        if db.execute(text(f"SELECT 1 FROM villages WHERE lower(name) = lower(:n) AND ST_DWithin(location, {here}, 2000)"), spot).first():
            raise Refused("already_there", "This village is already on the map.")
        new_id = db.execute(text(f"INSERT INTO villages (name, location) VALUES (:n, {here}) RETURNING village_id"), spot).scalar_one()
        audit.write(db, admin.id, "edit", "villages", new_id, f"added {body.name}")
        return new_id
    new_id = save(db, admin, work)
    _first_page.clear()
    return {"village_id": new_id, **body.model_dump()}


class MyVillage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    village_id: Id


TABLE = {"farmer": ("farmers", "farmer_id"), "paravet": ("paravets", "paravet_id")}


@router.get("/me/village", tags=["villages"])
def my_village(db: Session = Depends(get_db), user: sec.User = Depends(person)):
    table, key = TABLE[user.role]
    row = db.execute(text(f"SELECT v.village_id, v.name FROM {table} p LEFT JOIN villages v USING (village_id) WHERE p.{key} = :i"),
                     {"i": user.id}).one()
    return dict(row._mapping)


@router.put("/me/village", tags=["villages"])
def set_my_village(body: MyVillage, db: Session = Depends(get_db), user: sec.User = Depends(person)):
    """Choose your own village, so you see the alerts near you. A farmer's animals that have no paravet go to one in the
    new village. A paravet choosing a village for the first time gets the animals there that have no paravet; moving to
    another village later does not, so nobody can collect farmers by changing village again and again."""
    table, key = TABLE[user.role]

    def work():
        if not db.execute(text("SELECT 1 FROM villages WHERE village_id = :v"), {"v": body.village_id}).first():
            raise Refused("not_found", "Village not found.")
        before = db.execute(text(f"SELECT village_id FROM {table} WHERE {key} = :i"), {"i": user.id}).scalar()
        db.execute(text(f"UPDATE {table} SET village_id = :v WHERE {key} = :i"), {"v": body.village_id, "i": user.id})
        if user.role == "farmer" or before is None:
            db.execute(text("SELECT auth.find_paravets(:v, :f)"), {"v": body.village_id, "f": user.id if user.role == "farmer" else None})
    save(db, user, work)
    return my_village(db, user)


# ---------- Outbreak alerts ----------
class Area(BaseModel):
    model_config = ConfigDict(extra="forbid")
    village_id: Id
    radius_km: Radius = 10


class NewAlert(Area):
    disease: words(30)
    sms: StrictBool = True  # also send an SMS to the people inside who switched SMS on


def circle(db: Session, area: Area) -> dict:
    """Who is inside the circle? The GiST index finds the villages without measuring every one."""
    centre = db.execute(text("SELECT name, location IS NOT NULL AS mapped FROM villages WHERE village_id = :v"),
                        {"v": area.village_id}).first()
    if centre is None:
        raise Refused("not_found", "Village not found.")
    if not centre.mapped:
        raise Refused("no_location", "This village has no place on the map yet.")
    place = {"v": area.village_id, "m": area.radius_km * 1000}
    inside = """WITH centre AS MATERIALIZED (SELECT location FROM villages WHERE village_id = :v),
                inside AS MATERIALIZED (SELECT v.village_id, v.name, ST_Distance(v.location, c.location) AS metres
                           FROM villages v, centre c WHERE ST_DWithin(v.location, c.location, :m))"""
    totals = db.execute(text(f"""{inside}
        SELECT (SELECT count(*) FROM inside) AS villages,
               (SELECT count(*) FROM farmers  JOIN inside USING (village_id)) AS farmers,
               (SELECT count(*) FROM paravets JOIN inside USING (village_id) WHERE status = 'active') AS paravets"""), place).one()
    animals = db.execute(text(f"""{inside}
        SELECT COALESCE(a.species, 'not set') AS species, count(*) AS n FROM animals a JOIN farmers USING (farmer_id)
        JOIN inside USING (village_id) WHERE a.status = 'active' GROUP BY 1 ORDER BY 1"""), place)
    nearest = db.execute(text(f"""{inside}
        SELECT village_id, name, round((metres / 1000)::numeric, 1)::float AS distance_km
        FROM inside ORDER BY metres, village_id LIMIT 50"""), place)
    return {"village": centre.name, "radius_km": area.radius_km, **totals._mapping,
            "animals": {r.species: r.n for r in animals}, "nearest_villages": [dict(r._mapping) for r in nearest]}


def answer(e: Refused) -> HTTPException:
    return HTTPException(404 if e.answer["code"] == "not_found" else 409, e.answer["reason"])


@router.get("/admin/outbreaks/preview", tags=["outbreaks"])
def preview(village_id: Annotated[int, Query(ge=1, le=2_147_483_647)], radius_km: Annotated[int, Query(ge=1, le=100)] = 10,
            db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """Who would be inside the circle. Nothing is saved."""
    try:
        return circle(db, Area(village_id=village_id, radius_km=radius_km))
    except Refused as e:
        raise answer(e)


@router.post("/admin/outbreaks", status_code=201, tags=["outbreaks"])
def raise_alert(body: NewAlert, db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """Raise an alert. Farmers and paravets inside the circle see it as soon as they open PashuSetu.
    Those who switched SMS on also get an SMS (the first 10 now; "Send SMS" on the alert sends the rest)."""
    def work():
        disease = db.execute(text("SELECT disease FROM vaccines WHERE lower(disease) = lower(:d)"), {"d": body.disease}).scalar()
        if disease is None:
            raise Refused("not_found", "Choose a disease from the vaccine list.")
        who = circle(db, body)
        new_id = db.execute(text("INSERT INTO outbreak_alerts (disease, village_id, radius_km, created_by) "
                                 "VALUES (:d, :v, :r, :a) RETURNING alert_id"),
                            {"d": disease, "v": body.village_id, "r": body.radius_km, "a": admin.id}).scalar_one()
        audit.write(db, admin.id, "alert", "outbreak_alerts", new_id, f"{disease}, {who['village']}, {body.radius_km} km"[:200])
        return {"alert_id": new_id, "disease": disease, **who}
    result = save(db, admin, work)
    if body.sms:
        result["sms"] = send_alert_sms(db, admin, result["alert_id"])
    return result


def send_alert_sms(db: Session, admin: sec.User, alert_id: int) -> dict:
    if not sms.ready():
        return {"error": "SMS is not set up on this server.", **outbreak_sms.summary(db, alert_id)}
    result = outbreak_sms.send(db, alert_id)
    if result["sent"] or result["failed"]:
        audit.write(db, admin.id, "alert", "outbreak_alerts", alert_id,
                    f"outbreak SMS: {result['sent']} sent, {result['failed']} failed")
        db.commit()
    return result


def open_alert(db: Session, alert_id: int) -> None:
    if not db.execute(text("SELECT 1 FROM outbreak_alerts WHERE alert_id = :a AND closed_at IS NULL"), {"a": alert_id}).scalar():
        raise HTTPException(404, "No open alert has this id.")


@router.get("/admin/outbreaks/{alert_id}/sms", tags=["outbreaks"])
def alert_sms(alert_id: PathId, db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """How many people inside got the SMS, and how many with SMS on are still waiting. Nothing is sent."""
    open_alert(db, alert_id)
    return outbreak_sms.summary(db, alert_id)


@router.post("/admin/outbreaks/{alert_id}/sms", tags=["outbreaks"])
def send_more_sms(alert_id: PathId, db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """Sends up to 10 more. Each person gets at most one SMS per alert, however often this is pressed."""
    open_alert(db, alert_id)
    if not sms.ready():
        raise HTTPException(503, "SMS is not set up on this server.")
    sec.limit(db, f"outbreak-sms:{admin.id}", 10, 60)
    return send_alert_sms(db, admin, alert_id)


class Closing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: words(150)


@router.post("/admin/outbreaks/{alert_id}/close", tags=["outbreaks"])
def close_alert(alert_id: PathId, body: Closing, db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """The outbreak is over. The alert stays in the database as history."""
    def work():
        if not db.execute(text("UPDATE outbreak_alerts SET closed_at = now() WHERE alert_id = :i AND closed_at IS NULL RETURNING 1"),
                          {"i": alert_id}).scalar():
            raise Refused("not_found", "No open alert has this id.")
        audit.write(db, admin.id, "edit", "outbreak_alerts", alert_id, f"closed: {body.reason}")
    save(db, admin, work)
    return {"alert_id": alert_id, "open": False}


# My places: my own village and, for a paravet, the villages of the animals in their care.
PLACES = {
    "farmer": "SELECT village_id, location FROM villages JOIN farmers USING (village_id) WHERE farmer_id = :u",
    "paravet": """SELECT village_id, location FROM villages JOIN paravets USING (village_id) WHERE paravet_id = :u
                  UNION SELECT village_id, location FROM paravet_care c JOIN farmers USING (farmer_id) JOIN villages USING (village_id)
                  WHERE c.paravet_id = :u"""}


def alerts_for(db: Session, user: sec.User, extra: str = "") -> list[dict]:
    """Open alerts, newest first. Admins get all of them, everybody else only the ones that reach their places."""
    columns = f"o.alert_id, o.disease, v.name AS village, o.radius_km, o.created_at AS since{extra}"
    if user.role == "admin":
        query = f"SELECT {columns} FROM outbreak_alerts o JOIN villages v USING (village_id) WHERE o.closed_at IS NULL"
    else:
        query = f"""WITH place AS MATERIALIZED ({PLACES[user.role]})
            SELECT {columns}, round((near.metres / 1000)::numeric, 1)::float AS distance_km FROM outbreak_alerts o JOIN villages v USING (village_id)
            CROSS JOIN LATERAL (SELECT min(ST_Distance(v.location, p.location)) AS metres FROM place p) near
            WHERE o.closed_at IS NULL AND near.metres <= o.radius_km * 1000"""
    rows = db.execute(text(query + " ORDER BY o.alert_id DESC LIMIT 100"), {} if user.role == "admin" else {"u": user.id})
    return [dict(r._mapping) for r in rows]


@router.get("/outbreaks", tags=["outbreaks"])
def my_alerts(db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """Open alerts that reach your village. A paravet also gets the ones near the animals in their care."""
    alerts = alerts_for(db, user)
    return {"count": len(alerts), "alerts": alerts}


# A circle of 33 points with 4 decimals (about 11 m): small enough for a slow phone, exact enough for an alert.
SHAPE = ", ST_AsGeoJSON(ST_Buffer(v.location, o.radius_km * 1000, 8)::geometry, 4) AS shape"


@router.get("/outbreaks/map", tags=["outbreaks"])
def alert_map(db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """The same alerts as circles in GeoJSON, ready to draw on a map."""
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": json.loads(a.pop("shape")), "properties": a} for a in alerts_for(db, user, SHAPE)]}
