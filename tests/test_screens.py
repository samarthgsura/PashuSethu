"""The admin website. What admins click is checked by hand (TESTING.md, BB); these tests guard what the site relies on."""
import re
from pathlib import Path

from sqlalchemy import text

from app.main import app
from test_outbreaks import as_person

STATIC = Path(__file__).parent.parent / "app" / "static"


def nobody(api):
    answer = api.get("/animals", params={"without_paravet": True})
    assert answer.status_code == 200, answer.text
    return [a["animal_id"] for a in answer.json()["animals"]]


def test_animals_without_a_paravet(api):
    count = lambda: api.get("/admin/dashboard").json()["attention"]["animals_without_paravet"]
    assert nobody(api) == [3] and count() == 1
    api.db.execute(text("UPDATE paravets SET status = 'blocked' WHERE paravet_id = 1"))  # a blocked paravet looks after nobody
    assert nobody(api) == [1, 2, 3] and count() == 3
    api.db.execute(text("UPDATE animals SET status = 'sold' WHERE animal_id = 3"))
    assert nobody(api) == [1, 2] and count() == 2
    assert len(api.get("/animals").json()["animals"]) == 3  # off unless asked for


def test_only_admins_can_use_that_filter(api):
    for role in ("farmer", "paravet"):
        assert as_person(api, role, 1).get("/animals", params={"without_paravet": True}).status_code == 403


def test_every_api_the_page_calls_exists(api):
    """A renamed API must not break a screen silently."""
    known = [re.compile(re.sub(r"\{[^}]+\}", "[^/]+", path) + "$") for path in app.openapi()["paths"]]
    code = "".join((STATIC / f).read_text(encoding="utf-8") for f in ("admin.js", "scan.js"))
    calls = {re.sub(r"\$\{[^{}]*\}", "1", c).split("?")[0] for c in re.findall(r"""\b(?:api|ask)\(["`](/[^"`]*)["`]""", code)}
    assert len(calls) > 20
    assert [c for c in calls if not any(k.match(c) for k in known)] == []


def test_page_is_complete_and_safe(api):
    page = api.get("/admin").text
    assert page.index("/admin.js") < page.index("/scan.js")
    code = (STATIC / "admin.js").read_text(encoding="utf-8") + (STATIC / "scan.js").read_text(encoding="utf-8")
    ids = set(re.findall(r'\bid="([^"]+)"', page)) | {"tip"}
    assert [i for i in re.findall(r'\$\("([^"]+)"\)', code) if i not in ids] == []
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", code)  # people's text stays text
    assert not re.search(r"<script(?! src=)|\son\w+=|style=", page)


def test_the_site_is_only_for_admins():
    """No farmer or paravet screens: no phone-code login, no recording, no daily entries."""
    code = (STATIC / "admin.js").read_text(encoding="utf-8")
    for farmer_only in ("/auth/otp", "MediaRecorder", "getUserMedia", "/me/language", "/reminders/settings", "/treatments", "/vaccinations\"", "/milk\", {"):
        assert farmer_only not in code, farmer_only
    assert 'me.role !== "admin"' in code  # a farmer's login from the app is logged out here, not shown a page

