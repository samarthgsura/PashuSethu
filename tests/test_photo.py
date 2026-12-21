"""Photos on sick reports, and the photo AI's result (TESTING.md, GG). Demo rows: cow 1 is Ramesh's (farmer 1), in Lakshmi's
care. Cow 3 is Geetha's (farmer 2), with no paravet. Report 1 was already treated."""
from io import BytesIO

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.routers.health import MAX_PHOTO
from test_outbreaks import as_person


def picture(width=64, height=32, kind="JPEG", exif=None):
    out = BytesIO()
    Image.new("RGB", (width, height), (150, 90, 60)).save(out, kind, **({"exif": exif} if exif else {}))
    return out.getvalue()


JPG, PNG = picture(), picture(kind="PNG")


def put(api, report, data=JPG, kind="image/jpeg", **ai):
    return api.put(f"/sick-reports/{report}/photo", content=data, headers={"Content-Type": kind}, params=ai)


@pytest.fixture
def report(visitor):
    """A new, untreated report on cow 1, by Ramesh, who is logged in."""
    r = as_person(visitor, "farmer", 1).post("/sick-reports", json={"animal_id": 1, "symptoms": "Skin lumps"})
    assert r.status_code == 201, r.text
    assert r.json()["has_photo"] is False and r.json()["ai"] is None
    return r.json()["report_id"]


def test_GG1_add_see_replace_delete(visitor, report):
    url = f"/sick-reports/{report}/photo"
    assert visitor.get(url).status_code == 404
    for data, kind in ((JPG, "image/jpeg"), (PNG, "image/png")):
        saved = put(visitor, report, data, kind)
        assert saved.status_code == 200, saved.text
        assert saved.json()["has_photo"] is True and saved.json()["ai"] is None
        seen = visitor.get(url)
        assert seen.headers["content-type"] == "image/jpeg" and Image.open(BytesIO(seen.content)).size == (64, 32)
        assert seen.headers["cache-control"] == "no-store" and "sandbox" in seen.headers["content-security-policy"]
    listed = [r for r in visitor.get("/sick-reports").json()["reports"] if r["report_id"] == report]
    assert listed[0]["has_photo"] is True
    assert visitor.delete(url).json()["has_photo"] is False
    assert visitor.get(url).status_code == visitor.delete(url).status_code == 404
    assert any(r["report_id"] == report for r in visitor.get("/sick-reports").json()["reports"])  # the report stays


def test_GG2_ai_result_is_kept_as_a_hint(visitor, report):
    saved = put(visitor, report, ai_finding="possible_lsd", ai_confidence=0.87)
    assert saved.json()["ai"] == {"finding": "possible_lsd", "confidence": 0.87, "note": "A hint from the photo AI, not a diagnosis."}
    assert visitor.get(f"/sick-reports/{report}").json()["ai"]["finding"] == "possible_lsd"
    assert as_person(visitor, "paravet", 1).get("/sick-reports").json()["reports"][0]["ai"]["confidence"] == 0.87
    as_person(visitor, "farmer", 1)
    assert put(visitor, report).json()["ai"] is None  # a new photo without a result removes the old result
    put(visitor, report, ai_finding="looks_healthy", ai_confidence=0.6)
    visitor.delete(f"/sick-reports/{report}/photo")
    assert visitor.get(f"/sick-reports/{report}").json()["ai"] is None  # no photo, no result


@pytest.mark.parametrize("ai", [{"ai_finding": "possible_lsd"}, {"ai_confidence": 0.5}, {"ai_finding": "cancer", "ai_confidence": 0.5},
                                {"ai_finding": "unclear", "ai_confidence": 1.5}, {"ai_finding": "unclear", "ai_confidence": -0.1}])
def test_GG3_wrong_ai_results(visitor, report, ai):
    assert put(visitor, report, **ai).status_code == 422
    assert visitor.get(f"/sick-reports/{report}/photo").status_code == 404  # nothing was saved


def test_GG4_only_the_right_people_see_it(visitor, report):
    put(visitor, report)
    url = f"/sick-reports/{report}/photo"
    assert as_person(visitor, "paravet", 1).get(url).status_code == 200
    assert as_person(visitor, "farmer", 2).get(url).status_code == 404
    visitor.db.execute(text("DELETE FROM paravet_care WHERE animal_id = 1"))
    assert as_person(visitor, "paravet", 1).get(url).status_code == 404  # no longer looks after the cow
    visitor.cookies.clear()
    assert visitor.get(url).status_code == 401
    assert visitor.login_admin().status_code == 200 and visitor.get(url).status_code == 200


