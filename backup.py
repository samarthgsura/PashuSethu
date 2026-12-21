"""Encrypted database backups.

    backup.bat                                           makes backups\\pashusetu_<date>.backup
    .venv\\Scripts\\python backup.py --check <file>        restores it into a temporary database, compares, and deletes that
    .venv\\Scripts\\python backup.py --restore <file> <db>  restores it into a NEW database called <db>

The file is locked with AES-256-GCM. The key is BACKUP_KEY in .env: without it, nobody can open the file, not even you.
"""
import base64
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from dotenv import dotenv_values
from psycopg import sql

from app.database import DEMO, OWNER_URL

HERE = Path(__file__).parent
MARK = b"PASHU1"
LINK = {"host": OWNER_URL.host, "port": OWNER_URL.port or 5432, "user": OWNER_URL.username, "password": OWNER_URL.password}
CHECKED = ("villages", "admins", "audit_log", "farmers", "paravets", "animals", "vaccines", "vaccinations", "health_reports",
           "treatments", "paravet_care", "outbreak_alerts")


def key() -> bytes:
    saved = dotenv_values(HERE / ".env").get("BACKUP_KEY")
    if not saved:
        saved = base64.urlsafe_b64encode(AESGCM.generate_key(256)).decode()
        with open(HERE / ".env", "a", encoding="utf-8") as f:
            f.write(f"\n# Opens the encrypted backups. Keep a copy somewhere safe, away from this laptop.\nBACKUP_KEY={saved}\n")
        print("Made BACKUP_KEY in .env. Copy that line to a safe place: without it, no backup can be opened.")
    return base64.urlsafe_b64decode(saved)


def tool(name: str) -> str:
    found = sorted(Path(r"C:\Program Files\PostgreSQL").glob(f"*/bin/{name}.exe"), key=lambda p: int(p.parts[-3]))
    return str(found[-1]) if found else name


def run(name: str, *args: str, data: bytes | None = None) -> bytes:
    env = {**os.environ, "PGPASSWORD": LINK["password"] or ""}
    done = subprocess.run([tool(name), "-h", LINK["host"], "-p", str(LINK["port"]), "-U", LINK["user"], *args],
                          input=data, capture_output=True, env=env)
    if done.returncode:
        sys.exit(f"[X] {name} failed: {done.stderr.decode(errors='replace')[:500]}")
    return done.stdout


def make() -> Path:
    folder = HERE / "backups"
    folder.mkdir(exist_ok=True)
    nonce = os.urandom(12)
    plain = run("pg_dump", "-Fc", "-d", OWNER_URL.database)  # stays in memory: never on the disk unlocked
    path = folder / f"{OWNER_URL.database}_{datetime.now():%Y-%m-%d_%H%M%S}.backup"
    path.write_bytes(MARK + nonce + AESGCM(key()).encrypt(nonce, plain, MARK))
    return path


def unlock(path: Path) -> bytes:
    box = path.read_bytes()
    if box[:6] != MARK:
        sys.exit("[X] This is not a PashuSetu backup.")
    try:
        return AESGCM(key()).decrypt(box[6:18], box[18:], MARK)
    except InvalidTag:
        sys.exit("[X] Wrong key, or the file was changed. Nothing was restored.")


def restore(path: Path, name: str) -> None:
    plain = unlock(path)
    with psycopg.connect(dbname="postgres", autocommit=True, **LINK) as conn:
        if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            sys.exit(f"[X] A database called {name} already exists. Choose a new name, so nothing is overwritten.")
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    run("pg_restore", "--exit-on-error", "-d", name, data=plain)


def counts(name: str) -> dict:
    with psycopg.connect(dbname=name, **LINK) as conn:
        return {t: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t))).fetchone()[0] for t in CHECKED}


def check(path: Path) -> None:
    name = f"{OWNER_URL.database}_check_{os.getpid()}"
    try:
        restore(path, name)
        found = counts(name)
    finally:
        with psycopg.connect(dbname="postgres", autocommit=True, **LINK) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
    print(f"[OK] The backup opens and restores: {sum(found.values())} rows in {len(found)} tables.")
    if found != (now := counts(OWNER_URL.database)):
        print("     Changed since this backup:", ", ".join(t for t in found if found[t] != now[t]))


def main() -> None:
    if DEMO:
        sys.exit("Backups need the database.")
    if sys.argv[1:2] == ["--check"] and len(sys.argv) == 3:
        check(Path(sys.argv[2]))
    elif sys.argv[1:2] == ["--restore"] and len(sys.argv) == 4:
        restore(Path(sys.argv[2]), sys.argv[3])
        print(f"[OK] Restored into the new database {sys.argv[3]}.")
    elif len(sys.argv) == 1:
        path = make()
        print(f"Saved {path}  ({path.stat().st_size // 1024} KB, encrypted)")
        check(path)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
