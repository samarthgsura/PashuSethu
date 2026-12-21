"""Offline sync tests. IDs (N1, O2...) match TESTING.md. Demo rows: cows 1 and 2 are Ramesh's, in Lakshmi's care. Cow 3 is Geetha's."""
import gzip
import json
import time
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.devices import signed_text
from sync_demo import Offline, Phone

TODAY = date.today().isoformat()
PARAVET, FARMER = "9876598765", "9876512345"


@pytest.fixture
def make(visitor, tmp_path):
    """make('paravet') logs in and registers a phone. The last one made is the one logged in."""
    def build(role="paravet", phone=None):
        visitor.cookies.clear()
        assert visitor.login(phone or (PARAVET if role == "paravet" else FARMER), role).status_code == 200
        p = Phone(visitor, tmp_path / f"{uuid.uuid4()}.db")
        assert p.register("Test phone").status_code == 201
        p.cookies = dict(visitor.cookies)
        return p
    visitor.db.execute(text("DELETE FROM vaccinations WHERE given_on = :d"), {"d": TODAY})
    return build


@pytest.fixture
def phone(make):
    return make()


def use(p):
    p.http.cookies.clear()
    p.http.cookies.update(p.cookies)
    return p


def one(p, type, **fields):
    p.write(type, **fields)
    return p.push()[0]


def status(p, asked):
    return p.http.request(**asked).status_code


def dose(**more):
    return {"animal_id": 1, "vaccine_id": 2, "given_on": TODAY, **more}


# ---------- N. Who may sync ----------
def test_N1_copied_request_refused(phone):
    asked = phone.sign("GET", "/v1/sync/pull")
    assert [status(phone, asked), status(phone, asked)] == [200, 409]


def test_N2_changed_request_refused(phone):
    asked = phone.sign("POST", "/v1/sync/push", b'{"operations": []}')
    assert status(phone, {**asked, "content": b'{"operations": [1]}'}) == 401
    asked = phone.sign("GET", "/v1/sync/pull?cursor=5")
    assert status(phone, {**asked, "url": "/v1/sync/pull?cursor=0"}) == 401
    for header, value in (("X-Nonce", "A" * 22), ("X-Timestamp", str(int(time.time()) + 1)), ("X-Signature", "AAAA"),
                          ("X-Signature", "not base64!"), ("X-Device-Id", str(uuid.uuid4())), ("X-Device-Id", "x")):
        assert status(phone, {**asked, "headers": {**asked["headers"], header: value}}) == 401, header
    assert status(phone, {**asked, "headers": {}}) == 401


def test_N3_old_request_refused_and_wrong_clock_repaired(phone):
    phone.clock_error = -3600
    answer = phone.http.request(**phone.sign("GET", "/v1/sync/pull"))
    assert answer.status_code == 401 and abs(int(answer.headers["x-server-time"]) - time.time()) < 5
    assert phone.pull() and abs(phone.clock_fix - 3600) < 5


def test_N4_login_alone_or_key_alone_is_not_enough(phone, tmp_path):
    thief = Phone(phone.http, tmp_path / "thief.db")  # has the login and the device number, not the key
    thief.device_id = phone.device_id
    assert status(phone, thief.sign("GET", "/v1/sync/pull")) == 401
    phone.http.cookies.clear()                         # has the key, not the login
    assert status(phone, phone.sign("GET", "/v1/sync/pull")) == 401


def test_N5_one_persons_phone_is_useless_with_another_login(make):
    paravet, farmer = make("paravet"), make("farmer")
    assert status(farmer, paravet.sign("GET", "/v1/sync/pull")) == 401


def test_N6_old_login_cannot_add_a_phone(phone, monkeypatch, tmp_path):
    later = time.time() + 11 * 60
    monkeypatch.setattr("app.routers.sync.time.time", lambda: later)
    assert Phone(phone.http, tmp_path / "x.db").register("Thief").status_code == 403


