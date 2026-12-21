"""Outbreak SMS: the people inside an alert's circle who switched SMS on get one SMS each. IDs (JJ1, JJ2...) match TESTING.md.
Demo villages: Hosahalli (1) and Gajanur (2), about 8.9 km apart. Ramesh is farmer 1, Geetha farmer 2, Lakshmi paravet 1."""
import pytest
from sqlalchemy import text

from app import outbreak_sms, sms



@pytest.fixture
def api(api):
    """Admin logged in. Ramesh lives in Hosahalli, Geetha in Gajanur, Lakshmi nowhere; nobody has SMS on yet."""
    for table in ("notify.settings", "notify.messages", "outbreak_alerts"):
        api.db.execute(text(f"DELETE FROM {table}"))
    api.db.execute(text("UPDATE farmers SET village_id = farmer_id, language = 'en'"))
    api.db.execute(text("UPDATE paravets SET village_id = NULL, language = 'en'"))
    api.sent.clear()
    global RAMESH, GEETHA, LAKSHMI
    phone = lambda sql: api.db.execute(text(sql)).scalar()
    RAMESH, GEETHA = phone("SELECT phone FROM farmers WHERE farmer_id = 1"), phone("SELECT phone FROM farmers WHERE farmer_id = 2")
    LAKSHMI = phone("SELECT phone FROM paravets WHERE paravet_id = 1")
    return api


def sms_on(api, role, user_id, on=True):
    api.db.execute(text("INSERT INTO notify.settings (role, user_id, sms) VALUES (:r, :u, :s) "
                        "ON CONFLICT (role, user_id) DO UPDATE SET sms = excluded.sms"), {"r": role, "u": user_id, "s": on})


def alert(api, village_id=1, radius_km=5, **more):
    answer = api.post("/admin/outbreaks", json={"disease": "FMD", "village_id": village_id, "radius_km": radius_km, **more})
    assert answer.status_code == 201, answer.text
    return answer.json()


def phones(api):
    return sorted(phone for phone, _ in api.sent)


def test_JJ1_only_people_inside_who_asked_get_one(api):
    sms_on(api, "farmer", 1)
    sms_on(api, "farmer", 2)          # Geetha asked, but Gajanur is outside 5 km
    r = alert(api, village_id=1, radius_km=5)
    assert phones(api) == [RAMESH]
    assert r["sms"] == {"sent": 1, "failed": 0, "still_waiting": 0, "sms_left_today": outbreak_sms.MOST_PER_DAY - 1}
    text_ = api.sent[0][1]
    assert text_.startswith("PashuSetu ALERT: FMD outbreak near Hosahalli, within 5 km.") and "paravet" in text_


def test_JJ2_no_sms_for_people_who_did_not_ask(api):
    sms_on(api, "farmer", 2, on=False)
    r = alert(api, village_id=1, radius_km=20)   # both villages inside; Ramesh has no setting, Geetha said no
    assert api.sent == [] and r["sms"]["sent"] == 0 and r["sms"]["still_waiting"] == 0


def test_JJ3_one_sms_per_person_per_alert(api):
    sms_on(api, "farmer", 1)
    r = alert(api)
    for _ in range(3):
        assert api.post(f"/admin/outbreaks/{r['alert_id']}/sms", json={}).json()["sent"] == 0
    assert phones(api) == [RAMESH]
    assert api.get(f"/admin/outbreaks/{r['alert_id']}/sms").json()["sent"] == 1


def test_JJ4_paravet_hears_about_animals_in_their_care(api):
    sms_on(api, "paravet", 1)
    alert(api, village_id=1, radius_km=5)        # Lakshmi lives nowhere, but looks after Ramesh's cows in Hosahalli
    assert phones(api) == [LAKSHMI] and "Check the animals in your care" in api.sent[0][1]
    api.sent.clear()
    api.db.execute(text("DELETE FROM paravet_care"))
    alert(api, village_id=1, radius_km=5, disease="LSD")
    assert api.sent == []


def test_JJ5_blocked_paravet_gets_none(api):
    sms_on(api, "paravet", 1)
    api.db.execute(text("UPDATE paravets SET status = 'blocked' WHERE paravet_id = 1"))
    alert(api)
    assert api.sent == []


