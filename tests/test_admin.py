"""Admin login, approval and audit log tests. IDs (K1, L2...) match TESTING.md."""
import time
from concurrent.futures import ThreadPoolExecutor

import jwt
import psycopg
import pytest
from sqlalchemy import text

from app import audit, security
from conftest import ADMIN_PASSWORD, DB_URL

COOKIE = "pashusetu"


def add_paravet(v, phone="9123456781", status="pending"):
    return v.db.execute(text("INSERT INTO paravets (name, phone, status) VALUES ('Test Paravet', :p, :s) "
                             "RETURNING paravet_id"), {"p": phone, "s": status}).scalar()


def decide(v, paravet_id, decision, reason=None):
    return v.post(f"/admin/paravets/{paravet_id}/decision",
                  json={"decision": decision, **({"reason": reason} if reason else {})})


def email(v):
    return v.db.execute(text("SELECT email FROM admins WHERE admin_id = 1")).scalar()


# ---------- K. Two-step login, passwords, JWT ----------
def test_K1_password_alone_does_not_log_in(visitor):
    visitor.login_admin()
    visitor.post("/auth/logout")
    r = visitor.post("/auth/admin/login", json={"email": email(visitor), "password": ADMIN_PASSWORD})
    assert r.json() == {"logged_in": False, "next": "code"}  # the secret is never shown again
    assert visitor.get("/auth/me").status_code == visitor.get("/admin/audit-log").status_code == 401


def test_K2_code_without_the_password_is_refused(visitor):
    assert visitor.post("/auth/admin/mfa", json={"code": "123456"}).status_code == 401


def test_K3_same_code_never_works_twice(visitor):
    visitor.login_admin()
    used = visitor.totp.at(int(time.time()))
    visitor.post("/auth/admin/login", json={"email": email(visitor), "password": ADMIN_PASSWORD})
    assert visitor.post("/auth/admin/mfa", json={"code": used}).status_code == 401
    assert visitor.post("/auth/admin/mfa", json={"code": visitor.totp.at(int(time.time()) + 30)}).status_code == 200


def test_K4_code_guessing_is_stopped_and_noted(visitor):
    visitor.login_admin()
    visitor.post("/auth/admin/login", json={"email": email(visitor), "password": ADMIN_PASSWORD})
    good = {visitor.totp.at(int(time.time()) + d) for d in (-30, 0, 30, 60)}
    bad = next(c for c in ("000000", "111111", "222222", "333333", "444444") if c not in good)
    assert [visitor.post("/auth/admin/mfa", json={"code": bad}).status_code for _ in range(6)] == [401] * 5 + [429]
    assert visitor.db.execute(text("SELECT count(*) FROM audit_log WHERE action = 'mfa_failed'")).scalar() >= 5


def test_K5_mfa_secret_is_encrypted(visitor):
    visitor.login_admin()
    saved = visitor.db.execute(text("SELECT secret_enc FROM auth.admin_mfa WHERE admin_id = 1")).scalar()
    assert visitor.totp.secret not in saved and len(saved) > 80


@pytest.mark.parametrize("weak", ["Short1!", "alllowercase1!", "NOLOWERCASE1!", "NoNumbersHere!", "NoSymbolsHere1",
                                  "Password1234!!", "PriyaLikesCows1!", "Aa1!Aa1!Aa1!", "A" * 130 + "a1!"])
def test_K6_weak_passwords_refused(weak):
    with pytest.raises(ValueError):
        security.check_new_password(weak, "Priya", "priya@example.com")
    security.check_new_password("Green-Hill7-Buffalo", "Priya", "priya@example.com")


def test_K7_password_change_ends_every_login(api):
    body = {"current_password": ADMIN_PASSWORD, "new_password": "Green-Hill7-Buffalo"}
    assert api.post("/auth/admin/password", json={**body, "current_password": "wrong"}).status_code == 401
    assert api.post("/auth/admin/password", json={**body, "new_password": "weak"}).status_code == 400
    stolen = api.cookies[COOKIE]
    assert api.post("/auth/admin/password", json=body).status_code == 200
    api.cookies.set(COOKIE, stolen)
    assert api.get("/auth/me").status_code == 401
    saved = api.db.execute(text("SELECT password_hash FROM admins WHERE admin_id = 1")).scalar()
    assert saved.startswith("$argon2id$") and "Buffalo" not in saved


