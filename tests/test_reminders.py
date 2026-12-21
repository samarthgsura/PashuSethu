"""Vaccine reminder tests. IDs (W1, W2...) match TESTING.md.
Demo rows: cows 1 and 2 are Ramesh's, in Lakshmi's care. Cow 3 is Geetha's."""
from datetime import timedelta

import pytest
from sqlalchemy import text

from app import reminders, sms
from app.records import india_today

RAMESH, GEETHA, LAKSHMI = "9876512345", "9876512346", "9876598765"
DAY = timedelta(days=1)


@pytest.fixture
def v(visitor):
    """Starts with no doses, no settings and no earlier messages."""
    for table in ("vaccinations", "notify.settings", "notify.messages"):
        visitor.db.execute(text(f"DELETE FROM {table}"))
    return visitor


def dose(v, days_left, animal=1, vaccine=1, given_days_ago=100):
    """A dose that is due in `days_left` days."""
    today = india_today()
    return v.db.execute(text("INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on, next_due) "
                             "SELECT animal_id, farmer_id, :v, 1, :g, :n FROM animals WHERE animal_id = :a RETURNING vaccination_id"),
                        {"a": animal, "v": vaccine, "g": today - given_days_ago * DAY, "n": today + days_left * DAY}).scalar_one()


def ask_for_sms(v, phone=RAMESH, role="farmer", on=True):
    v.login(phone, role)
    assert v.put("/reminders/settings", json={"sms": on}).json() == {"sms": on}
    v.sent.clear()  # forget the OTP


def listed(v):
    return [(r["animal_id"], r["stage"], r["days_left"]) for r in v.get("/reminders").json()["reminders"]]


# ---------- What is due ----------
@pytest.mark.parametrize("days, stage", [(8, None), (7, "soon"), (2, "soon"), (1, "now"), (0, "now"), (-1, "overdue"), (-90, "overdue")])
def test_W1_right_stage_for_each_day(v, days, stage):
    dose(v, days)
    v.login(RAMESH)
    assert listed(v) == ([(1, stage, days)] if stage else [])


def test_W2_a_newer_dose_cancels_the_old_reminder(v):
    dose(v, -5, given_days_ago=200)
    v.login(RAMESH)
    assert len(listed(v)) == 1 and v.get("/vaccinations/due").json()["count"] == 1
    newer = dose(v, 180, given_days_ago=0)
    assert listed(v) == [] and v.get("/vaccinations/due").json()["count"] == 0
    dose(v, 3, vaccine=2)                                     # another vaccine still counts
    assert listed(v) == [(1, "soon", 3)]
    v.db.execute(text("DELETE FROM vaccinations WHERE vaccination_id = :i"), {"i": newer})
    assert (1, "overdue", -5) in listed(v)                    # the newer one was a mistake and was removed


def test_W3_sold_and_dead_animals_need_no_vaccine(v):
    dose(v, 3, animal=1), dose(v, 3, animal=2)
    v.db.execute(text("UPDATE animals SET status = 'sold' WHERE animal_id = 1"))
    v.login(RAMESH)
    assert [a for a, *_ in listed(v)] == [2] and v.get("/vaccinations/due").json()["count"] == 1
    v.login(LAKSHMI, "paravet")
    assert v.get("/paravets/me").json()["doses_due"] == 0


def test_W4_everyone_sees_only_their_own(v):
    dose(v, 3, animal=1), dose(v, 3, animal=3)
    assert v.get("/reminders").status_code == 401
    for phone, role, animals in ((RAMESH, "farmer", [1]), (GEETHA, "farmer", [3]), (LAKSHMI, "paravet", [1])):
        v.login(phone, role)
        assert [a for a, *_ in listed(v)] == animals
        assert v.get("/admin/reminders").status_code == v.post("/admin/reminders/send", json={}).status_code == 403
    v.login_admin()
    assert v.get("/reminders").status_code == 403


# ---------- Who gets an SMS ----------
def test_W5_no_sms_unless_the_person_asked(v):
    dose(v, 3)
    assert reminders.send(v.db)["sent"] == 0 and v.sent == []
    ask_for_sms(v)
    ask_for_sms(v, on=False)
    assert reminders.send(v.db)["sent"] == 0 and v.sent == []
    ask_for_sms(v)
    assert reminders.send(v.db)["sent"] == 1 and [p for p, _ in v.sent] == [RAMESH]


