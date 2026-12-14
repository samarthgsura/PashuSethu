"""Create the pashusetu database, its 12 tables, and (once) the demo rows.

Run:  python setup_db.py
Safe to run again: tables use IF NOT EXISTS and demo rows load only into an empty database.
"""
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from dotenv import load_dotenv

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

# 2. Create the tables, then the demo rows if the database is empty.
with psycopg.connect(url) as conn:
    conn.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
    print("Tables ready")
    if conn.execute("SELECT count(*) FROM admins").fetchone()[0] == 0:
        conn.execute((HERE / "demo_data.sql").read_text(encoding="utf-8"))
        print("Demo rows loaded")
    tables = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
        "AND table_name <> 'spatial_ref_sys' ORDER BY table_name"
    ).fetchall()
    print(f"{len(tables)} tables:", ", ".join(t[0] for t in tables))
    print("PostGIS", conn.execute("SELECT postgis_lib_version()").fetchone()[0])
