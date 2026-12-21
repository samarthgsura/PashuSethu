"""Sick report and treatment API tests. IDs (X1, Y2...) match TESTING.md.
Demo rows: cows 1 and 2 are Ramesh's, in Lakshmi's care. Cow 3 is Geetha's. Report 1 (cow 1) has a treatment."""
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.records import india_today

TODAY = india_today().isoformat()


@pytest.fixture
def as_(visitor):
    """as_("ramesh") logs that person in."""
    people = {"ramesh": ("9876512345", "farmer"), "geetha": ("9876512346", "farmer"), "lakshmi": ("9876598765", "paravet")}

    def switch(name):
        visitor.db.execute(text("DELETE FROM auth.rate_limits"))
        assert visitor.login(*people[name]).status_code == 200
        return visitor
    return switch


def report(v, animal=1, symptoms="limping", **more):
    return v.post("/sick-reports", json={"animal_id": animal, "symptoms": symptoms, **more})


def treat(v, animal=1, medicine="Meloxicam", **more):
    return v.post("/treatments", json={"animal_id": animal, "medicine": medicine, "treated_on": TODAY, **more})


# ---------- X. Sick reports ----------
def test_X1_report_goes_from_farmer_to_paravet_to_treated(as_):
    r = report(as_("ramesh"), urgency="urgent")
    assert r.status_code == 201 and (r.json()["status"], r.json()["owner"], r.json()["urgency"]) == ("open", "Ramesh", "urgent")
    rid = r.json()["report_id"]
    v = as_("lakshmi")
    assert rid in [x["report_id"] for x in v.get("/sick-reports", params={"status": "open"}).json()["reports"]]
    t = treat(v, report_id=rid)
    assert t.status_code == 201 and (t.json()["for"], t.json()["paravet"]) == ("limping", "Lakshmi")
    v = as_("ramesh")
    seen = v.get(f"/sick-reports/{rid}").json()
    assert seen["status"] == "treated" and [x["medicine"] for x in seen["treatments"]] == ["Meloxicam"]
    assert rid not in [x["report_id"] for x in v.get("/sick-reports", params={"status": "open"}).json()["reports"]]


def test_X2_order_is_open_then_urgent_then_oldest(as_):
    v = as_("ramesh")
    a = report(v, symptoms="cough").json()["report_id"]
    b = report(v, symptoms="fever", urgency="urgent").json()["report_id"]
    c = report(v, animal=2, symptoms="bleeding", urgency="urgent").json()["report_id"]
    assert [r["report_id"] for r in v.get("/sick-reports").json()["reports"]] == [b, c, a, 1]  # report 1 is treated
    assert [r["report_id"] for r in v.get("/sick-reports", params={"skip": 1, "limit": 2}).json()["reports"]] == [c, a]
    assert [r["report_id"] for r in v.get("/sick-reports", params={"animal_id": 2}).json()["reports"]] == [c]


def test_X3_only_your_own_animals(as_, visitor):
    assert visitor.get("/sick-reports").status_code == visitor.get("/treatments").status_code == 401
    rid = report(as_("ramesh")).json()["report_id"]
    v = as_("geetha")
    assert report(v, animal=1).status_code == report(v, animal=999999).status_code == 404
    assert v.get("/sick-reports").json()["count"] == v.get("/treatments").json()["count"] == 0
    assert v.get(f"/sick-reports/{rid}").status_code == v.delete(f"/sick-reports/{rid}").status_code == 404
    cow3 = report(v, animal=3).json()["report_id"]
    v = as_("lakshmi")
    assert v.get(f"/sick-reports/{rid}").status_code == 200 and v.get(f"/sick-reports/{cow3}").status_code == 404
    assert treat(v, animal=3).status_code == 404


def test_X4_each_role_does_its_own_job(as_, visitor):
    assert treat(as_("ramesh")).status_code == 403 and visitor.delete("/treatments/1").status_code == 403
    assert report(as_("lakshmi")).status_code == 403 and visitor.delete("/sick-reports/1").status_code == 403
    visitor.login_admin()
    assert report(visitor).status_code == treat(visitor).status_code == 403
    assert visitor.get("/sick-reports").json()["count"] >= 1


def test_X5_same_open_report_twice_refused(as_):
    v = as_("ramesh")
    rid = report(v).json()["report_id"]
    again = report(v, symptoms="  LIMPING ")
    assert again.status_code == 409 and "already reported" in again.json()["detail"]
    assert report(v, animal=2).status_code == 201
    treat(as_("lakshmi"), report_id=rid)
    assert report(as_("ramesh")).status_code == 201  # sick again after treatment