def test_N7_three_phones_at_most_and_keys_are_unique(phone, tmp_path):
    assert phone.register("Same key").status_code == 409
    assert [Phone(phone.http, tmp_path / f"{n}.db").register("More").status_code for n in range(3)] == [201, 201, 409]
    for key in ("", "AAAA", "not base64"):
        assert phone.http.post("/v1/sync/devices", json={"name": "Bad", "public_key": key}).status_code == 400


def test_N8_lost_phone_is_shut_out(make):
    lost, new = make(), make()
    assert len(new.http.get("/v1/sync/devices").json()["devices"]) == 2
    assert new.http.delete(f"/v1/sync/devices/{lost.device_id}").status_code == 200
    assert use(lost).http.get("/auth/me").status_code == 401        # its login is ended
    use(new)
    assert status(new, lost.sign("GET", "/v1/sync/pull")) == 401    # and its key is useless
    assert new.pull()
    farmer = make("farmer")
    assert farmer.http.delete(f"/v1/sync/devices/{new.device_id}").status_code == 404


def test_N9_admins_and_strangers_do_not_sync(visitor):
    assert visitor.get("/v1/sync/pull").status_code == 401
    visitor.login_admin()
    assert visitor.get("/v1/sync/pull").status_code == 403


def test_N10_blocked_paravet_is_out_at_once(phone):
    phone.http.db.execute(text("UPDATE paravets SET status = 'blocked' WHERE phone = :p"), {"p": PARAVET})
    assert status(phone, phone.sign("GET", "/v1/sync/pull")) == 401


# ---------- O. Sending records ----------
def test_O1_dose_is_saved_and_the_server_sets_the_due_date(phone):
    r = one(phone, "vaccination.add", **dose())
    row = phone.http.db.execute(text("SELECT v.*, c.repeat_months FROM vaccinations v JOIN vaccines c USING (vaccine_id) "
                                     "WHERE vaccination_id = :i"), {"i": r["record_id"]}).one()
    assert (row.farmer_id, row.paravet_id, row.repeat_months) == (1, 1, 12)
    assert row.next_due.year == date.today().year + 1 and r["version"] == 1


def test_O2_lost_answer_never_saves_twice(phone):
    count = lambda: phone.http.db.execute(text("SELECT count(*) FROM treatments")).scalar()
    before = count()
    phone.write("treatment.add", animal_id=1, medicine="Meloxicam", treated_on=TODAY)
    phone.lose_next_answer = True
    with pytest.raises(Offline):
        phone.push()
    assert phone.push()[0]["duplicate"] is True and count() == before + 1 and not phone.all("outbox")


def test_O3_same_number_with_other_data_refused(phone):
    op = phone.write("treatment.add", animal_id=1, medicine="Meloxicam", treated_on=TODAY)
    phone.push()
    phone.put("outbox", op, {"op_id": op, "type": "treatment.add", "animal_id": 1, "medicine": "Other", "treated_on": TODAY})
    assert phone.push()[0]["code"] == "op_id_reused"


def test_O4_one_bad_record_does_not_stop_the_others(phone):
    phone.write("vaccination.add", **dose(given_on="2999-01-01"))
    phone.write("vaccination.add", **dose())
    phone.write("vaccination.add", **dose(vaccine_id=1))
    assert [r["status"] for r in phone.push()] == ["rejected", "applied", "applied"]


def test_O5_bad_input_refused(phone):
    tomorrow = (date.today() + timedelta(days=2)).isoformat()
    bad = [dose(given_on=tomorrow), dose(given_on="2020-01-01"), dose(given_on="x"), dose(animal_id="1"), dose(animal_id=0),
           dose(animal_id=2 ** 31), dose(paravet_id=2), dose(next_due="2030-01-01"), dose(vaccine_id=None)]
    for fields in bad:
        assert one(phone, "vaccination.add", **fields)["code"] == "bad_data", fields
    assert one(phone, "animal.explode", animal_id=1)["code"] == "bad_data"
    assert one(phone, "treatment.add", animal_id=1, medicine="x" * 101, treated_on=TODAY)["code"] == "bad_data"
    assert one(phone, "animal.edit", animal_id=1, base_version=1)["code"] == "bad_data"
    for body in (b"", b"[]", b"{}", b"nope", b'{"operations": {}}', b'{"operations": []}', b"[" * 50_000,
                 json.dumps({"operations": [1] * 101}).encode()):
        assert status(phone, phone.sign("POST", "/v1/sync/push", body)) == 422, body[:20]
    answer = phone.http.request(**phone.sign("POST", "/v1/sync/push", b'{"operations": [1, null, {"op_id": 5}]}'))
    assert {r["code"] for r in answer.json()["results"]} == {"bad_data"}


