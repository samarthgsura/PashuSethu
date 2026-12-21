"""The admin dashboard. Each test changes the data and expects exactly the right numbers to move."""
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.records import india_today
from test_outbreaks import as_person, raise_alert

TODAY = india_today()


def see(api, **query):
    answer = api.get("/admin/dashboard", params=query)
    assert answer.status_code == 200, answer.text
    return answer.json()


def dose(api, animal, farmer, vaccine, given, due):
    api.db.execute(text("INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on, next_due) VALUES (:a, :f, :v, 1, :g, :d)"),
                   {"a": animal, "f": farmer, "v": vaccine, "g": TODAY - timedelta(days=given), "d": TODAY + timedelta(days=due)})


def test_totals(api):
    assert see(api)["totals"] == {"farmers": 2, "paravets": 1, "villages": 2, "animals": 3, "animals_by_species": {"cow": 2, "buffalo": 1}}
    api.db.execute(text("UPDATE animals SET status = 'sold' WHERE animal_id = 3"))
    api.db.execute(text("UPDATE paravets SET status = 'blocked'"))
    now = see(api)
    assert (now["totals"]["animals"], now["totals"]["paravets"], now["totals"]["animals_by_species"]) == (2, 0, {"cow": 2})
    assert now["attention"]["animals_without_paravet"] == 2  # a blocked paravet looks after nobody


def test_overdue_and_due_soon(api):
    before = see(api)["attention"]
    assert (before["doses_overdue"], before["doses_due_7_days"]) == (0, 0)
    dose(api, 1, 1, 2, 300, -1)   # overdue since yesterday
    dose(api, 1, 1, 3, 300, 0)    # due today: not late yet
    dose(api, 2, 1, 3, 300, 7)    # the last day that counts as soon
    dose(api, 3, 2, 3, 300, 8)    # one day too far
    now = see(api)["attention"]
    assert (now["doses_overdue"], now["doses_due_7_days"]) == (1, 2)
    dose(api, 1, 1, 2, 0, 365)    # a newer dose ends the old one
    assert see(api)["attention"]["doses_overdue"] == 0
    dose(api, 2, 1, 4, 300, -5)
    assert see(api)["attention"]["doses_overdue"] == 1
    api.db.execute(text("UPDATE animals SET status = 'dead' WHERE animal_id = 2"))
    assert see(api)["attention"]["doses_overdue"] == 0


def test_numbers_agree_with_the_other_pages(api):
    dose(api, 1, 1, 2, 300, -3)
    dose(api, 3, 2, 4, 300, 5)
    api.db.execute(text("INSERT INTO health_reports (animal_id, farmer_id, symptoms, urgency) VALUES (3, 2, 'limping', 'urgent'), (2, 1, 'fever', 'can_wait')"))
    now = see(api)["attention"]
    due = api.get("/vaccinations/due", params={"days": 7}).json()["due"]
    assert now["doses_overdue"] == sum(d["overdue"] for d in due) == 1
    assert now["doses_due_7_days"] == sum(not d["overdue"] for d in due) == 1
    waiting = api.get("/sick-reports", params={"status": "open"}).json()
    assert now["sick_open"] == waiting["count"] == 2 and now["sick_urgent"] == 1
    assert now["paravets_waiting"] == api.get("/admin/paravets").json()["count"]


def test_coverage(api):
    cover = lambda: {c["vaccine"]: (c["protected"], c["animals"], c["percent"]) for c in see(api)["coverage"]}
    api.db.execute(text("DELETE FROM vaccinations"))
    dose(api, 1, 1, 1, 10, 100)
    dose(api, 2, 1, 1, 300, 0)     # the last protected day
    dose(api, 3, 2, 1, 300, -1)
    # Cow 3 (Geetha's buffalo) is still waiting for a paravet's check, so it is not counted at all.
    assert cover() == {"FMD": (2, 2, 100), "LSD": (0, 2, 0), "HS": (0, 2, 0), "BQ": (0, 2, 0)}
    api.db.execute(text("ALTER TABLE animals DISABLE TRIGGER animal_check_rules"))  # a check can't be undone; the test is rolled back
    api.db.execute(text("UPDATE animals SET checked_at = NULL, checked_by = NULL WHERE animal_id = 2"))
    assert cover()["FMD"] == (1, 1, 100)
    api.db.execute(text("UPDATE animals SET checked_at = NULL, checked_by = NULL"))
    assert cover()["FMD"] == (0, 0, None)
    api.db.execute(text("UPDATE animals SET status = 'sold'"))
    assert cover()["FMD"] == (0, 0, None)


