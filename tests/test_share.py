"""How a new animal reaches a paravet: the farmer's village, or a QR code from the farmer's phone (works with no internet).
IDs (KK1, KK2...) match TESTING.md. Demo rows: Ramesh and Lakshmi (paravet) live in Hosahalli (village 1). Geetha lives in
Gajanur (village 2), which has no paravet, so her buffalo (animal 3) has none."""
import base64
import json
import time
import uuid

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import text

from sync_demo import Phone
from tests.conftest import must_fail
from tests.test_sync import FARMER, PARAVET

GEETHA = "9876512346"
TAG = "555000111222"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def qr(phone, animal, made=None, key=None, device=None) -> str:
    """The same code the farmer's app draws."""
    body = {"d": device or phone.device_id, "a": animal, "t": int(time.time()) if made is None else made, "w": "farmer",
            "r": {"owner": "Geetha", "species": "buffalo"}}
    signed = "PASHU1." + b64(json.dumps(body).encode())
    return f"{signed}.{b64((key or phone.private_key).sign(signed.encode()))}"


def new_paravet(db, name, phone, village=1, status="active") -> int:
    return db.execute(text("INSERT INTO paravets (name, phone, village_id, status) VALUES (:n, :p, :v, :s) RETURNING paravet_id"),
                      {"n": name, "p": phone, "v": village, "s": status}).scalar_one()


def carers(db, animal):
    return [tuple(r) for r in db.execute(text("SELECT paravet_id, assigned_how, assigned_by FROM paravet_care WHERE animal_id = :a "
                                              "ORDER BY 1"), {"a": animal})]


@pytest.fixture
def two_phones(visitor, tmp_path):
    """Geetha's phone, then Lakshmi's. Ends logged in as Lakshmi."""
    assert visitor.login(GEETHA).status_code == 200
    geetha = Phone(visitor, tmp_path / "geetha.db")
    assert geetha.register("Geetha").status_code == 201
    visitor.cookies.clear()
    assert visitor.login(PARAVET, "paravet").status_code == 200
    lakshmi = Phone(visitor, tmp_path / "lakshmi.db")
    assert lakshmi.register("Lakshmi").status_code == 201
    return geetha, lakshmi


# ---------- The farmer's village ----------
def test_KK1_new_animal_goes_to_the_paravet_of_the_village(visitor):
    assert visitor.login(FARMER).status_code == 200
    a = visitor.post("/animals", json={"species": "goat"}).json()
    assert [p["name"] for p in a["paravets"]] == ["Lakshmi"]
    assert carers(visitor.db, a["animal_id"]) == [(1, "village", None)]
    visitor.cookies.clear()
    assert visitor.login(PARAVET, "paravet").status_code == 200
    assert a["animal_id"] in [x["animal_id"] for x in visitor.get("/animals?checked=false").json()["animals"]]
    assert visitor.post(f"/animals/{a['animal_id']}/check", json={"ear_tag": TAG}).json()["checked"]


def test_KK2_same_paravet_for_one_farmer_otherwise_the_least_busy(visitor):
    db = visitor.db
    asha = new_paravet(db, "Asha", "9800000001")
    new_paravet(db, "Waiting", "9800000002", status="pending")
    new_paravet(db, "Blocked", "9800000003", status="blocked")
    assert visitor.login(FARMER).status_code == 200  # Lakshmi already looks after his cows
    assert carers(db, visitor.post("/animals", json={"species": "cow"}).json()["animal_id"])[0][0] == 1
    db.execute(text("UPDATE farmers SET village_id = 1 WHERE farmer_id = 2"))
    visitor.cookies.clear()
    assert visitor.login(GEETHA).status_code == 200  # new in this village: Asha has no animals yet
    assert carers(db, visitor.post("/animals", json={"species": "cow"}).json()["animal_id"])[0][0] == asha


