"""Database connection shared by every API route."""
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, event, make_url, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .account import app_database_url

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# No DATABASE_URL (e.g. a free host with no database) -> the APIs answer from the in-memory rows in demo.py.
DEMO = not os.environ.get("DATABASE_URL")


def fix_url(url: str) -> str:
    """Cloud hosts give postgres://... ; SQLAlchemy needs postgresql+psycopg://..."""
    for old in ("postgres://", "postgresql://"):
        if url.startswith(old):
            return "postgresql+psycopg://" + url[len(old):]
    return url



def safe_url(url: str):
    """Off this computer, the link to the database must be encrypted (TLS)."""
    link = make_url(fix_url(url))
    away = link.host not in (None, "localhost", "127.0.0.1", "::1")
    return link.update_query_dict({"sslmode": "require"}) if away and "sslmode" not in link.query else link


# DATABASE_URL is the owner: it creates tables and adds admins. The app itself uses the limited account in
# APP_DATABASE_URL (see access_schema.sql), because PostgreSQL skips Row Level Security for a superuser.
OWNER_URL = safe_url(os.environ.get("DATABASE_URL") or "postgresql://localhost:5432/pashusetu")
APP_URL = safe_url(app_database_url() or os.environ.get("DATABASE_URL") or "postgresql://localhost:5432/pashusetu")

# At most 20 connections. A request that waits 5 seconds for one is told "busy, try again" (see main.py).
engine = create_engine(APP_URL, pool_pre_ping=True, pool_size=10, max_overflow=10, pool_timeout=5)
SessionLocal = sessionmaker(bind=engine, autoflush=False)


class Base(DeclarativeBase):
    pass


def tell_database(db: Session, role: str, user_id: int) -> None:
    """Who is asking? Row Level Security uses this. It ends with the transaction, so it can't leak to the next person."""
    db.info["who"] = {"r": role, "i": str(user_id)}
    db.execute(WHO, db.info["who"])


WHO = text("SELECT set_config('app.role', :r, true), set_config('app.user_id', :i, true)")


@event.listens_for(Session, "after_begin")
def _tell_again(db: Session, transaction, connection) -> None:
    """A request may use several transactions, so each new one is told again."""
    if "who" in db.info:
        connection.execute(WHO, db.info["who"])


def get_db():
    """FastAPI dependency: one session per request, always closed."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