def test_K8_forged_or_changed_jwts_are_refused(api):
    good = api.cookies[COOKIE]
    claims = jwt.decode(good, options={"verify_signature": False})
    key = security._derived_key("jwt")
    sign = lambda c, k=key, alg="HS256": jwt.encode(c, k, algorithm=alg)
    without = lambda name: {k: v for k, v in claims.items() if k != name}
    forged = {
        "no signature (alg none)": sign(claims, None, "none"),
        "another key": sign(claims, b"x" * 32),
        "another algorithm": sign(claims, key + key, "HS512"),
        "expired": sign({**claims, "exp": int(time.time()) - 1}),
        "another issuer": sign({**claims, "iss": "evil"}),
        "wrong purpose": sign({**claims, "aud": "mfa"}),
        "another person": sign({**claims, "sub": "admin:2"}),
        "unknown session": sign({**claims, "jti": "made-up"}),
        "no expiry": sign(without("exp")),
        "cut short": good[:-4],
        "not a JWT": "hello",
    }
    for why, token in forged.items():
        api.cookies.clear()
        api.cookies.set(COOKIE, token)
        assert api.get("/auth/me").status_code == 401, why
    api.cookies.clear()
    api.cookies.set(COOKIE, good)
    assert api.get("/auth/me").status_code == 200


def test_K9_half_logged_in_cookie_is_not_a_session(visitor):
    visitor.login_admin()
    visitor.post("/auth/logout")
    visitor.post("/auth/admin/login", json={"email": email(visitor), "password": ADMIN_PASSWORD})
    half = visitor.cookies[COOKIE + "_mfa"]
    visitor.cookies.set(COOKIE, half)
    assert visitor.get("/admin/paravets").status_code == 401


# ---------- L. Approval ----------
def test_L1_approved_paravet_can_log_in(api):
    pid = add_paravet(api)
    assert pid in [p["paravet_id"] for p in api.get("/admin/paravets").json()["paravets"]]
    assert decide(api, pid, "approve").json() == {"paravet_id": pid, "from": "pending", "status": "active"}
    assert api.db.execute(text("SELECT approved_by FROM paravets WHERE paravet_id = :i"), {"i": pid}).scalar() == 1
    assert api.login("9123456781", "paravet").status_code == 200


def test_L2_reject_and_block_need_a_reason(api):
    pid = add_paravet(api)
    assert decide(api, pid, "reject").status_code == 422
    assert decide(api, pid, "reject", "ID proof is not clear").json()["status"] == "blocked"
    top = api.get("/admin/audit-log", params={"limit": 1}).json()["entries"][0]
    assert (top["action"], top["record_id"], top["details"]) == ("reject", str(pid), "ID proof is not clear")


def test_L3_impossible_decisions_refused(api):
    pid = add_paravet(api)
    assert decide(api, pid, "block", "not active yet").status_code == 409
    decide(api, pid, "approve")
    assert decide(api, pid, "approve").status_code == 409
    assert decide(api, 999_999, "approve").status_code == 404


def test_L4_approval_and_audit_are_saved_together_or_not_at_all(api, monkeypatch):
    pid = add_paravet(api)
    api.db.commit()
    before = api.db.execute(text("SELECT count(*) FROM audit_log")).scalar()

    def broken(*args, **kwargs):
        raise RuntimeError("the audit log is down")
    monkeypatch.setattr(audit, "write", broken)
    with pytest.raises(RuntimeError):
        decide(api, pid, "approve")
    api.db.rollback()  # what get_db() does when a request fails
    assert api.db.execute(text("SELECT status FROM paravets WHERE paravet_id = :i"), {"i": pid}).scalar() == "pending"
    assert api.db.execute(text("SELECT count(*) FROM audit_log")).scalar() == before


