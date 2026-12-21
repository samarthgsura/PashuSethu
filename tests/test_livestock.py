"""Animal, vaccination and paravet API tests. IDs (T1, U2...) match TESTING.md.
Demo rows: cows 1 and 2 are Ramesh's, in Lakshmi's care. Cow 3 is Geetha's."""
from datetime import date, timedelta

import pytest
from sqlalchemy import text

TODAY = date.today().isoformat()


@pytest.fixture
def paravet(visitor):
    visitor.db.execute(text("DELETE FROM vaccinations WHERE given_on = :d"), {"d": TODAY})
    assert visitor.login("9876598765", "paravet").status_code == 200
    return visitor


@pytest.fixture
def farmer(visitor):
    assert visitor.login("9876512345").status_code == 200
    return visitor


def ids(answer):
    return [a["animal_id"] for a in answer.json()["animals"]]


# ---------- T. Animals ----------
def test_T1_farmer_adds_an_animal(farmer):
    r = farmer.post("/animals", json={"species": "buffalo"})
    assert r.status_code == 201
    a = r.json()
    assert (a["owner"], a["farmer_id"], a["status"], a["ear_tag"], a["version"]) == ("Ramesh", 1, "active", None, 1)
    assert a["animal_id"] in ids(farmer.get("/animals"))


def test_T2_nobody_can_add_for_someone_else(farmer):
    for extra in ({"farmer_id": 2}, {"ear_tag": "777777777777"}, {"status": "sold"}):
        assert farmer.post("/animals", json={"species": "cow", **extra}).status_code == 422
    assert farmer.post("/animals", json={"species": "dragon"}).status_code == 422


def test_T3_each_person_sees_only_their_animals(visitor):
    for path in ("/animals", "/animals/1", "/vaccines", "/vaccinations", "/paravets/me"):
        assert visitor.get(path).status_code == 401
    visitor.login("9876512345")
    assert {1, 2} <= set(ids(visitor.get("/animals"))) and 3 not in ids(visitor.get("/animals"))
    assert visitor.get("/animals/3").status_code == visitor.get("/animals/999999").status_code == 404
    visitor.login("9876598765", "paravet")
    assert ids(visitor.get("/animals")) == [1, 2]
    assert [p["name"] for p in visitor.get("/animals/1").json()["paravets"]] == ["Lakshmi"]


def test_T4_search_and_pages(api):
    tag = api.get("/animals/1").json()["ear_tag"]
    assert ids(api.get("/animals", params={"ear_tag": tag})) == [1]
    first = ids(api.get("/animals", params={"limit": 2}))
    assert first == [1, 2] and 3 == ids(api.get("/animals", params={"after_id": 2, "limit": 1}))[0]
    assert ids(api.get("/animals", params={"status": "dead"})) == []
    for bad in ({"ear_tag": "%"}, {"ear_tag": "' OR 1=1"}, {"limit": 0}, {"limit": 201}, {"status": "x"}):
        assert api.get("/animals", params=bad).status_code == 422


def test_T5_second_change_gets_409_and_both_copies(farmer):
    v = farmer.get("/animals/1").json()["version"]
    assert farmer.patch("/animals/1", json={"base_version": v, "status": "sold"}).json()["version"] == v + 1
    r = farmer.patch("/animals/1", json={"base_version": v, "status": "dead"})
    assert r.status_code == 409 and r.json()["detail"]["server_copy"]["status"] == "sold"
    assert farmer.get("/animals/1").json()["status"] == "sold"


def test_T6_only_paravets_link_ear_tags(visitor):
    visitor.login("9876512345")
    v = visitor.get("/animals/1").json()["version"]
    body = {"base_version": v, "ear_tag": "555555555555"}
    assert visitor.patch("/animals/1", json=body).status_code == 403
    visitor.login("9876598765", "paravet")
    assert visitor.patch("/animals/1", json=body).json()["ear_tag"] == "555555555555"
    used = visitor.db.execute(text("SELECT ear_tag FROM animals WHERE animal_id = 3")).scalar()
    assert visitor.patch("/animals/1", json={"base_version": v + 1, "ear_tag": used}).status_code == 409
    assert visitor.patch("/animals/3", json={"base_version": 1, "status": "dead"}).status_code == 404


# ---------- U. Vaccinations ----------
def test_U1_paravet_records_a_dose(paravet):
    menu = {v["disease"]: v for v in paravet.get("/vaccines").json()["vaccines"]}
    r = paravet.post("/vaccinations", json={"animal_id": 1, "vaccine_id": menu["LSD"]["vaccine_id"], "given_on": TODAY})
    assert r.status_code == 201
    dose = r.json()
    assert (dose["vaccine"], dose["paravet"], dose["given_on"]) == ("LSD", "Lakshmi", TODAY)
    assert int(dose["next_due"][:4]) == date.today().year + 1
    assert dose in paravet.get("/vaccinations", params={"animal_id": 1}).json()["vaccinations"]
    assert any(v["given_on"] == TODAY for v in paravet.get("/animals/1/history").json()["vaccinations"])


def test_U2_wrong_doses_refused(paravet):
    send = lambda **more: paravet.post("/vaccinations", json={"animal_id": 1, "vaccine_id": 2, "given_on": TODAY, **more}).status_code
    assert send(animal_id=3) == send(vaccine_id=99) == 404
    later = (date.today() + timedelta(days=2)).isoformat()
    assert {send(given_on=later), send(next_due="2030-01-01"), send(paravet_id=2), send(animal_id="1")} == {422}
    assert [send(), send()] == [201, 409]


