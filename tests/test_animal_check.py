"""Animal check: a farmer's new animal stays "not checked yet" until a paravet who looks after it scans its ear tag.
IDs (II1, II2...) match TESTING.md. Demo rows: cows 1 and 2 are Ramesh's, checked by Lakshmi. Cow 3 is Geetha's, not checked."""
import uuid
from datetime import date, timedelta
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import text

from sync_demo import Phone
from tests.conftest import must_fail
from tests.test_sync import FARMER, PARAVET

HERE = Path(__file__).parent.parent
TODAY = date.today().isoformat()
NEW_TAG = "555000111222"


def new_animal(visitor, assign=True) -> int:
    """Ramesh adds a cow. Lakshmi is the paravet of his village, so she gets it at once. Ends logged in as the admin."""
    assert visitor.login(FARMER).status_code == 200
    a = visitor.post("/animals", json={"species": "cow", "name": "Gauri"}).json()
    assert [p["name"] for p in a["paravets"]] == ["Lakshmi"]
    assert visitor.login_admin().status_code == 200
    if not assign:  # the admin takes it out of her care again
        assert visitor.delete(f"/admin/paravets/1/animals/{a['animal_id']}").status_code == 200
    return a["animal_id"]


def as_lakshmi(visitor):
    visitor.cookies.clear()
    assert visitor.login(PARAVET, "paravet").status_code == 200
    return visitor


def test_II1_new_animal_is_not_checked_yet(visitor):
    cow = new_animal(visitor, assign=False)
    waiting = visitor.get("/animals?checked=false&status=active").json()["animals"]
    assert cow in [a["animal_id"] for a in waiting] and 3 in [a["animal_id"] for a in waiting]
    assert all(not a["checked"] and a["checked_by"] is None for a in waiting)
    assert {1, 2} <= {a["animal_id"] for a in visitor.get("/animals?checked=true").json()["animals"]}
    assert visitor.get("/admin/dashboard").json()["attention"]["animals_unchecked"] == 2  # cow 3 and the new one


def test_II2_paravet_checks_a_new_animal_by_scanning_its_tag(visitor):
    cow = new_animal(visitor)
    a = as_lakshmi(visitor).post(f"/animals/{cow}/check", json={"ear_tag": NEW_TAG})
    assert a.status_code == 200, a.text
    a = a.json()
    assert (a["checked"], a["checked_by"], a["ear_tag"]) == (True, "Lakshmi", NEW_TAG) and a["checked_at"]


def test_II3_a_tagged_animal_must_match_the_scanned_tag(visitor):
    cow = new_animal(visitor)
    visitor.db.execute(text("UPDATE animals SET ear_tag = :t WHERE animal_id = :a"), {"t": NEW_TAG, "a": cow})
    as_lakshmi(visitor)
    wrong = visitor.post(f"/animals/{cow}/check", json={"ear_tag": "555000111999"})
    assert wrong.status_code == 409 and "not the tag of this animal" in wrong.json()["detail"]
    assert not visitor.get(f"/animals/{cow}").json()["checked"]
    assert visitor.post(f"/animals/{cow}/check", json={"ear_tag": NEW_TAG}).json()["checked"]


def test_II4_a_tag_already_on_another_animal_is_refused(visitor):
    cow = new_animal(visitor)
    answer = as_lakshmi(visitor).post(f"/animals/{cow}/check", json={"ear_tag": "123456789012"})  # cow 1's tag
    assert answer.status_code == 409 and "another animal" in answer.json()["detail"]
    assert not visitor.get(f"/animals/{cow}").json()["checked"]


def test_II5_only_a_paravet_who_looks_after_it_can_check(visitor):
    cow = new_animal(visitor, assign=False)
    as_lakshmi(visitor)
    assert visitor.post(f"/animals/{cow}/check", json={"ear_tag": NEW_TAG}).status_code == 404  # not in her care
    for bad in ({"ear_tag": "123"}, {"ear_tag": "12345678901a"}, {}, {"ear_tag": NEW_TAG, "checked_by": 1}):
        assert visitor.post("/animals/1/check", json=bad).status_code == 422
    visitor.cookies.clear()
    assert visitor.login(FARMER).status_code == 200
    assert visitor.post(f"/animals/{cow}/check", json={"ear_tag": NEW_TAG}).status_code == 403  # the owner can't check