@pytest.mark.parametrize("who", [None, ("9876512345", "farmer"), ("9876598765", "paravet")])
def test_L5_only_admins_get_in(visitor, who):
    if who:
        assert visitor.login(*who).status_code == 200
    want = 403 if who else 401
    assert decide(visitor, 1, "approve").status_code == want
    for path in ("/admin/paravets", "/admin/audit-log", "/admin/audit-log/verify"):
        assert visitor.get(path).status_code == want


def test_L6_sql_in_the_input_is_only_text(api):
    pid = add_paravet(api)
    nasty = "x'); DROP TABLE audit_log; --"
    assert decide(api, pid, "reject", nasty).status_code == 200
    assert api.get("/admin/audit-log", params={"limit": 1}).json()["entries"][0]["details"] == nasty
    assert api.get("/admin/paravets", params={"status": "active' OR '1'='1"}).status_code == 422
    assert api.post("/auth/admin/login", json={"email": "' OR 1=1 --", "password": "x"}).status_code == 401


def test_L7_unexpected_input_refused(api):
    pid = add_paravet(api)
    url = f"/admin/paravets/{pid}/decision"
    for body in ({"decision": "promote"}, {"decision": "approve", "approved_by": 2}, {"decision": "reject", "reason": "  "},
                 {"decision": "reject", "reason": "x" * 201}, {"decision": "reject", "reason": "line\nbreak"}):
        assert api.post(url, json=body).status_code == 422, body


# ---------- M. The audit log can't be changed ----------
@pytest.mark.parametrize("sql", ["UPDATE audit_log SET action = 'edit'", "DELETE FROM audit_log", "TRUNCATE audit_log"])
def test_M1_update_delete_truncate_refused(db, sql):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction():
            db.execute(sql)


def test_M2_tampering_is_detected(api):
    """Even someone who switches the lock off leaves a mark."""
    assert api.get("/admin/audit-log/verify").json()["ok"] is True
    api.db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"))
    first = api.db.execute(text("SELECT min(log_id) FROM audit_log")).scalar()
    api.db.execute(text("UPDATE audit_log SET admin_id = 2 WHERE log_id = :i"), {"i": first})
    assert api.get("/admin/audit-log/verify").json() | {"rows_checked": 0} == {"ok": False, "rows_checked": 0, "first_bad_row": first}


def test_M3_missing_row_is_detected(api):
    api.db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"))
    api.db.execute(text("DELETE FROM audit_log WHERE log_id = (SELECT min(log_id) FROM audit_log)"))
    assert api.get("/admin/audit-log/verify").json()["ok"] is False


def test_M4_caller_cannot_fake_the_time_or_the_seal(api):
    api.db.execute(text("INSERT INTO audit_log (log_id, admin_id, action, created_at, entry_hash) "
                        "VALUES (1, 1, 'edit', '2020-01-01', repeat('f', 64))"))
    row = api.db.execute(text("SELECT log_id, created_at, entry_hash FROM audit_log ORDER BY log_id DESC LIMIT 1")).one()
    assert row.log_id > 1 and row.created_at.year > 2020 and row.entry_hash != "f" * 64
    assert api.get("/admin/audit-log/verify").json()["ok"] is True


def test_M5_admin_login_is_recorded(api):
    actions = [e["action"] for e in api.get("/admin/audit-log").json()["entries"]]
    assert actions[:2] == ["login", "mfa_setup"]


def test_M6_parallel_writes_keep_one_unbroken_chain():
    """Real separate connections, so these rows stay until the test database is deleted."""
    def add(n):
        with psycopg.connect(DB_URL) as conn:
            conn.execute("INSERT INTO audit_log (admin_id, action, details) VALUES (1, 'edit', %s)", (f"parallel {n}",))
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(add, range(24)))
    from app.database import SessionLocal
    with SessionLocal() as session:
        assert audit.verify(session)["ok"] is True