def test_O6_sql_in_the_input_is_only_text(phone):
    nasty = "x'); DROP TABLE treatments; --"
    r = one(phone, "treatment.add", animal_id=1, medicine=nasty, treated_on=TODAY)
    assert phone.http.db.execute(text("SELECT medicine FROM treatments WHERE treatment_id = :i"),
                                 {"i": r["record_id"]}).scalar() == nasty


def test_O7_only_animals_in_your_care(make):
    paravet = make("paravet")
    for other in (3, 999_999):  # the same answer, whether the animal exists or not
        assert one(paravet, "vaccination.add", **dose(animal_id=other))["reason"] == "Animal not found."
    farmer = make("farmer")
    assert one(farmer, "health_report.add", animal_id=3, symptoms="fever")["code"] == "not_found"
    assert one(farmer, "health_report.add", animal_id=1, symptoms="fever", urgency="urgent")["status"] == "applied"


def test_O8_each_role_has_its_own_jobs(make):
    paravet = make("paravet")
    assert one(paravet, "health_report.add", animal_id=1, symptoms="fever")["code"] == "not_allowed"
    farmer = make("farmer")
    farmer.pull()
    for type, fields in (("vaccination.add", dose()),
                         ("treatment.add", {"animal_id": 1, "medicine": "Any", "treated_on": TODAY}),
                         ("animal.edit", {"animal_id": 1, "base_version": 1, "ear_tag": "999999999999"}),
                         ("record.delete", {"table": "vaccinations", "record_id": 1, "base_version": 1})):
        assert one(farmer, type, **fields)["code"] == "not_allowed", type


def test_O9_same_dose_twice_refused(phone):
    assert one(phone, "vaccination.add", **dose())["status"] == "applied"
    assert one(phone, "vaccination.add", **dose())["code"] == "already_recorded"


def test_O10_treatment_for_another_cows_report_refused(phone):
    report = phone.http.db.execute(text("INSERT INTO health_reports (animal_id, farmer_id, symptoms) "
                                        "VALUES (3, 2, 'limping') RETURNING report_id")).scalar()
    assert one(phone, "treatment.add", animal_id=1, medicine="Any", treated_on=TODAY, report_id=report)["code"] == "not_found"


# ---------- P. Two phones, one truth ----------
def test_P1_second_change_is_a_conflict(make):
    a, b = make("paravet"), make("farmer")
    use(a).pull(), use(b).pull()
    start = a.version("animals", 1)
    assert one(b, "animal.edit", animal_id=1, base_version=start, status="sold")["version"] == start + 1
    r = one(use(a), "animal.edit", animal_id=1, base_version=start, status="dead")
    assert (r["status"], r["server_version"], r["server_copy"]["status"]) == ("conflict", start + 1, "sold")
    assert a.http.db.execute(text("SELECT status FROM animals WHERE animal_id = 1")).scalar() == "sold"
    assert a.all("problem")  # kept, so the person can decide
    assert one(a, "animal.edit", animal_id=1, base_version=start + 1, status="dead")["status"] == "applied"


