"""Vaccine reminders, for running once a day (for example at 9 in the morning).

    .venv\\Scripts\\python send_reminders.py          shows who would get an SMS. Sends nothing.
    .venv\\Scripts\\python send_reminders.py --send   sends them. Safe to run twice: nobody gets the same one twice.
"""
import sys

from app import reminders, sms
from app.database import DEMO, SessionLocal, tell_database


def main() -> None:
    sys.stdout.reconfigure(errors="backslashreplace")  # some Windows consoles can't print Kannada
    if DEMO:
        sys.exit("Reminders need the database.")
    with SessionLocal() as db:
        tell_database(db, "admin", 0)  # reminders need to see every animal
        people = reminders.waiting(db)
        for p in people:
            print(f"{p['name']} ({p['role']}, ..{p['phone'][-4:]}): {p['text']}")
        print(f"{len(people)} waiting. {reminders.left_to_send(db)} reminder SMS left for today.")
        if "--send" not in sys.argv:
            print("Nothing was sent. Add --send to send them.")
        elif not sms.ready():
            sys.exit("SMS is not set up. Run setup_sms.bat first.")
        else:
            print(reminders.send(db, most=reminders.MOST_PER_DAY))


if __name__ == "__main__":
    main()