def test_GG5_only_the_farmer_who_wrote_the_report_can_change_it(visitor, report):
    put(visitor, report)
    url = f"/sick-reports/{report}/photo"
    assert put(as_person(visitor, "farmer", 2), report, PNG, "image/png").status_code == visitor.delete(url).status_code == 404
    assert put(as_person(visitor, "paravet", 1), report).status_code == visitor.delete(url).status_code == 403
    visitor.cookies.clear()
    assert put(visitor, report).status_code == 401
    assert visitor.login_admin().status_code == 200 and put(visitor, report).status_code == 403
    assert as_person(visitor, "farmer", 1).get(url).status_code == 200


def test_GG6_treated_reports_are_closed(visitor):
    assert put(as_person(visitor, "farmer", 1), 1).status_code == 409


def test_GG7_hidden_data_is_removed(visitor, report):
    """A phone photo can carry the farm's GPS position and the phone's name. Neither is kept, and the photo stays upright."""
    exif = Image.Exif()
    exif[0x010F], exif[0x0112] = "SecretPhone", 6  # maker, and "turn it a quarter"
    exif.get_ifd(0x8825).update({1: "N", 2: (13.0, 56.0, 7.0), 3: "E", 4: (75.0, 34.0, 1.0)})
    data = picture(64, 32, exif=exif)
    assert b"SecretPhone" in data
    put(visitor, report, data)
    kept = visitor.get(f"/sick-reports/{report}/photo").content
    assert b"SecretPhone" not in kept and not Image.open(BytesIO(kept)).getexif()
    assert Image.open(BytesIO(kept)).size == (32, 64)  # turned the right way up before the data was dropped


def test_GG8_big_photos_are_made_smaller(visitor, report):
    put(visitor, report, picture(3200, 1800))
    assert Image.open(BytesIO(visitor.get(f"/sick-reports/{report}/photo").content)).size == (1600, 900)


@pytest.mark.parametrize("data, kind", [
    (b"GIF89a" + b"x" * 100, "image/gif"),                 # not JPEG or PNG
    (b"\xff\xd8\xff" + b"not a picture" * 20, "image/jpeg"),  # starts like a JPEG, isn't one
    (JPG[:len(JPG) // 2], "image/jpeg"),                   # cut short
    (b"<svg onload=alert(1)>", "image/jpeg"),               # says JPEG, is a script
    (picture(6000, 6000, "PNG"), "image/png"),              # small file, 36 million pixels
    (b"", "image/jpeg"),
], ids=["gif", "fake-jpeg", "cut-short", "script", "36-megapixels", "empty"])
def test_GG9_wrong_files(visitor, report, data, kind):
    assert put(visitor, report, data, kind).status_code == 422
    assert visitor.get(f"/sick-reports/{report}/photo").status_code == 404


def test_GG10_size_and_rate_limits(visitor, report):
    assert put(visitor, report, b"\xff\xd8\xff" + b"x" * MAX_PHOTO).status_code == 413
    visitor.db.execute(text("DELETE FROM auth.rate_limits"))
    answers = [put(visitor, report).status_code for _ in range(21)]
    assert answers[:20] == [200] * 20 and answers[20] == 429


def test_GG11_database_keeps_the_rules(visitor, report):
    """Even without the API, a result can't exist without its photo, and only known findings fit."""
    db = visitor.db
    for change in ("ai_finding = 'possible_lsd', ai_confidence = 0.9",           # no photo
                   "photo = 'x', photo_type = NULL",                              # a photo without its type
                   "photo = 'x', photo_type = 'image/gif'",
                   "photo = 'x', photo_type = 'image/jpeg', ai_finding = 'cancer', ai_confidence = 0.9",
                   "photo = 'x', photo_type = 'image/jpeg', ai_finding = 'unclear', ai_confidence = 2"):
        db.execute(text("SAVEPOINT s"))
        with pytest.raises(IntegrityError):
            db.execute(text(f"UPDATE health_reports SET {change} WHERE report_id = :r"), {"r": report})
        db.execute(text("ROLLBACK TO SAVEPOINT s"))