def test_JJ6_ten_at_a_time_nearest_first(api, monkeypatch):
    monkeypatch.setattr(outbreak_sms, "send", lambda db, a, most=10, real=outbreak_sms.send: real(db, a, most=1))
    sms_on(api, "farmer", 1)
    sms_on(api, "farmer", 2)
    r = alert(api, village_id=1, radius_km=20)
    assert phones(api) == [RAMESH] and r["sms"]["still_waiting"] == 1     # Hosahalli is nearer
    assert api.post(f"/admin/outbreaks/{r['alert_id']}/sms", json={}).json()["still_waiting"] == 0
    assert phones(api) == sorted([GEETHA, RAMESH])


def test_JJ7_caps_keep_sms_for_login_codes(api):
    sms_on(api, "farmer", 1)
    api.db.execute(text(f"INSERT INTO notify.messages (role, user_id, status) "
                        f"SELECT 'farmer', 99, 'sent' FROM generate_series(1, {outbreak_sms.MOST_PER_DAY})"))
    r = alert(api)
    assert api.sent == [] and r["sms"] == {"sent": 0, "failed": 0, "still_waiting": 1, "sms_left_today": 0}


def test_JJ8_failed_sms_is_tried_again(api, monkeypatch):
    sms_on(api, "farmer", 1)
    monkeypatch.setattr(sms, "send_sms", lambda phone, message: False)
    r = alert(api)
    assert r["sms"]["failed"] == 1 and r["sms"]["still_waiting"] == 0
    monkeypatch.setattr(sms, "send_sms", lambda phone, message: api.sent.append((phone, message)) or True)
    assert api.post(f"/admin/outbreaks/{r['alert_id']}/sms", json={}).json()["sent"] == 1


def test_JJ9_admin_can_raise_without_sms(api):
    sms_on(api, "farmer", 1)
    r = alert(api, sms=False)
    assert api.sent == [] and "sms" not in r
    assert api.get(f"/admin/outbreaks/{r['alert_id']}/sms").json()["still_waiting"] == 1


def test_JJ10_closed_alert_sends_nothing(api):
    sms_on(api, "farmer", 1)
    r = alert(api, sms=False)
    api.post(f"/admin/outbreaks/{r['alert_id']}/close", json={"reason": "Over"})
    assert api.post(f"/admin/outbreaks/{r['alert_id']}/sms", json={}).status_code == 404
    assert api.sent == []


def test_JJ11_logged_and_no_phone_numbers_in_answers(api):
    sms_on(api, "farmer", 1)
    r = alert(api)
    assert RAMESH not in str(r) and RAMESH not in api.get(f"/admin/outbreaks/{r['alert_id']}/sms").text
    logged = api.db.execute(text("SELECT details FROM audit_log WHERE table_name = 'outbreak_alerts' ORDER BY log_id DESC LIMIT 1")).scalar()
    assert logged == "outbreak SMS: 1 sent, 0 failed"


def test_JJ12_only_admins(api):
    r = alert(api, sms=False)
    api.cookies.clear()
    assert api.login(RAMESH).status_code == 200
    assert api.post(f"/admin/outbreaks/{r['alert_id']}/sms", json={}).status_code == 403
    assert api.get(f"/admin/outbreaks/{r['alert_id']}/sms").status_code == 403


@pytest.mark.parametrize("role", ["farmer", "paravet"])
def test_JJ13_every_text_fits(role):
    long_village = "Kalasapura Hosa Agrahara Extension"
    english = outbreak_sms.write_sms(role, "FMD", long_village, 100, "en")
    assert len(english) <= 160 and english.isascii()
    kannada = outbreak_sms.write_sms(role, "FMD", long_village, 100, "kn")
    assert len(kannada) <= 134    # 2 SMS of 67 Kannada letters


def test_JJ14_kannada_speakers_get_kannada(api):
    sms_on(api, "farmer", 1)
    api.db.execute(text("UPDATE farmers SET language = 'kn' WHERE farmer_id = 1"))
    alert(api)
    assert api.sent[0][1].startswith("ಪಶುಸೇತು ಎಚ್ಚರಿಕೆ: Hosahalli ಬಳಿ FMD ರೋಗ")


def test_JJ15_admin_site_has_the_button():
    from pathlib import Path
    script = (Path(__file__).parent.parent / "app/static/admin.js").read_text(encoding="utf-8")
    assert 'button("Send SMS"' in script and "/sms`, {})" in script