def test_X6_undo_only_before_treatment(as_):
    v = as_("ramesh")
    rid = report(v).json()["report_id"]
    tid = treat(as_("lakshmi"), report_id=rid).json()["treatment_id"]
    r = as_("ramesh").delete(f"/sick-reports/{rid}")
    assert r.status_code == 409 and "treatment" in r.json()["detail"]
    assert as_("lakshmi").delete(f"/treatments/{tid}").status_code == 200
    v = as_("ramesh")
    assert v.get(f"/sick-reports/{rid}").json()["status"] == "open"  # opened again
    assert [v.delete(f"/sick-reports/{rid}").status_code for _ in range(2)] == [200, 404]


def test_X7_bad_input_refused(as_):
    v = as_("ramesh")
    for bad in ({"symptoms": ""}, {"symptoms": " x "}, {"symptoms": "x" * 201}, {"symptoms": "a\nb"}, {"urgency": "now"},
                {"farmer_id": 2}, {"created_at": "2020-01-01"}, {"animal_id": "1"}):
        assert v.post("/sick-reports", json={"animal_id": 1, "symptoms": "fever", **bad}).status_code == 422, bad
    nasty = "x'); DROP TABLE health_reports; --"
    assert report(v, symptoms=nasty).json()["symptoms"] == nasty
    assert v.get("/sick-reports", params={"status": "closed"}).status_code == 422


# ---------- Y. Treatments ----------
def test_Y1_treatment_without_a_report(as_):
    v = as_("lakshmi")
    t = treat(v, medicine="Deworming").json()
    assert (t["report_id"], t["for"]) == (None, None)
    assert t in v.get("/treatments", params={"animal_id": 1}).json()["treatments"]
    assert "Deworming" in [x["medicine"] for x in v.get("/animals/1/history").json()["treatments"]]


def test_Y2_report_must_be_about_the_same_animal(as_):
    rid = report(as_("ramesh"), animal=2).json()["report_id"]
    v = as_("lakshmi")
    assert treat(v, animal=1, report_id=rid).status_code == treat(v, report_id=999999).status_code == 404


def test_Y3_double_tap_is_saved_once(as_):
    v = as_("lakshmi")
    assert [treat(v).status_code, treat(v, medicine="meloxicam").status_code, treat(v, medicine="Other").status_code] == [201, 409, 201]
    v.db.execute(text("UPDATE sync.records SET changed_at = changed_at - interval '3 minutes' WHERE table_name = 'treatments'"))
    assert treat(v).status_code == 201  # a real second dose later


def test_Y4_bad_input_refused(as_):
    v = as_("lakshmi")
    later, old = (india_today() + timedelta(days=1)).isoformat(), (india_today() - timedelta(days=366)).isoformat()
    for bad in ({"treated_on": later}, {"treated_on": old}, {"medicine": ""}, {"medicine": "x" * 101}, {"paravet_id": 2}, {"report_id": 0}):
        assert treat(v, **bad).status_code == 422, bad


def test_Y5_only_the_writer_can_undo(as_):
    v = as_("lakshmi")
    other = v.db.execute(text("INSERT INTO paravets (name, phone, status) VALUES ('Other', '9123456700', 'active') RETURNING paravet_id")).scalar()
    theirs = v.db.execute(text("INSERT INTO treatments (animal_id, farmer_id, paravet_id, treated_on, medicine) "
                               "VALUES (1, 1, :p, :d, 'Any') RETURNING treatment_id"), {"p": other, "d": TODAY}).scalar()
    mine = treat(v).json()["treatment_id"]
    assert v.delete(f"/treatments/{theirs}").status_code == 404
    assert [v.delete(f"/treatments/{mine}").status_code for _ in range(2)] == [200, 404]


def test_Y6_online_records_reach_offline_phones(as_):
    rid = report(as_("ramesh")).json()["report_id"]
    tid = treat(as_("lakshmi"), report_id=rid).json()["treatment_id"]
    v = as_("lakshmi")
    v.delete(f"/treatments/{tid}")
    rows = {(r.table_name, r.record_id): r.deleted for r in v.db.execute(text("SELECT * FROM sync.records"))}
    assert rows[("health_reports", rid)] is False and rows[("treatments", tid)] is True
