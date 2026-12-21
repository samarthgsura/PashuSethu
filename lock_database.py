"""Makes PostgreSQL on this laptop answer only this laptop, and encrypts its connections (TLS).

Right-click lock_database.bat and choose "Run as administrator". PostgreSQL restarts once (a few seconds).
Undo:  .venv\\Scripts\\python lock_database.py --undo   (also as administrator)
"""
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.database import DEMO, OWNER_URL

SERVICE = "postgresql-x64-19"
SETTINGS = {"listen_addresses": "localhost", "ssl": "on", "ssl_min_protocol_version": "TLSv1.3",
            "ssl_cert_file": "pashusetu.crt", "ssl_key_file": "pashusetu.key"}


def connect():
    return psycopg.connect(host=OWNER_URL.host, port=OWNER_URL.port or 5432, user=OWNER_URL.username,
                           password=OWNER_URL.password, dbname="postgres", autocommit=True, connect_timeout=5)


def make_certificate(folder: Path) -> None:
    if (folder / "pashusetu.key").exists():
        return
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=730))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False).sign(key, hashes.SHA256()))
    (folder / "pashusetu.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "pashusetu.key").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                            serialization.NoEncryption()))


def restart_service() -> None:
    for action in ("stop", "start"):
        subprocess.run(["net", action, SERVICE, *(["/y"] if action == "stop" else [])], capture_output=True)


def wait_until_up() -> bool:
    for _ in range(20):
        try:
            connect().close()
            return True
        except psycopg.OperationalError:
            time.sleep(1)
    return False


def apply(settings: dict, restart=restart_service) -> None:
    """Changes the settings and restarts. If PostgreSQL doesn't come back, the old settings do."""
    with connect() as conn:
        folder = Path(conn.execute("SHOW data_directory").fetchone()[0])
        saved = folder / "postgresql.auto.conf"
        before = saved.read_bytes()
        if settings.get("ssl") == "on":
            make_certificate(folder)
        for name, value in settings.items():
            conn.execute(f"ALTER SYSTEM SET {name} = '{value}'" if value else f"ALTER SYSTEM RESET {name}")
    restart()
    if not wait_until_up():
        saved.write_bytes(before)
        restart()
        sys.exit("[X] PostgreSQL did not start with the new settings. The old ones are back: "
                 + ("it is running again." if wait_until_up() else "start the service by hand."))


def main(restart=restart_service) -> None:
    if DEMO or OWNER_URL.host not in ("localhost", "127.0.0.1"):
        sys.exit("This is only for PostgreSQL on this computer.")
    undo = "--undo" in sys.argv
    try:
        apply(dict.fromkeys(SETTINGS) if undo else SETTINGS, restart)
    except PermissionError:
        sys.exit("[X] Right-click lock_database.bat and choose 'Run as administrator'. Nothing was changed.")
    with connect() as conn:
        print("Listens to:", conn.execute("SHOW listen_addresses").fetchone()[0])
        print("This connection:", conn.execute("SELECT COALESCE((SELECT version || ', ' || cipher FROM pg_stat_ssl "
                                               "WHERE pid = pg_backend_pid() AND ssl), 'not encrypted')").fetchone()[0])
    print("[OK] The old settings are back." if undo else "[OK] Only this laptop can reach the database, over TLS.")


if __name__ == "__main__":
    main()