def test_KK3_no_paravet_in_the_village_then_the_farmer_chooses_another(visitor):
    assert visitor.login(GEETHA).status_code == 200
    a = visitor.post("/animals", json={"species": "cow"}).json()
    assert a["paravets"] == [] and carers(visitor.db, a["animal_id"]) == []
    assert visitor.put("/me/village", json={"village_id": 1}).json()["name"] == "Hosahalli"
    assert carers(visitor.db, a["animal_id"]) == carers(visitor.db, 3) == [(1, "village", None)]
    assert carers(visitor.db, 1) == [(1, "admin", 1)]  # Ramesh's cows are as they were
    visitor.db.execute(text("UPDATE farmers SET village_id = NULL WHERE farmer_id = 2"))
    assert visitor.post("/animals", json={"species": "cow"}).json()["paravets"] == []  # no village chosen


def test_KK4_approving_a_paravet_gives_them_the_animals_that_waited(api):
    new = new_paravet(api.db, "Asha", "9800000001", village=2, status="pending")
    assert carers(api.db, 3) == []
    assert api.post(f"/admin/paravets/{new}/decision", json={"decision": "approve"}).status_code == 200
    assert carers(api.db, 3) == [(new, "village", None)]


def test_KK5_a_paravet_cannot_collect_farmers_by_changing_village(visitor):
    new = new_paravet(visitor.db, "Asha", "9800000001", village=None)
    visitor.db.execute(text("DELETE FROM paravet_care WHERE animal_id = 1"))
    assert visitor.login("9800000001", "paravet").status_code == 200
    assert visitor.put("/me/village", json={"village_id": 2}).status_code == 200  # the first choice
    assert carers(visitor.db, 3) == [(new, "village", None)]
    assert visitor.put("/me/village", json={"village_id": 1}).status_code == 200  # moving later gives nothing
    assert carers(visitor.db, 1) == []


def test_KK6_sold_animals_and_animals_with_a_paravet_are_left_alone(visitor):
    visitor.db.execute(text("UPDATE animals SET status = 'sold' WHERE animal_id = 3"))
    assert visitor.login(GEETHA).status_code == 200
    assert visitor.put("/me/village", json={"village_id": 1}).status_code == 200
    assert carers(visitor.db, 3) == []


# ---------- The farmer's QR code ----------
def test_KK7_scan_check_and_vaccinate_offline_then_sync_once(two_phones):
    geetha, lakshmi = two_phones
    assert lakshmi.http.get("/animals/3").status_code == 404
    code = qr(geetha, 3)  # both phones are offline here
    lakshmi.write("animal.share", code=code)
    lakshmi.write("animal.check", animal_id=3, ear_tag="123456789020")
    lakshmi.write("vaccination.add", animal_id=3, vaccine_id=1, given_on=time.strftime("%Y-%m-%d"))
    assert [a["status"] for a in lakshmi.push()] == ["applied"] * 3
    assert carers(lakshmi.http.db, 3) == [(1, "qr", None)]
    assert lakshmi.http.get("/animals/3").json()["checked"]
    lakshmi.pull()
    assert lakshmi.get("record", "animals:3")["data"]["owner"] == "Geetha"
    lakshmi.write("animal.share", code=code)  # scanned again
    assert lakshmi.push()[0]["status"] == "applied" and len(carers(lakshmi.http.db, 3)) == 1


def refused(phone, code):
    phone.write("animal.share", code=code)
    a = phone.push()[0]
    assert a["status"] == "rejected", a
    assert (1, "qr", None) not in carers(phone.http.db, 3) + carers(phone.http.db, 1)
    return a["code"]