def test_P2_deleted_record_never_comes_back(make):
    a, b = make(), make()
    op = use(a).write("vaccination.add", **dose())
    made = a.push()[0]
    use(b).pull()
    key = f"vaccinations:{made['record_id']}"
    assert key in b.all("record")
    assert one(use(a), "record.delete", table="vaccinations", record_id=made["record_id"], base_version=1)["status"] == "applied"
    a.put("outbox", op, {"op_id": op, "type": "vaccination.add", **dose()})  # a late retry
    assert a.push()[0]["duplicate"] is True
    changes = use(b).pull()
    assert [(c["record_id"], c["deleted"], c["data"]) for c in changes] == [(made["record_id"], True, None)]
    assert key not in b.all("record")


def test_P3_only_the_writer_can_delete(phone):
    db = phone.http.db
    other = db.execute(text("INSERT INTO paravets (name, phone, status) VALUES ('Other', '9123456700', 'active') "
                            "RETURNING paravet_id")).scalar()
    shot = db.execute(text("INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on) "
                           "VALUES (1, 1, 3, :p, :d) RETURNING vaccination_id"), {"p": other, "d": TODAY}).scalar()
    assert one(phone, "record.delete", table="vaccinations", record_id=shot, base_version=1)["code"] == "not_found"


def test_P4_report_with_a_treatment_cannot_be_deleted(make):
    farmer = make("farmer")
    report = one(farmer, "health_report.add", animal_id=1, symptoms="fever")["record_id"]
    paravet = make("paravet")
    one(paravet, "treatment.add", animal_id=1, medicine="Any", treated_on=TODAY, report_id=report)
    assert one(use(farmer), "record.delete", table="health_reports", record_id=report, base_version=1)["code"] == "in_use"


def test_P5_used_ear_tag_refused(phone):
    phone.pull()
    v, taken = phone.version("animals", 1), phone.http.db.execute(text("SELECT ear_tag FROM animals WHERE animal_id = 3")).scalar()
    assert one(phone, "animal.edit", animal_id=1, base_version=v, ear_tag=taken)["code"] == "ear_tag_used"
    assert one(phone, "animal.edit", animal_id=1, base_version=v, ear_tag="555555555555")["version"] == v + 1


# ---------- Q. Getting changes ----------
def test_Q1_only_changes_are_sent(phone):
    assert len(phone.pull()) > 1
    assert phone.pull() == []
    one(phone, "vaccination.add", **dose())
    assert [c["table"] for c in phone.pull()] == ["vaccinations"]


def test_Q2_small_pages_miss_nothing_and_repeat_nothing(phone):
    for n in range(7):
        phone.write("treatment.add", animal_id=1, medicine=f"Medicine {n}", treated_on=TODAY)
    phone.push()
    whole = phone.send("GET", "/v1/sync/pull?cursor=0&limit=500")
    cursor, seen, more = 0, [], True
    while more:
        page = phone.send("GET", f"/v1/sync/pull?cursor={cursor}&limit=3")
        assert len(page["changes"]) <= 3
        cursor, more = page["cursor"], page["has_more"]
        seen += page["changes"]
    assert seen == whole["changes"] and cursor == whole["cursor"]


def test_Q3_nobody_gets_other_peoples_records(make):
    paravet, farmer = make("paravet"), make("farmer")
    assert {c["data"]["animal_id"] for c in use(paravet).pull()} == {1, 2}
    assert {c["data"]["animal_id"] for c in use(farmer).pull()} == {1, 2}
    assert "phone" not in json.dumps(farmer.all("record")).lower()


def test_Q4_new_cow_arrives_with_its_old_diary_and_leaves_again(phone):
    db = phone.http.db
    db.execute(text("DELETE FROM paravet_care WHERE animal_id = 2"))
    phone.pull()
    assert not any(r["data"]["animal_id"] == 2 for r in phone.all("record").values())
    db.execute(text("INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_by) VALUES (2, 1, 1, 1)"))
    assert {c["table"] for c in phone.pull()} >= {"animals", "vaccinations"}
    assert any(r["data"]["animal_id"] == 2 for r in phone.all("record").values())
    db.execute(text("DELETE FROM paravet_care WHERE animal_id = 2"))
    phone.pull()
    assert not any(r["data"]["animal_id"] == 2 for r in phone.all("record").values())


