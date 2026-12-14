"""Shared test fixtures. Every database test runs inside a transaction that is rolled back,
so the tests never change your real data."""
import os
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
DB_URL = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")


@pytest.fixture
def db():
    conn = psycopg.connect(DB_URL)
    try:
        yield conn
    finally:
        conn.rollback()  # undo anything the test did
        conn.close()


@pytest.fixture(scope="session")
def api():
    from app.main import app
    with TestClient(app) as client:
        yield client


def must_fail(conn, sql, error):
    """Run sql and assert the database rejects it with the given error class."""
    with pytest.raises(error):
        with conn.transaction():  # savepoint, so the outer test can continue
            conn.execute(sql)
