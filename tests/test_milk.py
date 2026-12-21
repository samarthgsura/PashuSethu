"""Daily milk entry. Cows 1 and 2 are Ramesh's, in Lakshmi's care. Buffalo 3 is Geetha's, with no paravet."""
from datetime import timedelta

import psycopg.errors as pg
import pytest
from sqlalchemy import text

from app.records import india_today
from conftest import must_fail
from test_outbreaks import as_person

TODAY = india_today()
ago = lambda days: (TODAY - timedelta(days=days)).isoformat()


@pytest.fixture
def farmer(visitor):
    return as_person(visitor, "farmer", 1)


def put(person, litres, animal=1, days_ago=0, **more):
    return person.put("/milk", json={"day": ago(days_ago), "entries": [{"animal_id": animal, "litres": litres, **more}]})


def week(person, litres=10, animal=1, days=range(1, 8)):
    for d in days:
        assert put(person, litres, animal, d).status_code == 200


# ---------- Saving ----------
def test_save_for_today_and_read_back(farmer):
    r = farmer.put("/milk", json={"entries": [{"animal_id": 1, "litres": 8.5, "eating": True}, {"animal_id": 2, "litres": 0}]})
    assert r.status_code == 200 and r.json() == {"day": TODAY.isoformat(), "saved": 2, "drops": []}
    entries = farmer.get("/milk").json()["entries"]
    assert [(e["animal_id"], e["litres"], e["eating"], e["fever"]) for e in entries] == [(1, 8.5, True, None), (2, 0, None, None)]


def test_saving_again_corrects_the_same_day(farmer):
    put(farmer, 80)
    put(farmer, 8, eating=False)
    seen = farmer.get("/milk", params={"animal_id": 1}).json()
    assert seen["count"] == 1 and seen["entries"][0]["litres"] == 8 and seen["entries"][0]["eating"] is False and seen["average"] == 8


def test_all_or_nothing(farmer):
    """Buffalo 3 is somebody else's, so nothing is saved for cow 1 either."""
    r = farmer.put("/milk", json={"entries": [{"animal_id": 1, "litres": 8}, {"animal_id": 3, "litres": 5}]})
    assert r.status_code == 404 and farmer.get("/milk").json()["count"] == 0


def test_sold_animal_gives_no_milk(farmer):
    farmer.db.execute(text("UPDATE animals SET status = 'sold' WHERE animal_id = 1"))
    assert put(farmer, 8).status_code == 409


@pytest.mark.parametrize("body", [
    {"entries": []}, {"entries": [{"animal_id": 1, "litres": -1}]}, {"entries": [{"animal_id": 1, "litres": 100.5}]},
    {"entries": [{"animal_id": 1}]}, {"entries": [{"animal_id": 1, "litres": 5, "farmer_id": 2}]},
    {"entries": [{"animal_id": 1, "litres": 5}, {"animal_id": 1, "litres": 6}]},
    {"day": (TODAY + timedelta(days=1)).isoformat(), "entries": [{"animal_id": 1, "litres": 5}]},
    {"day": (TODAY - timedelta(days=400)).isoformat(), "entries": [{"animal_id": 1, "litres": 5}]},
    {"entries": [{"animal_id": 1, "litres": 5, "fever": "yes"}]}, {"entries": [{"animal_id": i, "litres": 1} for i in range(1, 102)]}])
def test_wrong_input_is_refused(farmer, body):
    assert farmer.put("/milk", json=body).status_code == 422


