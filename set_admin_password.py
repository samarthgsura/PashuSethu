"""Set an admin's password, add a new admin, or reset a lost authenticator app.

Double-click set_admin_password.bat, or run:  .venv\\Scripts\\python set_admin_password.py
For the online server: set_admin_password_online.bat. It asks for the External Database URL from the Render dashboard.
The password shows as stars, and only its Argon2id hash is saved. Old logins of that admin are ended.
"""
import getpass
import os
import sys

ONLINE = "--online" in sys.argv
if ONLINE:  # before app.database reads it. The link is a secret: it is not shown and not saved.
    link = getpass.getpass("Paste the External Database URL from Render (it stays hidden), then press Enter: ").strip()
    if not link.startswith(("postgres://", "postgresql://")) or ".render.com" not in link:
        raise SystemExit("[X] That is not an External Database URL. Nothing was changed.")
    os.environ["DATABASE_URL"] = link

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import audit
from app.database import OWNER_URL
from app.security import check_new_password, hash_password


def ask_password(label: str) -> str:
    """Shows a * for each key on Windows. Elsewhere nothing is shown."""
    if sys.platform != "win32" or not sys.stdin.isatty():
        return getpass.getpass(label)
    import msvcrt
    print(label, end="", flush=True)
    typed = ""
    while True:
        key = msvcrt.getwch()
        if key in "\r\n":
            print()
            return typed
        if key == "\x03":
            raise KeyboardInterrupt
        if key in "\x00\xe0":  # arrow and function keys send two codes: skip both
            msvcrt.getwch()
        elif key == "\b":
            if typed:
                typed = typed[:-1]
                print("\b \b", end="", flush=True)
        elif key.isprintable():
            typed += key
            print("*", end="", flush=True)


def choose_password(name: str, email: str) -> str:
    """Keeps asking until the password is strong and typed the same way twice."""
    print("\nUse 12 or more characters with a capital, a small letter, a number and a symbol.")
    print("Don't use your name, or words like admin, password or 123456.\n")
    while True:
        password = ask_password(f"New password for {name}: ")
        try:
            check_new_password(password, name, email)
        except ValueError as e:
            print(f"  [X] {e} Try again.\n")
            continue
        if password == ask_password("Type it again: "):
            return password
        print("  [X] The two don't match. Try again.\n")


def main() -> None:
    with Session(create_engine(OWNER_URL)) as db:  # the app's own account may not add admins
        admins = db.execute(text("SELECT admin_id, name, email FROM admins ORDER BY admin_id")).all()
        print("Whose password?\n")
        for number, a in enumerate(admins, 1):
            print(f"  {number}. {a.name}  ({a.email})")
        print(f"  {len(admins) + 1}. Add a new admin\n")
        while True:
            choice = input("Type a number and press Enter: ").strip()
            if choice in [str(n) for n in range(1, len(admins) + 2)]:
                break
            print("  [X] Type one of the numbers above.")
        admin = admins[int(choice) - 1] if int(choice) <= len(admins) else None
        if admin:
            name, email = admin.name, admin.email
        else:
            name, email = input("Full name: ").strip(), input("Email: ").strip().lower()
            if "@" not in email or not name or any(a.email.lower() == email for a in admins):
                raise SystemExit("[X] A name and an email that isn't in the list are needed. Nothing was changed.")
        db.rollback()  # hold no database locks while waiting for typing

        values = {"e": email, "n": name, "h": hash_password(choose_password(name, email))}
        if admin:
            admin_id = admin.admin_id
            has_app = db.execute(text("SELECT confirmed FROM auth.admin_mfa WHERE admin_id = :i"), {"i": admin_id}).scalar()
            reset = has_app and input("Lost the authenticator app? Type y to reset it, or just press Enter: ")
            db.execute(text("UPDATE admins SET password_hash = :h WHERE admin_id = :i"), {**values, "i": admin_id})
            db.execute(text("DELETE FROM auth.sessions WHERE role = 'admin' AND user_id = :i"), {"i": admin_id})
            if reset and reset.strip().lower() in ("y", "yes"):
                db.execute(text("DELETE FROM auth.admin_mfa WHERE admin_id = :i"), {"i": admin_id})
        else:
            admin_id = db.execute(text("INSERT INTO admins (name, email, password_hash) VALUES (:n, :e, :h) "
                                       "RETURNING admin_id"), values).scalar_one()
        audit.write(db, admin_id, "password", "admins", admin_id, "set on the server")
        db.commit()
    print(f"\n[OK] Password saved for {name}.")
    print(f"Log in at {'https://pashusetu-api.onrender.com' if ONLINE else 'http://127.0.0.1:8000'}/login  ->  Admin  ->  {email}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Nothing was changed.")
