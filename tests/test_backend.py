"""PashuSetu task 1 acceptance tests: FastAPI setup and PostgreSQL tables.
Run from the project folder:  python -m pytest -v
IDs (A1, B2...) match TESTING.md."""
import psycopg.errors as E

from conftest import must_fail

TABLES = {"admins", "animals", "audit_log", "daily_checkins", "farmers", "health_reports", "outbreak_alerts",
          "paravet_care", "paravets", "treatments", "vaccinations", "vaccines", "villages"}


# ---------- A. Environment ----------
def test_A1_postgresql_version(db):
    assert int(db.execute("SHOW server_version_num").fetchone()[0]) >= 170000


def test_A2_postgis_installed(db):
    assert db.execute("SELECT postgis_lib_version()").fetchone()[0].startswith("3.")


# ---------- B. Structure ----------
def test_B1_all_12_tables_exist(db):
    rows = db.execute("SELECT table_name FROM information_schema.tables "
                      "WHERE table_schema='public' AND table_type='BASE TABLE'").fetchall()
    assert TABLES <= {r[0] for r in rows}


def test_B2_super_key_exists(db):
    cols = db.execute("""
        SELECT array_agg(a.attname ORDER BY a.attname) FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
        WHERE c.conname = 'animals_super_key' AND c.contype = 'u'""").fetchone()[0]
    assert cols == ["animal_id", "farmer_id"]


def test_B3_five_tables_use_the_super_key(db):
    rows = db.execute("""
        SELECT c.conrelid::regclass::text FROM pg_constraint c
        WHERE c.contype = 'f' AND c.confrelid = 'animals'::regclass AND array_length(c.conkey, 1) = 2""").fetchall()
    assert {r[0] for r in rows} == {"vaccinations", "health_reports", "daily_checkins", "treatments", "paravet_care"}


def test_B4_vaccine_menu_seeded(db):
    rows = dict(db.execute("SELECT disease, repeat_months FROM vaccines").fetchall())
    assert rows == {"FMD": 6, "LSD": 12, "HS": 12, "BQ": 12}


# ---------- C. Rules the database enforces ----------
def test_C1_wrong_farmer_rejected(db):  # cow 1 belongs to farmer 1, not 2
    must_fail(db, "INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on) "
                  "VALUES (1, 2, 1, 1, CURRENT_DATE)", E.ForeignKeyViolation)


def test_C2_paravet_id_must_be_a_real_paravet(db):
    must_fail(db, "INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on) "
                  "VALUES (1, 1, 1, 999, CURRENT_DATE)", E.ForeignKeyViolation)


def test_C3_duplicate_phone_rejected(db):
    must_fail(db, "INSERT INTO farmers (name, phone) VALUES ('Copy', '9876512345')", E.UniqueViolation)


def test_C4_empty_name_rejected(db):
    must_fail(db, "INSERT INTO farmers (name, phone) VALUES (NULL, '9000000001')", E.NotNullViolation)


def test_C5_bad_urgency_rejected(db):
    must_fail(db, "INSERT INTO health_reports (animal_id, farmer_id, urgency) VALUES (1, 1, 'maybe')",
              E.CheckViolation)


def test_C6_bad_animal_status_rejected(db):
    must_fail(db, "UPDATE animals SET status = 'lost' WHERE animal_id = 1", E.CheckViolation)


def test_C7_same_paravet_same_cow_twice_rejected(db):
    must_fail(db, "INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_by) VALUES (1, 1, 1, 1)",
              E.UniqueViolation)


def test_C8_zero_radius_alert_rejected(db):
    must_fail(db, "INSERT INTO outbreak_alerts (disease, village_id, radius_km, created_by) VALUES ('LSD', 1, 0, 1)",
              E.CheckViolation)


def test_C9_sold_cow_records_follow_new_owner(db):  # ON UPDATE CASCADE
    db.execute("UPDATE animals SET farmer_id = 2 WHERE animal_id = 1")
    for table in ("vaccinations", "health_reports", "treatments", "paravet_care"):
        owners = {r[0] for r in db.execute(f"SELECT farmer_id FROM {table} WHERE animal_id = 1").fetchall()}
        assert owners == {2}, table


# ---------- D. API ----------
def test_D1_health(api):
    r = api.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["postgis"].startswith("3.")


def test_D2_tables_lists_all_12(api):
    r = api.get("/tables")
    assert r.status_code == 200 and set(r.json()) == TABLES


def test_D3_farmer_sees_only_own_animals(api, db):
    r = api.get("/farmers/1/animals")
    own = {x[0] for x in db.execute("SELECT animal_id FROM animals WHERE farmer_id = 1").fetchall()}
    assert r.status_code == 200 and {a["animal_id"] for a in r.json()["animals"]} == own


def test_D4_unknown_farmer_404(api):
    assert api.get("/farmers/99999/animals").status_code == 404


def test_D5_animal_history_shape(api):
    body = api.get("/animals/1/history").json()
    assert {"vaccinations", "treatments"} <= set(body)
    assert all({"vaccine", "given_on", "paravet"} <= set(v) for v in body["vaccinations"])


def test_D6_due_list_sorted_by_date(api):
    body = api.get("/vaccinations/due", params={"days": 400}).json()
    dates = [r["next_due"] for r in body["due"]]
    assert body["count"] == len(dates) > 0 and dates == sorted(dates)


def test_D6b_nothing_due_explains_why(api):
    body = api.get("/vaccinations/due", params={"days": 1}).json()
    assert body["count"] == 0 and body["due"] == [] and "Next dose is due on" in body["message"]


def test_D6c_negative_days_rejected(api):
    assert api.get("/vaccinations/due", params={"days": -5}).status_code == 422


def test_D7_bad_input_gives_422(api):
    assert api.get("/farmers/abc/animals").status_code == 422


# ---------- E. Map (PostGIS) ----------
def test_E1_villages_within_radius(db):
    near = lambda km: {r[0] for r in db.execute(
        "SELECT v.name FROM villages v, villages h WHERE h.name = 'Hosahalli' "
        "AND ST_DWithin(v.location, h.location, %s)", (km * 1000,)).fetchall()}
    assert near(5) == {"Hosahalli"}
    assert near(10) == {"Hosahalli", "Gajanur"}


# ---------- F. Secrets ----------
def test_F1_env_is_git_ignored():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert ".env" in (root / ".gitignore").read_text().split()
    import os
    from urllib.parse import unquote, urlsplit
    password = unquote(urlsplit(os.environ["DATABASE_URL"]).password or "")
    if not password:
        return
    for f in list(root.glob("app/*.py")) + list(root.glob("*.sql")) + list(root.glob("*.py")) + [root / "render.yaml", root / ".env.example"]:
        assert password not in f.read_text(encoding="utf-8"), f"password found in {f.name}"
