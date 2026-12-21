"""Outbreak alerts on the map, Row Level Security, and the app's limited database account."""
import os
from pathlib import Path

import psycopg
import psycopg.errors as pg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.database import safe_url, tell_database
from conftest import DB_URL, must_fail

RAMESH, GEETHA, LAKSHMI = "9876512345", "9845067890", "9972011122"
APP_URL = os.environ["APP_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
# Demo villages: Hosahalli (1) and Gajanur (2) are about 8.9 km apart.


def phone_of(visitor, table, key, i):
    return visitor.db.execute(text(f"SELECT phone FROM {table} WHERE {key} = {i}")).scalar()


def as_person(visitor, role, i):
    table, key = {"farmer": ("farmers", "farmer_id"), "paravet": ("paravets", "paravet_id")}[role]
    visitor.cookies.clear()
    assert visitor.login(phone_of(visitor, table, key, i), role).status_code == 200
    return visitor


def raise_alert(api, village_id=1, radius_km=10, disease="FMD"):
    return api.post("/admin/outbreaks", json={"disease": disease, "village_id": village_id, "radius_km": radius_km})


# ---------- Distances ----------
def test_distance_is_in_real_kilometres(api):
    near = api.get("/villages", params={"lat": 13.93, "lon": 75.57}).json()["villages"]
    assert [v["name"] for v in near] == ["Hosahalli", "Gajanur"]
    assert near[0]["distance_km"] == 0 and 8.8 <= near[1]["distance_km"] <= 9.0


def test_circle_edge(api):
    inside = lambda km: api.get("/admin/outbreaks/preview", params={"village_id": 1, "radius_km": km}).json()["villages"]
    assert inside(8) == 1 and inside(9) == 2


def test_preview_counts_people_and_animals_and_saves_nothing(api):
    seen = api.get("/admin/outbreaks/preview", params={"village_id": 1, "radius_km": 10}).json()
    assert (seen["villages"], seen["farmers"], seen["paravets"]) == (2, 2, 1) and seen["animals"] == {"buffalo": 1, "cow": 2}
    api.db.execute(text("UPDATE animals SET status = 'dead' WHERE animal_id = 3"))
    assert "buffalo" not in api.get("/admin/outbreaks/preview", params={"village_id": 1, "radius_km": 10}).json()["animals"]
    assert api.get("/outbreaks").json()["count"] == 0


# ---------- Alerts ----------
def test_alert_reaches_only_the_people_inside(api):
    assert raise_alert(api, village_id=1, radius_km=5).status_code == 201
    api.db.execute(text("UPDATE farmers SET village_id = 1 WHERE farmer_id = 1"))
    api.db.execute(text("UPDATE farmers SET village_id = 2 WHERE farmer_id = 2"))
    mine = as_person(api, "farmer", 1).get("/outbreaks").json()
    assert mine["count"] == 1 and mine["alerts"][0]["village"] == "Hosahalli" and mine["alerts"][0]["distance_km"] == 0
    assert as_person(api, "farmer", 2).get("/outbreaks").json() == {"count": 0, "alerts": []}


def test_paravet_also_hears_about_the_animals_in_their_care(api):
    api.db.execute(text("UPDATE paravets SET village_id = NULL WHERE paravet_id = 1"))
    api.db.execute(text("UPDATE farmers SET village_id = 1 WHERE farmer_id = 1"))
    raise_alert(api, village_id=2, radius_km=10)
    assert as_person(api, "paravet", 1).get("/outbreaks").json()["count"] == 1
    api.db.execute(text("DELETE FROM paravet_care"))
    assert api.get("/outbreaks").json()["count"] == 0


def test_closed_alert_disappears_for_farmers(api):
    i = raise_alert(api).json()["alert_id"]
    api.db.execute(text("UPDATE farmers SET village_id = 1 WHERE farmer_id = 1"))
    api.db.execute(text("UPDATE outbreak_alerts SET closed_at = now() WHERE alert_id = :i"), {"i": i})
    assert as_person(api, "farmer", 1).get("/outbreaks").json()["count"] == 0


def test_farmer_without_a_village_gets_none_until_they_choose_one(api):
    api.db.execute(text("UPDATE farmers SET village_id = NULL WHERE farmer_id = 1"))
    raise_alert(api)
    farmer = as_person(api, "farmer", 1)
    assert farmer.get("/me/village").json() == {"village_id": None, "name": None}
    assert farmer.get("/outbreaks").json()["count"] == 0
    assert farmer.put("/me/village", json={"village_id": 1}).json() == {"village_id": 1, "name": "Hosahalli"}
    assert farmer.get("/outbreaks").json()["count"] == 1
    assert farmer.put("/me/village", json={"village_id": 9999}).status_code == 404
    assert farmer.db.execute(text("SELECT village_id FROM farmers WHERE farmer_id = 2")).scalar() == 2  # nobody else moved


def test_same_alert_only_once_until_closed(api):
    first = raise_alert(api).json()
    assert first["disease"] == "FMD" and raise_alert(api, disease="fmd").status_code == 409
    assert raise_alert(api, disease="LSD").status_code == 201
    close = f"/admin/outbreaks/{first['alert_id']}/close"
    assert api.post(close, json={}).status_code == 422
    assert api.post(close, json={"reason": "No new cases"}).status_code == 200
    assert api.post(close, json={"reason": "No new cases"}).status_code == 404
    assert [a["disease"] for a in api.get("/outbreaks").json()["alerts"]] == ["LSD"]
    assert raise_alert(api).status_code == 201


def test_alert_and_closing_are_in_the_audit_log(api):
    i = raise_alert(api).json()["alert_id"]
    api.post(f"/admin/outbreaks/{i}/close", json={"reason": "No new cases"})
    newest = api.get("/admin/audit-log", params={"limit": 2}).json()["entries"]
    assert [(e["action"], e["details"]) for e in newest] == [("edit", "closed: No new cases"), ("alert", "FMD, Hosahalli, 10 km")]
    assert api.get("/admin/audit-log/verify").json()["ok"]


@pytest.mark.parametrize("change,status", [({"radius_km": 0}, 422), ({"radius_km": 101}, 422), ({"radius_km": "10"}, 422),
                                           ({"disease": "x' OR 1=1 --"}, 404), ({"village_id": 9999}, 404), ({"created_by": 2}, 422)])
def test_bad_alerts_are_refused(api, change, status):
    assert api.post("/admin/outbreaks", json={"disease": "FMD", "village_id": 1, "radius_km": 10, **change}).status_code == status
    assert api.get("/outbreaks").json()["count"] == 0


def test_village_without_a_place_on_the_map(api):
    new_id = api.db.execute(text("INSERT INTO villages (name) VALUES ('Unmapped') RETURNING village_id")).scalar()
    assert raise_alert(api, village_id=new_id).status_code == 409


def test_map_is_small_geojson_and_matches_the_circle(api):
    raise_alert(api, radius_km=10)
    answer = api.get("/outbreaks/map")
    shape = answer.json()["features"][0]
    ring = shape["geometry"]["coordinates"][0]
    assert shape["geometry"]["type"] == "Polygon" and ring[0] == ring[-1] and len(ring) == 33 and len(answer.content) < 1500
    far = api.db.execute(text("SELECT ST_Distance(ST_Point(:x, :y)::geography, location) FROM villages WHERE village_id = 1"),
                         {"x": ring[5][0], "y": ring[5][1]}).scalar()
    assert 9900 < far < 10100


# ---------- Villages ----------
def test_add_a_village(api):
    new = {"name": "Mathur", "lat": 13.96, "lon": 75.55}
    api.get("/villages")  # now in the one-minute memory
    made = api.post("/admin/villages", json=new)
    assert made.status_code == 201 and "Mathur" in [v["name"] for v in api.get("/villages").json()["villages"]]
    assert api.post("/admin/villages", json={**new, "name": "mathur", "lat": 13.961}).status_code == 409
    assert api.post("/admin/villages", json={**new, "lat": 14.5}).status_code == 201  # another Mathur, far away
    for bad in ({"lat": 51.5}, {"lon": 0}, {"name": "x"}):
        assert api.post("/admin/villages", json={**new, **bad}).status_code == 422


def test_village_search(api):
    names = lambda **q: [v["name"] for v in api.get("/villages", params=q).json()["villages"]]
    assert names(q="ho") == ["Hosahalli"] and names(q="%") == [] and names(q="' OR 1=1 --") == []
    assert api.get("/villages", params={"lat": 13.9}).status_code == 422


# ---------- Roles ----------
def test_only_admins_raise_close_and_preview(api):
    i = raise_alert(api).json()["alert_id"]
    for role in ("farmer", "paravet"):
        who = as_person(api, role, 1)
        assert raise_alert(who, disease="LSD").status_code == 403
        assert who.post(f"/admin/outbreaks/{i}/close", json={"reason": "over"}).status_code == 403
        assert who.get("/admin/outbreaks/preview", params={"village_id": 1}).status_code == 403
        assert who.post("/admin/villages", json={"name": "Mathur", "lat": 13.96, "lon": 75.55}).status_code == 403
        assert who.get("/admin/database").status_code == 403
    api.cookies.clear()
    for path in ("/outbreaks", "/outbreaks/map", "/villages", "/me/village", "/admin/database"):
        assert api.get(path).status_code == 401


# ---------- The app's own database account ----------
def test_requests_run_as_the_limited_account(api):
    db = api.get("/admin/database").json()
    assert db["account"] == "pashusetu_app" and db["skips_rls"] is False and db["tables_with_rls"] == 6
    assert "phone" not in str(db).lower()


@pytest.fixture
def app_db():
    """A real login with the app's account, not a test shortcut."""
    with psycopg.connect(APP_URL) as conn:
        yield conn
        conn.rollback()


def become(conn, role, i):
    conn.execute("SELECT set_config('app.role', %s, true), set_config('app.user_id', %s, true)", (role, str(i)))


def ids(conn, table="animals"):
    return sorted({r[0] for r in conn.execute(f"SELECT animal_id FROM {table}")})


def test_rls_shows_each_person_only_their_rows(app_db):
    """No WHERE in these queries: PostgreSQL itself hides the rest."""
    assert ids(app_db) == []  # nobody said who they are
    become(app_db, "farmer", 1)
    assert ids(app_db) == [1, 2]
    for table in ("vaccinations", "health_reports", "treatments", "paravet_care"):
        assert {r[0] for r in app_db.execute(f"SELECT farmer_id FROM {table}")} <= {1}
    become(app_db, "farmer", 2)
    assert ids(app_db) == [3]
    become(app_db, "paravet", 1)
    assert ids(app_db) == ids(app_db, "paravet_care")
    become(app_db, "paravet", 999)
    assert ids(app_db) == [] and ids(app_db, "vaccinations") == []
    become(app_db, "admin", 1)
    assert ids(app_db) == [1, 2, 3]
    become(app_db, "boss", 1)
    assert ids(app_db) == []


def test_identity_lasts_for_the_request_and_never_leaks():
    """Everybody shares one connection here: still known after a commit, gone for the next person."""
    one = create_engine(APP_URL.replace("postgresql://", "postgresql+psycopg://"), pool_size=1, max_overflow=0)
    count = text("SELECT (SELECT count(*) FROM animals), pg_backend_pid()")
    with Session(one) as db:
        tell_database(db, "farmer", 1)
        db.commit()
        seen, connection = db.execute(count).one()
        assert seen == 2
    with Session(one) as db:
        assert tuple(db.execute(count).one()) == (0, connection)
    one.dispose()


def test_rls_also_covers_the_reminder_view(app_db):
    become(app_db, "farmer", 2)
    assert 1 not in ids(app_db, "notify.newest_dose")
    become(app_db, "farmer", 1)
    assert 1 in ids(app_db, "notify.newest_dose")


def test_rls_refuses_writing_for_somebody_else(app_db):
    dose = "INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on) VALUES ({}, {}, 3, {}, current_date)"
    become(app_db, "farmer", 1)
    must_fail(app_db, "INSERT INTO animals (farmer_id, species) VALUES (2, 'cow')", pg.InsufficientPrivilege)
    must_fail(app_db, "INSERT INTO health_reports (animal_id, farmer_id) VALUES (3, 2)", pg.InsufficientPrivilege)
    must_fail(app_db, dose.format(1, 1, 1), pg.InsufficientPrivilege)
    must_fail(app_db, "INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_by) VALUES (3, 2, 1, 1)", pg.InsufficientPrivilege)
    assert app_db.execute("UPDATE animals SET status = 'sold' WHERE animal_id = 3").rowcount == 0
    become(app_db, "paravet", 1)
    cared = ids(app_db)
    assert 3 not in cared
    must_fail(app_db, dose.format(3, 2, 1), pg.InsufficientPrivilege)       # not in their care
    must_fail(app_db, dose.format(1, 1, 2), pg.InsufficientPrivilege)       # in someone else's name
    app_db.execute(dose.format(1, 1, 1))
    become(app_db, "paravet", 2)
    assert app_db.execute("DELETE FROM vaccinations").rowcount == 0


def test_account_cannot_change_the_rules(app_db):
    become(app_db, "admin", 1)
    for sql in ("DROP TABLE treatments", "TRUNCATE animals", "ALTER TABLE animals DISABLE ROW LEVEL SECURITY",
                "ALTER TABLE audit_log DISABLE TRIGGER ALL", "DELETE FROM audit_log", "UPDATE audit_log SET details = 'x'",
                "CREATE TABLE mine (x int)", "INSERT INTO admins (name, email, password_hash) VALUES ('x', 'x@y.z', 'x')",
                "UPDATE farmers SET phone = '9000000000'", "DELETE FROM farmers", "SET ROLE postgres",
                "UPDATE animals SET farmer_id = 2"):
        must_fail(app_db, sql, pg.InsufficientPrivilege)


def test_slow_queries_are_stopped(app_db):
    assert app_db.execute("SHOW statement_timeout").fetchone()[0] == "10s"
    assert app_db.execute("SHOW lock_timeout").fetchone()[0] == "5s"
    app_db.execute("SET LOCAL statement_timeout = '100ms'")
    must_fail(app_db, "SELECT pg_sleep(5)", pg.QueryCanceled)


# ---------- TLS and indexes ----------
def test_link_to_another_computer_is_always_encrypted():
    assert safe_url("postgres://u:p@db.example.com/x").query["sslmode"] == "require"
    assert safe_url("postgres://u:p@db.example.com/x?sslmode=verify-full").query["sslmode"] == "verify-full"
    assert "sslmode" not in safe_url("postgresql+psycopg://u:p@localhost:5432/x").query


def test_nearby_search_uses_the_map_index(db):
    db.execute("INSERT INTO villages (name, location) SELECT 'v' || n, ST_Point(74 + random() * 4, 12 + random() * 6)::geography "
               "FROM generate_series(1, 20000) n")
    db.execute("ANALYZE villages")
    plan = "\n".join(r[0] for r in db.execute("""EXPLAIN WITH centre AS MATERIALIZED (SELECT location FROM villages WHERE village_id = 1)
        SELECT v.village_id FROM villages v, centre c WHERE ST_DWithin(v.location, c.location, 10000)"""))
    assert "villages_location_gix" in plan


def test_every_secret_stays_out_of_the_code():
    secret = os.environ["APP_DATABASE_URL"].split(":")[2].split("@")[0]
    root = Path(__file__).resolve().parent.parent
    for f in [*root.glob("*.*"), *root.glob("app/**/*.py")]:
        if f.is_file() and f.name != ".env" and f.suffix in (".py", ".sql", ".md", ".bat", ".yaml", ".example"):
            assert secret not in f.read_text(encoding="utf-8"), f