def test_II6_checked_offline_and_synced_once(visitor, tmp_path):
    cow = new_animal(visitor)
    as_lakshmi(visitor)
    phone = Phone(visitor, tmp_path / f"{uuid.uuid4()}.db")
    assert phone.register("Test phone").status_code == 201
    op = phone.write("animal.check", animal_id=cow, ear_tag=NEW_TAG)
    first = phone.push()[0]
    assert (first["status"], first["table"], first["record_id"]) == ("applied", "animals", cow), first
    checked_at = visitor.get(f"/animals/{cow}").json()["checked_at"]
    phone.put("outbox", op, {"op_id": op, "type": "animal.check", "animal_id": cow, "ear_tag": NEW_TAG})  # the answer was lost
    assert phone.push()[0]["duplicate"] is True
    phone.write("animal.check", animal_id=cow, ear_tag=NEW_TAG)  # scanned again later: nothing changes
    assert phone.push()[0]["status"] == "applied"
    assert visitor.get(f"/animals/{cow}").json()["checked_at"] == checked_at
    pulled = [c["data"] for c in phone.pull() if c["table"] == "animals" and c["record_id"] == cow]
    assert pulled[-1]["checked_at"] and pulled[-1]["ear_tag"] == NEW_TAG


def test_II7_wrong_tag_offline_comes_back_as_a_problem(visitor, tmp_path):
    as_lakshmi(visitor)
    phone = Phone(visitor, tmp_path / f"{uuid.uuid4()}.db")
    assert phone.register("Test phone").status_code == 201
    phone.write("animal.check", animal_id=1, ear_tag="999999999999")
    answer = phone.push()[0]
    assert (answer["status"], answer["code"]) == ("rejected", "wrong_tag")


def test_II8_sold_or_dead_animals_are_not_checked(visitor):
    cow = new_animal(visitor)
    as_lakshmi(visitor)
    version = visitor.get(f"/animals/{cow}").json()["version"]
    assert visitor.patch(f"/animals/{cow}", json={"status": "sold", "base_version": version}).status_code == 200
    answer = visitor.post(f"/animals/{cow}/check", json={"ear_tag": NEW_TAG})
    assert answer.status_code == 409 and "sold or dead" in answer.json()["detail"]


def test_II9_unchecked_animals_left_out_of_coverage(visitor):
    cow = new_animal(visitor)
    fmd = lambda: [c for c in visitor.get("/admin/dashboard").json()["coverage"] if c["vaccine"] == "FMD"][0]
    before = fmd()
    as_lakshmi(visitor)
    assert visitor.post("/vaccinations", json={"animal_id": cow, "vaccine_id": 1, "given_on": TODAY}).status_code == 201
    visitor.login_admin()
    assert (fmd()["protected"], fmd()["animals"]) == (before["protected"], before["animals"])  # vaccinated but not seen yet
    as_lakshmi(visitor).post(f"/animals/{cow}/check", json={"ear_tag": NEW_TAG})
    visitor.login_admin()
    assert (fmd()["protected"], fmd()["animals"]) == (before["protected"] + 1, before["animals"] + 1)


def test_II10_database_keeps_the_rules_too(db):
    for sql in ("INSERT INTO animals (farmer_id, species, ear_tag, checked_at, checked_by) VALUES (1, 'cow', '555000111333', now(), 1)",
                "UPDATE animals SET checked_at = NULL, checked_by = NULL WHERE animal_id = 1",   # a check can't be undone
                "UPDATE animals SET checked_by = NULL WHERE animal_id = 1",
                "UPDATE animals SET ear_tag = '555000111444', checked_at = now(), checked_by = 1 WHERE animal_id = 3",  # not in her care
                "UPDATE animals SET checked_at = now() WHERE animal_id = 3"):
        must_fail(db, sql, psycopg.errors.CheckViolation)
    db.execute("INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_by) VALUES (3, 2, 1, 1)")
    must_fail(db, "UPDATE animals SET ear_tag = NULL, checked_at = now(), checked_by = 1 WHERE animal_id = 3",  # no tag
              psycopg.errors.CheckViolation)
    db.execute("UPDATE animals SET checked_at = now(), checked_by = 1 WHERE animal_id = 3")  # in her care, with a tag: fine


def test_II11_admin_site_lists_animals_waiting_for_check():
    page = (HERE / "app/static/admin.html").read_text(encoding="utf-8")
    script = (HERE / "app/static/admin.js").read_text(encoding="utf-8")
    assert '<h2>Waiting for check</h2>' in page and 'id="unchecked"' in page
    assert '"/animals?checked=false&status=active&limit=100"' in script and "showUnchecked()" in script
    assert '"animals waiting for a paravet\'s check"' in script
