"""The details the phone app shows (Figma "Animal detail" and "Vaccinate"). IDs (HH1, HH2...) match TESTING.md.
Demo rows: cows 1 and 2 are Ramesh's, in Lakshmi's care."""
import uuid
from datetime import date, timedelta

import psycopg
import pytest
from sqlalchemy import text

from tests.conftest import must_fail
from sync_demo import Phone
from tests.test_sync import FARMER, PARAVET, TODAY, use


@pytest.fixture
def lakshmi(visitor, tmp_path):
    visitor.db.execute(text("DELETE FROM vaccinations WHERE given_on = :d"), {"d": TODAY})
    assert visitor.login(PARAVET, "paravet").status_code == 200
    p = Phone(visitor, tmp_path / f"{uuid.uuid4()}.db")
    assert p.register("Test phone").status_code == 201
    p.cookies = dict(visitor.cookies)
    return p


def test_HH1_farmer_adds_name_sex_and_birth_date(visitor):
    assert visitor.login(FARMER).status_code == 200
    born = (date.today() - timedelta(days=4 * 365)).isoformat()
    a = visitor.post("/animals", json={"species": "cow", "name": "Lakshmi", "sex": "female", "born_on": born}).json()
    assert (a["name"], a["sex"], a["born_on"]) == ("Lakshmi", "female", born)
    assert visitor.post("/animals", json={"species": "cow"}).json()["name"] is None  # all three stay optional


@pytest.mark.parametrize("bad", [{"sex": "cow"}, {"born_on": (date.today() + timedelta(days=1)).isoformat()},
                                 {"born_on": "1980-01-01"}, {"name": ""}, {"name": "x" * 41}, {"name": "a\x00b"}],
                         ids=["sex", "future", "too-old", "empty-name", "long-name", "control-char"])
def test_HH2_wrong_animal_details_refused(visitor, bad):
    assert visitor.login(FARMER).status_code == 200
    assert visitor.post("/animals", json={"species": "cow", **bad}).status_code == 422


def test_HH3_batch_and_dose_saved_and_synced(lakshmi):
    lakshmi.write("vaccination.add", animal_id=1, vaccine_id=2, given_on=TODAY, batch="FMD-26-11", dose_ml=2.5)
    answer = lakshmi.push()[0]
    assert answer["status"] == "applied", answer
    pulled = [c for c in lakshmi.pull() if c["table"] == "vaccinations" and c["record_id"] == answer["record_id"]]
    assert pulled[0]["data"]["batch"] == "FMD-26-11" and float(pulled[0]["data"]["dose_ml"]) == 2.5
    dose = [v for v in lakshmi.http.get("/vaccinations?animal_id=1&limit=200").json()["vaccinations"]
            if v["vaccination_id"] == answer["record_id"]][0]
    assert dose["batch"] == "FMD-26-11" and float(dose["dose_ml"]) == 2.5


def test_HH4_batch_and_dose_stay_optional(lakshmi):
    lakshmi.write("vaccination.add", animal_id=1, vaccine_id=2, given_on=TODAY)
    assert lakshmi.push()[0]["status"] == "applied"


@pytest.mark.parametrize("bad", [{"dose_ml": 0}, {"dose_ml": 101}, {"dose_ml": 1.234}, {"dose_ml": "NaN"},
                                 {"batch": ""}, {"batch": "x" * 31}, {"batch": "a\nb"}],
                         ids=["zero", "too-much", "3-decimals", "nan", "empty-batch", "long-batch", "newline"])
def test_HH5_wrong_batch_or_dose_refused(lakshmi, bad):
    lakshmi.write("vaccination.add", animal_id=1, vaccine_id=2, given_on=TODAY, **bad)
    answer = lakshmi.push()[0]
    assert (answer["status"], answer["code"]) == ("rejected", "bad_data"), answer


def test_HH6_database_refuses_bad_details_too(db):
    for sql in ("UPDATE animals SET sex = 'x' WHERE animal_id = 1",
                "UPDATE animals SET born_on = DATE '1900-01-01' WHERE animal_id = 1",
                "UPDATE vaccinations SET dose_ml = -1 WHERE vaccination_id = (SELECT min(vaccination_id) FROM vaccinations)",
                "UPDATE vaccinations SET batch = '  ' WHERE vaccination_id = (SELECT min(vaccination_id) FROM vaccinations)"):
        must_fail(db, sql, psycopg.errors.CheckViolation)


def test_HH7_synced_animal_has_village_and_details(lakshmi):
    use(lakshmi)
    animals = [c["data"] for c in lakshmi.pull() if c["table"] == "animals"]
    assert animals and all({"name", "sex", "born_on", "village"} <= set(a) for a in animals)