def test_W6_each_reminder_is_sent_once(v, monkeypatch):
    dose(v, 7)
    ask_for_sms(v)
    assert [reminders.send(v.db)["sent"] for _ in range(3)] == [1, 0, 0]
    start, counts = india_today(), []
    for days in range(1, 40):  # run it every day for 39 more days
        monkeypatch.setattr(reminders, "india_today", lambda: start + days * DAY)
        counts.append(reminders.send(v.db)["sent"])
    assert sum(counts) == 2 and counts[5] == 1 and counts[7] == 1  # the day before, and the day after


def test_W7_many_animals_make_one_sms(v):
    for animal in (1, 2):
        for vaccine in (1, 2, 3):
            dose(v, -2 if vaccine == 1 else 4, animal, vaccine)
    ask_for_sms(v)
    reminders.send(v.db)
    assert len(v.sent) == 1 and v.sent[0][1].startswith("PashuSetu: 6 vaccines due for 2 animals (2 overdue). First: FMD, cow (tag ..9012)")


def test_W8_every_text_fits_in_one_sms():
    long = {"species": "buffalo", "ear_tag": "123456789012", "animal_id": 2 ** 31 - 1, "vaccine": "V" * 30,
            "next_due": india_today().replace(month=9, day=28), "stage": "overdue"}
    for role in ("farmer", "paravet"):
        for items in ([long], [long] * 200, [{**long, "ear_tag": None, "species": None}]):
            text_ = reminders.write_sms(role, items)
            assert len(text_) <= 160 and text_.isascii(), text_


def test_W9_failed_sms_is_tried_again(v, monkeypatch):
    dose(v, 3)
    ask_for_sms(v)
    with monkeypatch.context() as m:
        m.setattr(sms, "send_sms", lambda *a: False)
        assert reminders.send(v.db) | {"sms_left_today": 0} == {"sent": 0, "failed": 1, "still_waiting": 0, "sms_left_today": 0}
    assert reminders.send(v.db)["sent"] == 1


def test_W10_caps_keep_sms_for_otps(v, monkeypatch):
    monkeypatch.setattr(reminders, "MOST_PER_DAY", 1)
    dose(v, 3, animal=1), dose(v, 0, animal=3)
    ask_for_sms(v), ask_for_sms(v, GEETHA)
    r = reminders.send(v.db)
    assert (r["sent"], r["still_waiting"], r["sms_left_today"]) == (1, 1, 0)
    assert [p for p, _ in v.sent] == [GEETHA]  # the most urgent one went first
    assert reminders.send(v.db)["sent"] == 0
    v.db.execute(text("UPDATE notify.messages SET created_at = created_at - interval '2 days'"))
    assert reminders.send(v.db)["sent"] == 1
    monkeypatch.setattr(reminders, "MOST_PER_DAY", 30)  # now only the monthly cap is in the way
    for most, left in ((3, 1), (2, 0), (1, 0)):
        monkeypatch.setattr(reminders, "MOST_PER_MONTH", most)
        assert reminders.left_to_send(v.db) == left


def test_W11_blocked_paravet_gets_no_sms(v):
    dose(v, 3)
    ask_for_sms(v, LAKSHMI, "paravet")
    v.db.execute(text("UPDATE paravets SET status = 'blocked' WHERE paravet_id = 1"))
    assert reminders.send(v.db)["sent"] == 0 and v.sent == []


# ---------- Admin ----------
def test_W12_admin_previews_then_sends_and_it_is_logged(v):
    dose(v, 3)
    ask_for_sms(v)
    v.login_admin()
    seen = v.get("/admin/reminders").json()
    assert seen["waiting"] == 1 and seen["people"][0]["phone"] == "******2345" and RAMESH not in str(seen)
    assert v.sent == []  # looking sends nothing
    assert v.post("/admin/reminders/send", json={}).json()["sent"] == 1
    assert v.sent == [(RAMESH, seen["people"][0]["text"])]
    assert v.post("/admin/reminders/send", json={}).json()["sent"] == 0
    log = [e["details"] for e in v.get("/admin/audit-log").json()["entries"] if e["action"] == "alert"]
    assert log == ["vaccine reminders: 1 sent, 0 failed"]  # the second press sent nothing, so it isn't logged


def test_W13_settings_input_is_checked(v):
    v.login(RAMESH)
    for bad in ({"sms": "yes"}, {"sms": 1}, {}, {"sms": True, "user_id": 2}):
        assert v.put("/reminders/settings", json=bad).status_code == 422
    assert v.get("/reminders").json()["sms"] is False
