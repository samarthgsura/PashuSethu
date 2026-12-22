"""Create the pashusetu database, its 13 tables, and (once) the demo rows.

Run:  python setup_db.py
Safe to run again: tables use IF NOT EXISTS and demo rows load only into an empty database.
"""
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
from dotenv import load_dotenv

from app.account import app_database_url, hosted

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")

# DATABASE_URL looks like postgresql+psycopg://user:pass@host:5432/dbname[?sslmode=require]
url = os.environ.get("DATABASE_URL")
if not url:
    print("No DATABASE_URL set: skipping database setup. The API will run in demo mode.")
    raise SystemExit(0)
for old in ("postgresql+psycopg://", "postgres://"):
    url = url.replace(old, "postgresql://", 1) if url.startswith(old) else url
parts = urlsplit(url)
db_name = parts.path.lstrip("/")

# 1. Create the database itself if it is missing (connect to the default 'postgres' db).
#    Cloud hosts usually create it for you, so a failure here is fine.
try:
    with psycopg.connect(urlunsplit(parts._replace(path="/postgres")), autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{db_name}"')
            print(f"Created database {db_name}")
        else:
            print(f"Database {db_name} already exists")
except psycopg.Error as e:
    print(f"Skipped creating the database ({e.__class__.__name__}); using {db_name} as it is")

# 2. The app's own limited account. On your laptop its password is made here and saved in .env.
app_url = app_database_url()
if hosted() and not app_url:
    raise SystemExit("AUTH_SECRET is missing or too short. Nothing was set up, because the app would run without Row Level Security.")
if not app_url and (HERE / ".env").exists():
    app_url = urlunsplit(parts._replace(scheme="postgresql+psycopg",
                                        netloc=f"pashusetu_app:{secrets.token_urlsafe(32)}@{parts.netloc.rpartition('@')[2]}"))
    with open(HERE / ".env", "a", encoding="utf-8") as f:
        f.write(f"\n# The app's own limited database account (made by setup_db.py)\nAPP_DATABASE_URL={app_url}\n")
    print("Made a limited database account for the app (APP_DATABASE_URL in .env)")


def make_app_account(conn) -> None:
    if not app_url:
        print("NOTE: no APP_DATABASE_URL, so the app uses the owner's account and Row Level Security is off")
        return
    role = conn.execute("SELECT rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole FROM pg_roles "
                        "WHERE rolname = 'pashusetu_app'").fetchone()
    # A cloud database owner is not a superuser, and may change only the password of an account that exists.
    limits = "" if role and not role[0] else "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
    conn.execute(sql.SQL("{} ROLE pashusetu_app LOGIN {} PASSWORD {}").format(
        sql.SQL("ALTER" if role else "CREATE"), sql.SQL(limits), sql.Literal(urlsplit(app_url).password)))
    conn.execute((HERE / "access_schema.sql").read_text(encoding="utf-8"))
    print("Row Level Security ready")


# 3. Create the tables, then the demo rows if the database is empty.
with psycopg.connect(url) as conn:
    conn.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
    conn.execute((HERE / "auth_schema.sql").read_text(encoding="utf-8"))
    conn.execute((HERE / "audit_schema.sql").read_text(encoding="utf-8"))
    conn.execute((HERE / "sync_schema.sql").read_text(encoding="utf-8"))
    conn.execute((HERE / "notify_schema.sql").read_text(encoding="utf-8"))
    conn.execute((HERE / "geo_schema.sql").read_text(encoding="utf-8"))
    print("Tables ready")
    make_app_account(conn)
    if conn.execute("SELECT count(*) FROM admins").fetchone()[0] == 0:
        conn.execute((HERE / "demo_data.sql").read_text(encoding="utf-8"))
        if hosted():
            # The sample people's phone numbers are made up, but could belong to a stranger. Online, nobody may get an SMS there.
            conn.execute("UPDATE admins SET phone = NULL")
            for t in ("farmers", "paravets"):
                conn.execute(f"UPDATE {t} SET phone = 'sample-{t[0]}' || {t[:-1]}_id")
        print("Demo rows loaded")
    tables = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
        "AND table_name <> 'spatial_ref_sys' ORDER BY table_name"
    ).fetchall()
    print(f"{len(tables)} tables:", ", ".join(t[0] for t in tables))
    print("Login tables ready (schema auth)")
    if len(os.environ.get("AUTH_SECRET", "")) < 32:
        print("NOTE: login is off until AUTH_SECRET is set in .env (see .env.example)")
    print("PostGIS", conn.execute("SELECT postgis_lib_version()").fetchone()[0])
