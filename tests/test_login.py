"""Login and security tests. IDs (G1, H2...) match TESTING.md. Most of them play the attacker."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from app import security, sms
from app.database import SessionLocal

RAMESH, GEETHA, LAKSHMI, NEW = "9876512345", "9876512346", "9876598765", "9123456780"


def wrong(code):
    return f"{(int(code) + 1) % 1_000_000:06d}"


# ---------- G. Login works ----------
def test_G1_farmer_logs_in_with_otp(visitor):
    assert visitor.login("+91 98765 12345").json()["name"] == "Ramesh"
    assert visitor.get("/auth/me").json() == {"role": "farmer", "id": 1, "name": "Ramesh"}


def test_G2_farmer_signup_creates_account_after_otp(visitor):
    who = {"phone": NEW, "role": "farmer", "purpose": "signup"}
    count = lambda: visitor.db.execute(text("SELECT count(*) FROM farmers WHERE phone = :p"), {"p": NEW}).scalar()
    visitor.post("/auth/otp/request", json=who)
    assert count() == 0  # nobody can reserve a number they don't own
    r = visitor.post("/auth/otp/verify", json={**who, "otp": visitor.code(), "name": "Test Farmer"})
    assert r.status_code == 200 and count() == 1 and visitor.get("/auth/me").json()["name"] == "Test Farmer"


def test_G3_new_paravet_waits_for_approval(visitor):
    who = {"phone": NEW, "role": "paravet", "purpose": "signup"}
    visitor.post("/auth/otp/request", json=who)
    r = visitor.post("/auth/otp/verify", json={**who, "otp": visitor.code(), "name": "Test Paravet"})
    assert r.status_code == 202 and r.json()["logged_in"] is False
    assert visitor.get("/auth/me").status_code == 401
    assert visitor.login(NEW, "paravet").status_code == 403


def test_G4_admin_password_login(visitor):
    assert visitor.login_admin().status_code == 200
    assert visitor.get("/tables").status_code == 200


def test_G5_logout_kills_the_session(visitor):
    visitor.login(RAMESH)
    stolen = visitor.cookies["pashusetu"]
    visitor.post("/auth/logout")
    visitor.cookies.set("pashusetu", stolen)
    assert visitor.get("/auth/me").status_code == 401


def test_G6_admin_site_opens(visitor):
    r = visitor.get("/admin")
    assert r.status_code == 200 and "default-src 'self'" in r.headers["content-security-policy"]
    assert "microphone=()" in r.headers["permissions-policy"] and "camera=(self)" in r.headers["permissions-policy"]
    assert visitor.get("/admin.js").status_code == visitor.get("/admin.css").status_code == 200
    old = visitor.get("/login", follow_redirects=False)
    assert old.status_code == 308 and old.headers["location"] == "/admin"  # old bookmarks still work
    for gone in ("/login.js", "/login.css", "/work.js", "/login.html"):  # the farmer and paravet screens are in the app now
        assert visitor.get(gone).status_code == 404, gone
    assert visitor.get("/").json()["admin"] == "/admin"


# ---------- H. Attacks on the code and the password ----------
def test_H1_three_wrong_codes_burn_the_otp(visitor):
    visitor.post("/auth/otp/request", json={"phone": RAMESH})
    code = visitor.code()
    for _ in range(3):
        assert visitor.post("/auth/otp/verify", json={"phone": RAMESH, "otp": wrong(code)}).status_code == 400
    assert visitor.post("/auth/otp/verify", json={"phone": RAMESH, "otp": code}).status_code == 400


def test_H2_many_guesses_at_once_cannot_beat_the_limit():
    """Real parallel requests on separate connections. Uses an unregistered number and cleans up after itself."""
    from fastapi.testclient import TestClient
    from app.main import app
    phone = "6000000001"
    clean = lambda db: (db.execute(text("DELETE FROM auth.otp_challenges WHERE phone = :p"), {"p": phone}),
                        db.execute(text("DELETE FROM auth.rate_limits WHERE key = 'verify:ip:testclient'")), db.commit())
    with SessionLocal() as db:
        clean(db)
        db.execute(text("INSERT INTO auth.otp_challenges VALUES (:p, 'farmer', 'login', :h, 0, now() + interval '5 min')"),
                   {"p": phone, "h": "0" * 64})
        db.commit()
        try:
            with TestClient(app) as client, ThreadPoolExecutor(10) as pool:
                guess = lambda n: client.post("/auth/otp/verify", json={"phone": phone, "otp": f"{n:06d}"}).status_code
                assert set(pool.map(guess, range(20))) == {400}
            tries = db.execute(text("SELECT attempts FROM auth.otp_challenges WHERE phone = :p"), {"p": phone}).scalar()
            assert tries == 3
        finally:
            clean(db)


def test_H3_code_works_only_once(visitor):
    visitor.login(RAMESH)
    assert visitor.post("/auth/otp/verify", json={"phone": RAMESH, "otp": visitor.code()}).status_code == 400


def test_H4_expired_code_rejected(visitor):
    visitor.post("/auth/otp/request", json={"phone": RAMESH})
    visitor.db.execute(text("UPDATE auth.otp_challenges SET expires_at = now() - interval '1 second'"))
    assert visitor.post("/auth/otp/verify", json={"phone": RAMESH, "otp": visitor.code()}).status_code == 400


def test_H5_code_for_one_purpose_or_role_fails_for_another(visitor):
    visitor.post("/auth/otp/request", json={"phone": RAMESH})
    for change in ({"role": "paravet"}, {"purpose": "signup", "name": "Someone"}):
        assert visitor.post("/auth/otp/verify", json={"phone": RAMESH, "otp": visitor.code(), **change}).status_code == 400


def test_H6_clear_message_when_there_is_no_account(visitor):
    ask = lambda phone, **more: visitor.post("/auth/otp/request", json={"phone": phone, **more})
    for role in ("farmer", "paravet"):
        r = ask(NEW, role=role)
        assert r.status_code == 404 and f"doesn't have a {role} account" in r.json()["detail"]
    r = ask(RAMESH, purpose="signup")
    assert r.status_code == 409 and "already has a farmer account" in r.json()["detail"]
    assert visitor.sent == []                                           # no SMS wasted
    assert [ask(NEW, purpose="signup").status_code for _ in range(3)] == [202] * 3  # and no tries used up


def test_H6b_checking_many_numbers_is_stopped(visitor):
    codes = [visitor.post("/auth/otp/request", json={"phone": f"90000000{n:02}"}).status_code for n in range(11)]
    assert codes == [404] * 10 + [429]


def test_H7_only_three_sms_per_number(visitor):
    codes = [visitor.post("/auth/otp/request", json={"phone": RAMESH}).status_code for _ in range(4)]
    assert codes == [202, 202, 202, 429] and len(visitor.sent) == 3


def test_H8_password_guessing_is_stopped(visitor):
    body = {"email": "priya@example.com", "password": "guess"}
    assert [visitor.post("/auth/admin/login", json=body).status_code for _ in range(11)] == [401] * 10 + [429]


def test_H9_demo_placeholder_hash_is_not_a_password(visitor):
    body = {"email": "kiran@example.com", "password": "demo-hash-not-a-real-password"}
    assert visitor.post("/auth/admin/login", json=body).status_code == 401


def test_H10_secrets_are_stored_hashed_and_not_echoed(visitor):
    visitor.login(RAMESH)
    visitor.post("/auth/otp/request", json={"phone": RAMESH})
    saved = str(visitor.db.execute(text("SELECT * FROM auth.sessions")).all()
                + visitor.db.execute(text("SELECT otp_hash FROM auth.otp_challenges")).all())
    assert visitor.cookies["pashusetu"] not in saved and visitor.code() not in saved.replace("'", " ").split()
    r = visitor.post("/auth/admin/login", json={"email": "a@b.c", "password": "my-secret" * 20})
    assert r.status_code == 422 and "my-secret" not in r.text


# ---------- I. Each person sees only what they should ----------
@pytest.mark.parametrize("path", ["/tables", "/farmers/1/animals", "/animals/1/history", "/vaccinations/due", "/auth/me"])
def test_I1_no_login_no_data(visitor, path):
    assert visitor.get(path).status_code == 401


def test_I2_farmer_cannot_read_another_farmer(visitor):
    visitor.login(GEETHA)
    assert visitor.get("/farmers/2/animals").status_code == 200
    assert visitor.get("/farmers/1/animals").status_code == 403
    assert visitor.get("/animals/1/history").status_code == visitor.get("/animals/99999/history").status_code == 404
    assert visitor.get("/vaccinations/due", params={"days": 3650}).json()["due"] == []
    assert visitor.get("/tables").status_code == 403


def test_I3_paravet_sees_only_animals_in_their_care(visitor):
    assert visitor.login(LAKSHMI, "paravet").status_code == 200
    assert {a["animal_id"] for a in visitor.get("/farmers/1/animals").json()["animals"]} == {1, 2}
    assert visitor.get("/animals/1/history").status_code == 200
    assert visitor.get("/animals/3/history").status_code == visitor.get("/farmers/2/animals").status_code == 404


def test_I4_blocked_paravet_is_out_at_once(visitor):
    visitor.login(LAKSHMI, "paravet")
    visitor.db.execute(text("UPDATE paravets SET status = 'blocked' WHERE phone = :p"), {"p": LAKSHMI})
    assert visitor.get("/auth/me").status_code == 401


# ---------- J. Browser and server safety ----------
def test_J1_request_from_another_website_is_refused(visitor):
    for origin in ("https://evil.example", "null"):
        assert visitor.post("/auth/logout", headers={"Origin": origin}).status_code == 403
    assert visitor.post("/auth/logout", headers={"Origin": "http://testserver"}).status_code == 200


def test_J2_login_replaces_a_planted_cookie(visitor):
    visitor.cookies.set("pashusetu", "planted-by-attacker")
    r = visitor.login(RAMESH)
    cookie = r.headers["set-cookie"].lower()
    assert "planted" not in cookie and "httponly" in cookie and "samesite=strict" in cookie


def test_J3_production_is_locked_down(visitor, monkeypatch):
    monkeypatch.delenv("APP_ENV")
    assert visitor.get("/admin").status_code == visitor.login_admin_over_http() == 403  # plain HTTP is refused
    assert visitor.get("/health").status_code == 200
    visitor.base_url = "https://testserver"
    monkeypatch.delenv("TEXTBEE_API_KEY", raising=False)
    assert not sms.ready()  # OTPs are never printed to the logs in production
    r = visitor.login_admin()
    assert "__Host-pashusetu=" in r.headers["set-cookie"] and "Secure" in r.headers["set-cookie"]
    assert visitor.cookies and "HttpOnly" in r.headers["set-cookie"]
    monkeypatch.setenv("AUTH_SECRET", "short")
    monkeypatch.setenv("TEXTBEE_API_KEY", "x")
    assert visitor.post("/auth/otp/request", json={"phone": RAMESH}).status_code == 503


def test_J4_huge_request_refused(visitor):
    assert visitor.post("/auth/otp/request", content=b"x" * 10_001).status_code == 413


def test_J5_fake_forwarded_ip_is_ignored(visitor):
    for n in range(10):
        visitor.post("/auth/otp/request", json={"phone": f"91234500{n:02d}"}, headers={"X-Forwarded-For": f"1.2.3.{n}"})
    r = visitor.post("/auth/otp/request", json={"phone": NEW}, headers={"X-Forwarded-For": "9.9.9.9"})
    assert r.status_code == 429


@pytest.mark.parametrize("raw", ["12345", "5876512345", "98765123456", "٩٨٧٦٥١٢٣٤٥", "9876512345; DROP TABLE farmers"])
def test_J6_bad_phone_numbers_refused(raw):
    with pytest.raises(ValueError):
        security.clean_phone(raw)


def test_J7_saving_the_sms_key_keeps_the_other_settings(tmp_path):
    from setup_sms import save_key
    env = tmp_path / ".env"
    env.write_text("DATABASE_URL=x\nAUTH_SECRET=y\nSMS_MODE=console\nTEXTBEE_API_KEY=\n", encoding="utf-8")
    save_key(env, "new-key")
    assert env.read_text(encoding="utf-8").splitlines() == ["DATABASE_URL=x", "AUTH_SECRET=y", "TEXTBEE_API_KEY=new-key"]
