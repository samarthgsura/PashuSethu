"""Shared test fixtures. The tests build their own database ("<name>_test") with the demo rows and delete it at the
end, so they never touch your real data. Each test also undoes its own changes."""
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import psycopg.sql
import pyotp
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
if not os.environ.get("APP_DATABASE_URL"):
    pytest.exit("Run setup_db.py first. It makes the app's own database account.", 1)
REAL = urlsplit(os.environ["DATABASE_URL"])
TEST_DB = REAL.path.lstrip("/") + "_test"


def drop_test_database():
    url = urlunsplit(REAL._replace(scheme="postgresql", path="/postgres"))
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(psycopg.sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(psycopg.sql.Identifier(TEST_DB)))


def pytest_sessionfinish():
    drop_test_database()


os.environ["DATABASE_URL"] = urlunsplit(REAL._replace(path=f"/{TEST_DB}"))
os.environ["APP_DATABASE_URL"] = urlunsplit(urlsplit(os.environ["APP_DATABASE_URL"])._replace(path=f"/{TEST_DB}"))
drop_test_database()
subprocess.run([sys.executable, str(ROOT / "setup_db.py")], check=True, capture_output=True)
os.environ.update(APP_ENV="development", SMS_MODE="console", AUTH_SECRET="test-secret-" * 4)

from app import sms  # noqa: E402  (the settings above must come first)
from app.database import OWNER_URL, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import outbreaks  # noqa: E402
from app.security import hash_password  # noqa: E402

ADMIN_PASSWORD = "Only-Used-1n-Tests"
ADMIN_HASH = hash_password(ADMIN_PASSWORD)
DB_URL = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
owner = create_engine(OWNER_URL)


@event.listens_for(Session, "after_begin")
def _keep_app_account(db, transaction, connection):
    if db.info.get("as_app"):
        connection.execute(text("SET LOCAL ROLE pashusetu_app"))


@pytest.fixture
def db():
    conn = psycopg.connect(DB_URL)
    try:
        yield conn
    finally:
        conn.rollback()  # undo anything the test did
        conn.close()


class Visitor(TestClient):
    """A browser visiting the API. Everything it does is rolled back after the test."""
    sent: list  # SMS messages that would have gone out: (phone, text)

    def code(self) -> str:
        return re.search(r"[0-9]{6}", self.sent[-1][1]).group()

    def login(self, phone, role="farmer"):
        assert self.post("/auth/otp/request", json={"phone": phone, "role": role}).status_code == 202
        return self.post("/auth/otp/verify", json={"phone": phone, "role": role, "otp": self.code()})

    def login_admin_over_http(self):
        return self.post("/auth/admin/login", json={"email": "a@b.c", "password": "x"}).status_code

    def login_admin(self):
        self.db.execute(text("UPDATE admins SET password_hash = :h WHERE admin_id = 1"), {"h": ADMIN_HASH})
        email = self.db.execute(text("SELECT email FROM admins WHERE admin_id = 1")).scalar()
        self.db.execute(text("DELETE FROM auth.admin_mfa WHERE admin_id = 1"))
        step1 = self.post("/auth/admin/login", json={"email": email, "password": ADMIN_PASSWORD})
        assert step1.status_code == 200, step1.text
        self.totp = pyotp.TOTP(step1.json()["secret"])
        return self.post("/auth/admin/mfa", json={"code": self.totp.now()})


@pytest.fixture
def visitor(monkeypatch):
    """Nobody is logged in yet. The test itself works as the owner, but every request runs as the app's limited account."""
    sent = []
    monkeypatch.setattr(sms, "send_sms", lambda phone, message: sent.append((phone, message)) or True)
    outbreaks._first_page.clear()
    with owner.connect() as conn:
        outer = conn.begin()
        session = Session(bind=conn, join_transaction_mode="create_savepoint")
        session.execute(text("DELETE FROM auth.rate_limits"))  # undone by the rollback below

        def as_the_app():
            session.info.pop("who", None)
            session.info["as_app"] = True
            session.execute(text("SELECT set_config('app.role', '', true), set_config('app.user_id', '', true)"))
            session.execute(text("SET LOCAL ROLE pashusetu_app"))
            try:
                yield session
            finally:
                session.info["as_app"] = False
                session.execute(text("RESET ROLE"))

        app.dependency_overrides[get_db] = as_the_app
        try:
            with Visitor(app) as client:
                client.sent, client.db = sent, session
                yield client
        finally:
            app.dependency_overrides.clear()
            session.close()
            outer.rollback()


@pytest.fixture
def api(visitor):
    """Logged in as an admin."""
    assert visitor.login_admin().status_code == 200
    return visitor


def must_fail(conn, sql, error):
    """Run sql and assert the database rejects it with the given error class."""
    with pytest.raises(error):
        with conn.transaction():  # savepoint, so the outer test can continue
            conn.execute(sql)