def test_Q5_cow_changes_owner(make):
    farmer = make("farmer")
    farmer.pull()
    farmer.http.db.execute(text("UPDATE animals SET farmer_id = 2 WHERE animal_id = 1"))
    farmer.pull()
    assert {r["data"]["animal_id"] for r in farmer.all("record").values()} == {2}
    geetha = make("farmer", farmer.http.db.execute(text("SELECT phone FROM farmers WHERE farmer_id = 2")).scalar())
    assert {"animals", "vaccinations", "treatments"} <= {c["table"] for c in geetha.pull() if c["data"]["animal_id"] == 1}


def test_Q6_server_restored_from_backup(phone):
    assert status(phone, phone.sign("GET", "/v1/sync/pull?cursor=999999999")) == 410


# ---------- R. Load ----------
def test_R1_size_limits_and_zip_bombs(phone):
    assert status(phone, phone.sign("POST", "/v1/sync/push", b"x" * 1_000_001)) == 413
    assert phone.http.post("/auth/otp/request", content=b"x" * 10_001).status_code == 413
    bomb = phone.sign("POST", "/v1/sync/push", gzip.compress(b"0" * 50_000_000))
    bomb["headers"]["Content-Encoding"] = "gzip"
    assert status(phone, bomb) == 413
    for broken in (b"not gzip", gzip.compress(b"{}")[:-4], gzip.compress(b"{}") + b"more"):
        asked = phone.sign("POST", "/v1/sync/push", broken)
        asked["headers"]["Content-Encoding"] = "gzip"
        assert status(phone, asked) == 400


def test_R2_too_many_requests_are_told_how_long_to_wait(phone):
    answers = [phone.http.request(**phone.sign("GET", "/v1/sync/pull")) for _ in range(61)]
    assert [a.status_code for a in answers] == [200] * 60 + [429]
    assert 1 <= int(answers[-1].headers["retry-after"]) <= 60


def test_R3_waiting_times_grow_and_differ():
    for n in range(12):
        waits = [Phone.wait_before(n) for _ in range(50)]
        assert max(waits) <= min(300, 2 ** n) and len(set(waits)) > 40
    assert Phone.wait_before(1, server_says=30) >= 30


def test_R4_busy_server_says_wait(visitor, monkeypatch):
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    def full(*args, **kwargs):
        raise PoolTimeout("no free connection")
    monkeypatch.setattr(visitor.db, "execute", full)
    answer = visitor.get("/health")
    assert answer.status_code == 503 and answer.headers["retry-after"] == "10" and "connection" not in answer.text


def test_R5_big_answers_are_zipped(phone):
    for n in range(20):
        phone.write("treatment.add", animal_id=1, medicine=f"Medicine {n}", treated_on=TODAY)
    phone.push()
    answer = phone.http.request(**phone.sign("GET", "/v1/sync/pull"))
    assert answer.headers["content-encoding"] == "gzip" and int(answer.headers["content-length"]) < len(answer.content) / 3


# ---------- S. The phone's own file ----------
def test_S1_phone_file_is_unreadable_and_cannot_be_edited(phone, tmp_path):
    op = phone.write("treatment.add", animal_id=1, medicine="Meloxicam", treated_on=TODAY)
    phone.pull()
    files = b"".join(f.read_bytes() for f in tmp_path.iterdir())
    for secret in (b"Meloxicam", b"Ramesh", b"123456789012"):
        assert secret not in files
    data = bytearray(phone.db.execute("SELECT data FROM box WHERE id = ?", (op,)).fetchone()[0])
    data[-1] ^= 1
    phone.db.execute("UPDATE box SET data = ? WHERE id = ?", (bytes(data), op))
    with pytest.raises(Exception):
        phone.all("outbox")


def test_S2_signed_text_covers_everything():
    base = ["device", "GET", "/a", "1", "n", b"body"]
    texts = {signed_text(*base)} | {signed_text(*[(x + (b"!" if i == 5 else "!")) if i == j else x for j, x in enumerate(base)])
                                    for i in range(6)}
    assert len(texts) == 7