def test_U3_farmers_and_admins_cannot_record_doses(visitor):
    body = {"animal_id": 1, "vaccine_id": 2, "given_on": TODAY}
    visitor.login("9876512345")
    assert visitor.post("/vaccinations", json=body).status_code == 403
    visitor.login_admin()
    assert visitor.post("/vaccinations", json=body).status_code == 403


def test_U4_only_the_writer_can_undo(paravet):
    mine = paravet.post("/vaccinations", json={"animal_id": 1, "vaccine_id": 2, "given_on": TODAY}).json()["vaccination_id"]
    other = paravet.db.execute(text("INSERT INTO paravets (name, phone, status) VALUES ('Other', '9123456700', 'active') "
                                    "RETURNING paravet_id")).scalar()
    theirs = paravet.db.execute(text("INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on) "
                                     "VALUES (1, 1, 3, :p, :d) RETURNING vaccination_id"), {"p": other, "d": TODAY}).scalar()
    assert paravet.delete(f"/vaccinations/{theirs}").status_code == 404
    assert [paravet.delete(f"/vaccinations/{mine}").status_code for _ in range(2)] == [200, 404]


def test_U5_online_dose_reaches_offline_phones(paravet):
    top = lambda: paravet.db.execute(text("SELECT max(seq) FROM sync.records")).scalar()
    before = top()
    dose = paravet.post("/vaccinations", json={"animal_id": 1, "vaccine_id": 2, "given_on": TODAY}).json()["vaccination_id"]
    paravet.delete(f"/vaccinations/{dose}")
    row = paravet.db.execute(text("SELECT deleted, seq FROM sync.records WHERE table_name = 'vaccinations' AND record_id = :i"),
                             {"i": dose}).one()
    assert row.deleted and row.seq == top() > before


def test_U6_too_many_writes_are_slowed_down(farmer):
    codes = [farmer.post("/animals", json={"species": "goat"}).status_code for _ in range(61)]
    assert codes == [201] * 60 + [429]


# ---------- V. Paravets ----------
def test_V1_profile_has_the_right_numbers(paravet):
    me = paravet.get("/paravets/me").json()
    assert (me["name"], me["animals_in_care"]) == ("Lakshmi", 2)
    paravet.post("/vaccinations", json={"animal_id": 1, "vaccine_id": 2, "given_on": TODAY})
    assert paravet.get("/paravets/me").json()["doses_given"] == me["doses_given"] + 1


def test_V2_assigning_opens_and_closes_access(visitor):
    visitor.login_admin()
    assert visitor.post("/admin/paravets/1/animals", json={"animal_id": 3}).status_code == 201
    assert visitor.post("/admin/paravets/1/animals", json={"animal_id": 3}).status_code == 409
    log = visitor.get("/admin/audit-log", params={"limit": 1}).json()["entries"][0]
    assert (log["action"], log["record_id"]) == ("assign", "3-2-1")
    visitor.login("9876598765", "paravet")
    assert visitor.get("/animals/3").status_code == 200
    visitor.login_admin()
    assert [visitor.delete("/admin/paravets/1/animals/3").status_code for _ in range(2)] == [200, 404]
    visitor.login("9876598765", "paravet")
    assert visitor.get("/animals/3").status_code == 404


def test_V3_only_approved_paravets_and_real_animals(api):
    new = api.db.execute(text("INSERT INTO paravets (name, phone) VALUES ('New', '9123456700') RETURNING paravet_id")).scalar()
    assert api.post(f"/admin/paravets/{new}/animals", json={"animal_id": 3}).status_code == 404
    assert api.post("/admin/paravets/1/animals", json={"animal_id": 999999}).status_code == 404
    assert api.post("/admin/paravets/1/animals", json={"animal_id": 3, "assigned_by": 2}).status_code == 422


@pytest.mark.parametrize("who", [("9876512345", "farmer"), ("9876598765", "paravet")])
def test_V4_only_admins_assign(visitor, who):
    visitor.login(*who)
    assert visitor.post("/admin/paravets/1/animals", json={"animal_id": 3}).status_code == 403
    assert visitor.delete("/admin/paravets/1/animals/1").status_code == 403


def test_V5_no_audit_entry_means_no_assignment(api, monkeypatch):
    from app import audit

    def broken(*args, **kwargs):
        raise RuntimeError("the audit log is down")
    monkeypatch.setattr(audit, "write", broken)
    with pytest.raises(RuntimeError):
        api.post("/admin/paravets/1/animals", json={"animal_id": 3})
    api.db.rollback()
    assert api.db.execute(text("SELECT count(*) FROM paravet_care WHERE animal_id = 3")).scalar() == 0


def test_V6_a_paravet_gets_only_their_own_care_list(visitor):
    visitor.db.execute(text("INSERT INTO paravets (name, phone, status) VALUES ('Other', '9123456700', 'active')"))
    visitor.login("9123456700", "paravet")
    assert ids(visitor.get("/animals")) == [] and visitor.get("/vaccinations").json()["count"] == 0
    assert visitor.get("/animals/1").status_code == 404
    assert visitor.post("/vaccinations", json={"animal_id": 1, "vaccine_id": 2, "given_on": TODAY}).status_code == 404


def test_V7_each_role_stays_in_its_own_lane(visitor):
    """Farmer 1 and paravet 1 are different people with the same number, so a missing role check would mix them up."""
    visitor.login("9876598765", "paravet")
    assert visitor.post("/animals", json={"species": "cow"}).status_code == 403
    visitor.login("9876512345")
    assert visitor.get("/paravets/me").status_code == visitor.delete("/vaccinations/1").status_code == 403
    visitor.login_admin()
    assert visitor.post("/animals", json={"species": "cow"}).status_code == 403
    assert visitor.patch("/animals/1", json={"base_version": 1, "status": "sold"}).status_code == 403