def test_KK8_made_up_or_changed_codes_are_refused(two_phones):
    geetha, lakshmi = two_phones
    good = qr(geetha, 3)
    head, body, sig = good.split(".")
    other = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    other["a"] = 1
    assert refused(lakshmi, f"{head}.{b64(json.dumps(other).encode())}.{sig}") == "bad_code"         # changed animal
    assert refused(lakshmi, qr(geetha, 3, key=Ed25519PrivateKey.generate())) == "bad_code"           # another key
    assert refused(lakshmi, qr(lakshmi, 3)) == "bad_code"                                            # made by the paravet
    assert refused(lakshmi, qr(geetha, 3, device=str(uuid.uuid4()))) == "bad_code"                   # unknown phone
    assert refused(lakshmi, qr(geetha, 1)) == "not_found"                                            # not Geetha's animal
    assert refused(lakshmi, qr(geetha, 999999)) == "not_found"
    for junk in (b"[]", b"{}", b"hello", b'{"d": 5, "a": 3, "t": 1}', b'{"d": "x", "a": "3", "t": 1}'):
        signed = "PASHU1." + b64(junk)
        assert refused(lakshmi, f"{signed}.{b64(geetha.private_key.sign(signed.encode()))}") == "bad_code"
    for shape in ("", "hello", "PASHU1.abc", good + "x", "PASHU2" + good[6:], good + "\n", "PASHU1." + "A" * 4000 + "." + sig):
        assert refused(lakshmi, shape) == "bad_data"


def test_KK9_old_codes_and_sold_animals_are_refused(two_phones):
    geetha, lakshmi = two_phones
    now = int(time.time())
    assert refused(lakshmi, qr(geetha, 3, made=now - 8 * 86400)) == "old_code"
    assert refused(lakshmi, qr(geetha, 3, made=now + 2 * 86400)) == "old_code"
    lakshmi.http.db.execute(text("UPDATE animals SET status = 'sold' WHERE animal_id = 3"))
    assert refused(lakshmi, qr(geetha, 3)) == "not_active"
    lakshmi.http.db.execute(text("UPDATE animals SET status = 'active' WHERE animal_id = 3"))
    lakshmi.write("animal.share", code=qr(geetha, 3, made=now - 6 * 86400))  # a week without internet is fine
    assert lakshmi.push()[0]["status"] == "applied"


def test_KK10_a_lost_phones_codes_stop_working_and_farmers_cannot_take_animals(visitor, two_phones):
    geetha, lakshmi = two_phones
    code = qr(geetha, 3)
    visitor.cookies.clear()
    assert visitor.login(GEETHA).status_code == 200
    geetha.write("animal.share", code=code)
    assert geetha.push()[0]["code"] == "not_allowed"
    assert visitor.delete(f"/v1/sync/devices/{geetha.device_id}").status_code == 200
    visitor.cookies.clear()
    assert visitor.login(PARAVET, "paravet").status_code == 200
    assert refused(lakshmi, code) == "bad_code"


def test_KK11_the_database_keeps_the_rules_too(db):
    must_fail(db, "INSERT INTO paravet_care (animal_id, farmer_id, paravet_id) VALUES (3, 2, 1)", psycopg.errors.CheckViolation)
    must_fail(db, "INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_by, assigned_how) VALUES (3, 2, 1, 1, 'qr')",
              psycopg.errors.CheckViolation)

    def who(role, id):
        db.execute("SELECT set_config('app.role', %s, true), set_config('app.user_id', %s, true)", (role, str(id)))
    db.execute("SET LOCAL ROLE pashusetu_app")
    denied = psycopg.errors.InsufficientPrivilege
    for role, id, sql in (("", "", "SELECT auth.find_paravets(1)"), ("farmer", 1, "SELECT auth.find_paravets(2)"),
                          ("farmer", 1, "SELECT auth.find_paravets(2, 2)"), ("paravet", 1, "SELECT auth.find_paravets(2)"),
                          ("farmer", 1, "SELECT auth.take_into_care(1, 1)"), ("paravet", 999, "SELECT auth.take_into_care(3, 2)"),
                          ("paravet", 1, "INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_how) VALUES (3, 2, 1, 'qr')")):
        who(role, id)
        must_fail(db, sql, denied)
