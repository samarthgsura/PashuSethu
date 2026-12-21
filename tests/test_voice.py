"""Voice notes on sick reports (TESTING.md, DD). Demo rows: cow 1 is Ramesh's (farmer 1), in Lakshmi's care. Cow 3 is
Geetha's (farmer 2), with no paravet. Report 1 was already treated."""
import pytest
from sqlalchemy import text

from app.main import app
from app.routers.health import MAX_VOICE
from test_outbreaks import as_person

WEBM, OGG, MP4 = b"\x1a\x45\xdf\xa3" + b"w" * 200, b"OggS" + b"o" * 200, b"\x00\x00\x00\x18ftypM4A " + b"m" * 200


def put(api, report, data=WEBM, kind="audio/webm"):
    return api.put(f"/sick-reports/{report}/voice", content=data, headers={"Content-Type": kind})


@pytest.fixture
def report(visitor):
    """A new, untreated report on cow 1, by Ramesh, who is logged in."""
    r = as_person(visitor, "farmer", 1).post("/sick-reports", json={"animal_id": 1, "symptoms": "Voice note"})
    assert r.status_code == 201, r.text
    assert r.json()["has_voice"] is False
    return r.json()["report_id"]


def test_DD1_record_hear_replace_delete(visitor, report):
    url = f"/sick-reports/{report}/voice"
    assert visitor.get(url).status_code == 404
    for data, kind in ((WEBM, "audio/webm;codecs=opus"), (OGG, "audio/ogg"), (MP4, "audio/mp4")):
        assert put(visitor, report, data, kind).json() == {"report_id": report, "has_voice": True, "bytes": len(data)}
        heard = visitor.get(url)
        assert heard.content == data and heard.headers["content-type"] == kind.split(";")[0]
        assert heard.headers["cache-control"] == "no-store" and heard.headers["x-content-type-options"] == "nosniff"
    assert [r["has_voice"] for r in visitor.get("/sick-reports").json()["reports"] if r["report_id"] == report] == [True]
    assert visitor.delete(url).json()["has_voice"] is False
    assert visitor.get(url).status_code == visitor.delete(url).status_code == 404
    assert any(r["report_id"] == report for r in visitor.get("/sick-reports").json()["reports"])  # the report stays


def test_DD2_only_the_right_people_hear_it(visitor, report):
    put(visitor, report)
    url = f"/sick-reports/{report}/voice"
    assert as_person(visitor, "paravet", 1).get(url).content == WEBM
    assert as_person(visitor, "farmer", 2).get(url).status_code == 404
    visitor.db.execute(text("DELETE FROM paravet_care WHERE animal_id = 1"))
    assert as_person(visitor, "paravet", 1).get(url).status_code == 404  # no longer looks after the cow
    visitor.cookies.clear()
    assert visitor.get(url).status_code == 401
    assert visitor.login_admin().status_code == 200 and visitor.get(url).content == WEBM


def test_DD3_only_the_farmer_who_wrote_the_report_can_change_it(visitor, report):
    put(visitor, report)
    url = f"/sick-reports/{report}/voice"
    assert put(as_person(visitor, "farmer", 2), report, OGG, "audio/ogg").status_code == visitor.delete(url).status_code == 404
    assert put(as_person(visitor, "paravet", 1), report).status_code == visitor.delete(url).status_code == 403
    visitor.cookies.clear()
    assert put(visitor, report).status_code == 401
    assert as_person(visitor, "farmer", 1).get(url).content == WEBM


def test_DD4_the_database_itself_blocks_other_farmers(visitor, report):
    """Even if the code forgot to check, Row Level Security would not change someone else's report."""
    db = visitor.db
    change = text("UPDATE health_reports SET voice_note = 'x', voice_type = 'audio/ogg' WHERE report_id = :r")
    for who, rows in ((("farmer", "2"), 0), (("paravet", "1"), 0), (("farmer", "1"), 1)):
        with db.begin_nested() as point:
            db.execute(text("SELECT set_config('app.role', :a, true), set_config('app.user_id', :b, true)"), {"a": who[0], "b": who[1]})
            db.execute(text("SET LOCAL ROLE pashusetu_app"))
            assert db.execute(change, {"r": report}).rowcount == rows, who
            point.rollback()
    db.execute(text("RESET ROLE"))


def test_DD5_a_treated_report_is_closed(visitor):
    assert put(as_person(visitor, "farmer", 1), 1).status_code == 409


def test_DD6_wrong_files_are_refused(visitor, report):
    for data, kind, code in ((b"<script>alert(1)</script>", "audio/webm", 422), (b"MZ" + WEBM, "audio/webm", 422), (b"", "audio/webm", 422),
                             (WEBM, "audio/ogg", 422), (b"ftyp", "audio/mp4", 422), (WEBM, "text/html", 415), (WEBM, "video/webm", 415), (WEBM, "", 415)):
        assert put(visitor, report, data, kind).status_code == code, (data[:10], kind)
    assert visitor.get(f"/sick-reports/{report}/voice").status_code == 404


def test_DD7_size_limit(visitor, report):
    full = WEBM + b"w" * (MAX_VOICE - len(WEBM))
    assert put(visitor, report, full).status_code == 200
    assert put(visitor, report, full + b"w").status_code == 413
    for other in (f"/sick-reports/{report}/voice/x", "/sick-reports", f"/x/sick-reports/{report}/voice"):  # the big limit is for this one API
        assert visitor.put(other, content=full).status_code == 413, other


def test_DD8_at_most_20_an_hour(visitor, report):
    assert [put(visitor, report).status_code for _ in range(21)] == [200] * 20 + [429]


def test_DD9_the_paravets_phone_hears_about_it(visitor, report):
    """Offline phones ask what changed. A new voice note must count as a change of the report."""
    newest = lambda: visitor.db.execute(text("SELECT max(seq) FROM sync.records WHERE table_name = 'health_reports'")).scalar()
    before = newest()
    put(visitor, report)
    assert newest() > before


def test_DD10_lists_never_load_the_sound(visitor, report):
    from app.models import HealthReport
    assert "voice_note" not in HealthReport.__table__.columns
    put(visitor, report, WEBM * 100)
    assert len(visitor.get("/sick-reports").content) < 5000


def test_DD11_docs_show_how_to_send_it():
    body = app.openapi()["paths"]["/sick-reports/{report_id}/voice"]["put"]["requestBody"]["content"]
    assert set(body) == {"audio/webm", "audio/ogg", "audio/mp4"}


def test_DD12_database_rules(db):
    import psycopg
    from conftest import must_fail
    for change in ("voice_note = 'x'", "voice_type = 'audio/ogg'", "voice_note = '', voice_type = 'audio/ogg'",
                   "voice_note = 'x', voice_type = 'text/html'", "voice_note = convert_to(repeat('x', 500001), 'UTF8'), voice_type = 'audio/ogg'"):
        must_fail(db, f"UPDATE health_reports SET {change} WHERE report_id = 1", psycopg.errors.CheckViolation)
