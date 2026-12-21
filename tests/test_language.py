"""English or Kannada (TESTING.md, EE)."""
import html
import json
import re
from pathlib import Path

import pytest
from sqlalchemy import text

from app import reminders
from app.records import india_today
from test_outbreaks import as_person

STATIC = Path(__file__).parent.parent / "app" / "static"
KN = (STATIC / "kn.js").read_text(encoding="utf-8")
KANNADA = json.loads(KN[KN.index("{\n"):KN.rindex("}") + 1])
CODE = (STATIC / "admin.js").read_text(encoding="utf-8") + (STATIC / "scan.js").read_text(encoding="utf-8")
PAGE = (STATIC / "admin.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("role", ["farmer", "paravet"])
def test_EE1_choose_a_language(visitor, role):
    me = as_person(visitor, role, 1)
    assert me.get("/me/language").json() == {"language": None}  # never chosen
    for language in ("kn", "en", "kn"):
        assert me.put("/me/language", json={"language": language}).json() == {"language": language}
        assert me.get("/me/language").json() == {"language": language}
    table, key = ("farmers", "farmer_id") if role == "farmer" else ("paravets", "paravet_id")
    others = visitor.db.execute(text(f"SELECT count(*) FROM {table} WHERE {key} <> 1 AND language IS NOT NULL")).scalar()
    assert others == 0  # nobody else's choice changed


def test_EE2_wrong_choices(visitor):
    assert visitor.get("/me/language").status_code == 401
    me = as_person(visitor, "farmer", 1)
    for body in ({"language": "hi"}, {"language": None}, {}, {"language": "kn", "farmer_id": 2}):
        assert me.put("/me/language", json=body).status_code == 422, body


def test_EE3_admins_have_no_saved_language(api):
    assert api.get("/me/language").status_code == api.put("/me/language", json={"language": "kn"}).status_code == 403


def test_EE4_every_text_on_the_page_has_a_kannada_text():
    quoted = r'"((?:[^"\\]|\\.)*)"'
    body = re.sub(r"<script.*?</script>|<!--.*?-->", "", PAGE[PAGE.index("<body>"):], flags=re.S)
    texts = {html.unescape(x).strip() for x in re.findall(r">([^<>]+)<", body) + re.findall(r'(?:aria-label|alt)="([^"]+)"', body)}
    for pattern in (r"\bt\(", r"new Error\(", r"\b(?:button|tell|say|field|dateField)\(", r"\b(?:last|none|tip): "):
        texts |= set(re.findall(pattern + quoted, CODE))
    for choice in re.findall(r"\bt\([^()\"]*(?:\(|\")[^()]*\?[^()]*\)", CODE):  # t(a ? "One" : "Two")
        texts |= set(re.findall(r'[?:] "([A-Z][^"]+)"', choice))
    for one, many in re.findall(r'plural\([^"]*?, "([a-z ]+)"(?:, "([a-z ]+)")?', CODE):
        texts |= {f"{{n}} {one}", f"{{n}} {many or one + 's'}"}
    texts |= set(re.findall(r'"(Photo AI: [^"]+)"', CODE))  # the photo AI's results
    texts |= set(re.findall(r'\["([A-Z][a-z ]+)", \(\) =>', CODE)) | set(re.findall(r'\["[a-z]+", "([A-Z][a-z ]+)"\]', CODE))
    known = {"PashuSetu", "ಪಶುಸೇತು", "{date}", ""}
    assert len(texts) > 120
    assert sorted(x for x in texts if re.search("[A-Za-z]", x) and x not in KANNADA and x not in known) == []


def test_EE5_kannada_texts_are_whole():
    for english, kannada in KANNADA.items():
        assert re.search("[\u0c80-\u0cff]", kannada), english
        assert sorted(re.findall(r"\{\w+\}", english)) == sorted(re.findall(r"\{\w+\}", kannada)), english
        assert not re.search("[<>&]", kannada), english


def test_EE6_page_files(visitor):
    page = visitor.get("/admin")
    assert page.text.index("/kn.js") < page.text.index("/admin.js")
    answer = visitor.get("/kn.js")
    assert answer.status_code == 200 and answer.headers["content-type"] == "text/javascript; charset=utf-8"
    assert answer.content.decode("utf-8") == KN
    assert "media-src 'self' blob:" in page.headers["content-security-policy"]
    assert "google" not in (CODE + KN.split("const KANNADA")[1].replace("Google Authenticator", "") + PAGE.replace("Google Authenticator", "")).lower()


def test_EE7_reminder_sms_follow_the_choice(visitor):
    db = visitor.db
    me = as_person(visitor, "farmer", 1)
    db.execute(text("UPDATE vaccinations SET next_due = :d WHERE animal_id = 1"), {"d": india_today()})
    assert me.put("/reminders/settings", json={"sms": True}).status_code == 200
    mine = lambda: next(p["text"] for p in reminders.waiting(db) if p["role"] == "farmer" and p["user_id"] == 1)
    assert mine().startswith("PashuSetu: ")
    me.put("/me/language", json={"language": "kn"})
    assert mine().startswith("ಪಶುಸೇತು: ") and "FMD" in mine()


def test_EE8_kannada_sms_is_at_most_two_long():
    long = {"species": "buffalo", "ear_tag": "123456789012", "animal_id": 2 ** 31 - 1, "vaccine": "V" * 20,
            "next_due": india_today(), "stage": "overdue"}
    for role in ("farmer", "paravet"):
        for items in ([long], [long] * 200, [{**long, "ear_tag": None, "species": None}], [{**long, "stage": "now"}]):
            assert len(reminders.write_sms(role, items, "kn")) <= 134
        assert len(reminders.write_sms(role, [{**long, "species": "cow", "vaccine": "FMD", "stage": "now"}], "kn")) <= 70


def test_EE9_console_sms_survives_a_window_without_kannada(monkeypatch):
    """Development only: printing Kannada in an old Windows window must not stop the reminder."""
    import io
    import sys
    from app import sms
    monkeypatch.undo()
    old = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", old)
    monkeypatch.setenv("SMS_MODE", "console")
    monkeypatch.setenv("APP_ENV", "development")
    assert sms.send_sms("9876512345", "ಪಶುಸೇತು") is True