@pytest.mark.parametrize("number", ["NaN", "Infinity", "1e999"])
def test_not_a_number(farmer, number):
    r = farmer.put("/milk", content='{"entries": [{"animal_id": 1, "litres": %s}]}' % number, headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_remove_own_entry_only(visitor):
    put(as_person(visitor, "farmer", 1), 8)
    i = visitor.get("/milk").json()["entries"][0]["checkin_id"]
    assert as_person(visitor, "farmer", 2).delete(f"/milk/{i}").status_code == 404
    assert as_person(visitor, "farmer", 1).delete(f"/milk/{i}").status_code == 200
    assert visitor.get("/milk").json()["count"] == 0


# ---------- A sudden drop ----------
def test_drop_of_30_percent_is_shown(farmer):
    week(farmer)
    assert put(farmer, 7.1).json()["drops"] == []
    drop = put(farmer, 7).json()["drops"]
    assert [(d["animal_id"], d["litres"], d["usual"], d["percent"]) for d in drop] == [(1, 7, 10, 30)]
    assert farmer.get("/milk/drops").json()["count"] == 1
    put(farmer, 10)  # a typing mistake, corrected
    assert farmer.get("/milk/drops").json()["count"] == 0


def test_worst_drop_comes_first(farmer):
    for animal, litres in ((1, 6), (2, 3)):
        week(farmer, animal=animal)
        put(farmer, litres, animal)
    assert [(d["animal_id"], d["percent"]) for d in farmer.get("/milk/drops").json()["drops"]] == [(2, 70), (1, 40)]
    assert [d["animal_id"] for d in farmer.get("/milk/drops", params={"limit": 1}).json()["drops"]] == [2]


def test_three_earlier_days_are_needed(farmer):
    week(farmer, days=[1, 2])
    assert put(farmer, 1).json()["drops"] == []
    put(farmer, 10, days_ago=7)
    assert farmer.get("/milk/drops").json()["count"] == 1


def test_only_the_last_7_days_count_as_usual(farmer):
    week(farmer, 30, days=[1, 2, 8])  # day 8 is too old, so only 2 days are left
    assert put(farmer, 5).json()["drops"] == []
    put(farmer, 30, days_ago=7)
    assert farmer.get("/milk/drops").json()["count"] == 1


def test_usual_does_not_include_the_low_day_itself(farmer):
    week(farmer, days=[1, 2, 3])
    assert put(farmer, 0).json()["drops"][0]["usual"] == 10


def test_old_drops_disappear(farmer):
    week(farmer, days=[3, 4, 5])
    put(farmer, 2, days_ago=2)
    assert farmer.get("/milk/drops").json()["count"] == 0
    put(farmer, 2, days_ago=1)  # yesterday still counts
    assert farmer.get("/milk/drops").json()["count"] == 1


def test_nearly_dry_and_sold_animals_raise_no_alarm(farmer):
    week(farmer, 0.5)
    assert put(farmer, 0).json()["drops"] == []
    week(farmer, 10, animal=2)
    assert len(put(farmer, 1, animal=2).json()["drops"]) == 1
    farmer.db.execute(text("UPDATE animals SET status = 'sold' WHERE animal_id = 2"))
    assert farmer.get("/milk/drops").json()["count"] == 0


# ---------- Who sees what ----------
def test_people_see_only_their_animals(visitor):
    for person, animal in ((1, 1), (2, 3)):
        week(as_person(visitor, "farmer", person), animal=animal)
        assert len(put(visitor, 2, animal).json()["drops"]) == 1
    seen = lambda: ({e["animal_id"] for e in visitor.get("/milk").json()["entries"]}, [d["animal_id"] for d in visitor.get("/milk/drops").json()["drops"]])
    assert seen() == ({3}, [3])
    assert as_person(visitor, "farmer", 1) and seen() == ({1}, [1])
    assert as_person(visitor, "paravet", 1) and seen() == ({1}, [1])
    assert visitor.get("/milk", params={"animal_id": 3}).status_code == 404
    assert visitor.login_admin().status_code == 200 and seen() == ({1, 3}, [1, 3])
    assert visitor.get("/admin/dashboard").json()["attention"]["milk_drops"] == 2


def test_only_farmers_save_milk(visitor):
    assert put(as_person(visitor, "paravet", 1), 5).status_code == 403
    visitor.cookies.clear()
    assert put(visitor, 5).status_code == visitor.get("/milk").status_code == visitor.get("/milk/drops").status_code == 401


def test_one_day_and_a_range(farmer):
    week(farmer)
    assert [e["day"] for e in farmer.get("/milk", params={"on": ago(3)}).json()["entries"]] == [ago(3)]
    assert farmer.get("/milk", params={"days": 4}).json()["count"] == 3  # nothing was entered today
    assert farmer.get("/milk", params={"days": 366}).status_code == 422


# ---------- The database itself ----------
def test_database_refuses_wrong_rows(db):
    add = "INSERT INTO daily_checkins (farmer_id, animal_id, check_date, milk_total_litres) VALUES "
    must_fail(db, add + "(2, 1, CURRENT_DATE, 5)", pg.ForeignKeyViolation)  # cow 1 is not Geetha's
    must_fail(db, add + "(1, 1, CURRENT_DATE, 101)", pg.CheckViolation)
    must_fail(db, add + "(1, 1, CURRENT_DATE, 5), (1, 1, CURRENT_DATE, 6)", pg.UniqueViolation)


def test_row_level_security_without_the_api(db):
    db.execute("INSERT INTO daily_checkins (farmer_id, animal_id, check_date, milk_total_litres) VALUES (1, 1, CURRENT_DATE, 5), (2, 3, CURRENT_DATE, 6)")
    db.execute("INSERT INTO daily_checkins (farmer_id, animal_id, check_date, milk_total_litres) SELECT f, a, CURRENT_DATE - d, 20 FROM (VALUES (1, 1), (2, 3)) x(f, a), generate_series(1, 3) d")
    db.execute("SET LOCAL ROLE pashusetu_app")
    rows = lambda sql="SELECT animal_id FROM daily_checkins ORDER BY 1": [r[0] for r in db.execute(sql).fetchall()]
    assert rows() == []  # nobody has said who is asking
    db.execute("SET LOCAL app.role = 'farmer'")
    db.execute("SET LOCAL app.user_id = '2'")
    assert set(rows()) == {3}
    assert rows("SELECT animal_id FROM notify.milk_drop") == [3]  # cow 1 has a drop too, but it is not theirs
    assert db.execute("UPDATE daily_checkins SET milk_total_litres = 1").rowcount == 4
    assert db.execute("DELETE FROM daily_checkins WHERE animal_id = 1").rowcount == 0
    must_fail(db, "INSERT INTO daily_checkins (farmer_id, animal_id, check_date, milk_total_litres) VALUES (1, 2, CURRENT_DATE, 5)", pg.InsufficientPrivilege)
    must_fail(db, "UPDATE daily_checkins SET animal_id = 1", pg.InsufficientPrivilege)  # only the numbers may change
