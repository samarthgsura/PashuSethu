"""Opens psql on our database, using the login in .env so nobody has to type or show the password."""
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

from dotenv import dotenv_values

HERE = Path(__file__).parent
url = urlsplit(dotenv_values(HERE / ".env")["DATABASE_URL"])
found = sorted(Path(r"C:\Program Files\PostgreSQL").glob("*/bin/psql.exe"))
if not found:
    sys.exit("psql was not found. Is PostgreSQL installed?")
env = {**os.environ, "PGPASSWORD": unquote(url.password or ""), "PGCLIENTENCODING": "UTF8",
       "PSQLRC": str(HERE / "open_database.sql")}
sys.exit(subprocess.run([str(found[-1]), "-h", url.hostname, "-p", str(url.port or 5432),
                         "-U", url.username, "-d", url.path.lstrip("/")], env=env).returncode)