def test_weeks(api):
    api.db.execute(text("DELETE FROM treatments"))
    api.db.execute(text("DELETE FROM health_reports"))
    api.db.execute(text("DELETE FROM vaccinations"))
    monday = TODAY - timedelta(days=TODAY.weekday())
    dose(api, 1, 1, 1, TODAY.weekday(), 100)      # this Monday
    dose(api, 2, 1, 1, TODAY.weekday() + 1, 100)  # the Sunday before: last week
    dose(api, 3, 2, 1, 300, 100)                  # long ago
    api.db.execute(text("INSERT INTO health_reports (animal_id, farmer_id) VALUES (1, 1)"))
    weeks = see(api)["weeks"]
    assert len(weeks) == 8 and weeks[-1]["monday"] == monday.isoformat() and weeks[0]["monday"] == (monday - timedelta(weeks=7)).isoformat()
    assert [w["doses"] for w in weeks] == [0] * 6 + [1, 1] and [w["sick_reports"] for w in weeks] == [0] * 7 + [1]
    assert len(see(api, weeks=1)["weeks"]) == 1 and len(see(api, weeks=52)["weeks"]) == 52


def test_report_just_after_midnight_in_india_counts_in_the_new_week(api):
    """The server may run in another time zone."""
    monday = TODAY - timedelta(days=TODAY.weekday())
    api.db.execute(text("DELETE FROM treatments"))
    api.db.execute(text("DELETE FROM health_reports"))
    api.db.execute(text("SET LOCAL TimeZone = 'UTC'"))
    api.db.execute(text("INSERT INTO health_reports (animal_id, farmer_id, created_at) VALUES (1, 1, (CAST(:m AS date) - 1) + time '18:31')"), {"m": monday})
    assert see(api)["weeks"][-1]["sick_reports"] == 1


def test_villages_that_need_help(api):
    assert see(api)["villages"] == []
    dose(api, 1, 1, 2, 300, -3)
    dose(api, 2, 1, 2, 300, -3)
    api.db.execute(text("INSERT INTO health_reports (animal_id, farmer_id) VALUES (3, 2)"))
    assert see(api)["villages"] == [{"village": "Hosahalli", "doses_overdue": 2, "sick_open": 0}, {"village": "Gajanur", "doses_overdue": 0, "sick_open": 1}]
    api.db.execute(text("UPDATE farmers SET village_id = NULL WHERE farmer_id = 1"))
    now = see(api)
    assert {"village": None, "doses_overdue": 2, "sick_open": 0} in now["villages"] and now["attention"]["farmers_without_village"] == 1


def test_only_the_five_worst_villages_are_shown(api):
    for n in range(1, 8):  # village V1 has 1 sick animal, V7 has 7
        v = api.db.execute(text("INSERT INTO villages (name) VALUES (:n) RETURNING village_id"), {"n": f"V{n}"}).scalar()
        f = api.db.execute(text("INSERT INTO farmers (name, phone, village_id) VALUES ('F', :p, :v) RETURNING farmer_id"), {"p": f"T{n}", "v": v}).scalar()
        a = api.db.execute(text("INSERT INTO animals (farmer_id) VALUES (:f) RETURNING animal_id"), {"f": f}).scalar()
        api.db.execute(text("INSERT INTO health_reports (animal_id, farmer_id) SELECT :a, :f FROM generate_series(1, :n)"), {"a": a, "f": f, "n": n})
    assert [(v["village"], v["sick_open"]) for v in see(api)["villages"]] == [("V7", 7), ("V6", 6), ("V5", 5), ("V4", 4), ("V3", 3)]


def test_open_alerts_and_waiting_paravets(api):
    alert = raise_alert(api).json()["alert_id"]
    api.db.execute(text("INSERT INTO paravets (name, phone) VALUES ('Suresh', '9123456702')"))
    now = see(api)["attention"]
    assert now["outbreaks_open"] == 1 and now["paravets_waiting"] == 1
    api.post(f"/admin/outbreaks/{alert}/close", json={"reason": "No new cases"})
    assert see(api)["attention"]["outbreaks_open"] == 0


def test_works_with_an_empty_database(api):
    for table in ("treatments", "health_reports", "vaccinations", "paravet_care", "animals", "farmers"):
        api.db.execute(text(f"DELETE FROM {table}"))
    now = see(api)
    assert now["totals"]["animals"] == 0 and now["totals"]["animals_by_species"] == {} and now["villages"] == []


def test_no_personal_data(api):
    api.db.execute(text("INSERT INTO health_reports (animal_id, farmer_id, symptoms) VALUES (1, 1, 'fever')"))
    answer = api.get("/admin/dashboard").text
    for private in ("Ramesh", "Geetha", "Lakshmi", "98765", "fever", "1234567890"):
        assert private not in answer


def test_admins_only(api):
    for role in ("farmer", "paravet"):
        assert as_person(api, role, 1).get("/admin/dashboard").status_code == 403
    api.cookies.clear()
    assert api.get("/admin/dashboard").status_code == 401


@pytest.mark.parametrize("weeks", ["0", "53", "-1", "x", "1; DROP TABLE animals"])
def test_bad_weeks(api, weeks):
    assert api.get("/admin/dashboard", params={"weeks": weeks}).status_code == 422
