"""Vaccine reminders: who needs one, what it says, and sending each one only once.

Each dose gives at most 3 reminders: soon (7 to 2 days before), now (the day before or the day itself), overdue.
"""
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from . import sms
from .records import india_today

DAYS_AHEAD = 7
MOST_PER_DAY = 30      # TextBee's free plan allows 50 a day and 300 a month. The rest is kept for OTPs.
MOST_PER_MONTH = 200

STAGE = "CASE WHEN d.next_due < :today THEN 'overdue' WHEN d.next_due <= :today + 1 THEN 'now' ELSE 'soon' END"
MINE = """((:role = 'farmer' AND d.farmer_id = :user_id) OR (:role = 'paravet' AND EXISTS (
    SELECT 1 FROM paravet_care c WHERE c.animal_id = d.animal_id AND c.farmer_id = d.farmer_id AND c.paravet_id = :user_id)))"""


def due_for(db: Session, role: str, user_id: int) -> list[dict]:
    """Everything due in the next 7 days or overdue, for the person's own animals or the ones in their care."""
    today = india_today()
    rows = db.execute(text(f"""
        SELECT d.vaccination_id, d.animal_id, d.species, d.ear_tag, d.disease AS vaccine, d.next_due, {STAGE} AS stage
        FROM notify.newest_dose d WHERE d.next_due <= :today + {DAYS_AHEAD} AND {MINE}
        ORDER BY d.next_due, d.animal_id, d.disease"""), {"today": today, "role": role, "user_id": user_id})
    return [{**r._mapping, "days_left": (r.next_due - today).days} for r in rows]


def waiting(db: Session) -> list[dict]:
    """One entry per person who wants SMS and has something new to hear about. Most urgent first."""
    mine = MINE.replace(":role", "s.role").replace(":user_id", "s.user_id")
    rows = db.execute(text(f"""
        SELECT s.role, s.user_id, COALESCE(f.name, p.name) AS name, COALESCE(f.phone, p.phone) AS phone,
               COALESCE(f.language, p.language) AS language,
               d.vaccination_id, d.animal_id, d.species, d.ear_tag, d.disease AS vaccine, d.next_due, {STAGE} AS stage
        FROM notify.settings s
        LEFT JOIN farmers  f ON s.role = 'farmer'  AND f.farmer_id  = s.user_id
        LEFT JOIN paravets p ON s.role = 'paravet' AND p.paravet_id = s.user_id AND p.status = 'active'
        JOIN notify.newest_dose d ON d.next_due <= :today + {DAYS_AHEAD} AND {mine}
        WHERE s.sms AND COALESCE(f.phone, p.phone) IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM notify.items i WHERE i.role = s.role AND i.user_id = s.user_id
                          AND i.vaccination_id = d.vaccination_id AND i.stage = {STAGE})
        ORDER BY d.next_due, d.animal_id, d.disease"""), {"today": india_today()})
    people: dict = {}
    for r in rows:
        person = people.setdefault((r.role, r.user_id), {"role": r.role, "user_id": r.user_id, "name": r.name,
                                                         "phone": r.phone, "language": r.language, "items": []})
        person["items"].append(dict(r._mapping))
    for person in people.values():
        person["text"] = write_sms(person["role"], person["items"], person["language"])
    return list(people.values())


KANNADA_ANIMALS = {"cow": "ಹಸು", "buffalo": "ಎಮ್ಮೆ", "goat": "ಮೇಕೆ", "sheep": "ಕುರಿ"}


def write_kannada_sms(role: str, items: list[dict]) -> str:
    """Kannada letters fit only 70 to one SMS, so this says less: what, which animal, which day. At most 2 SMS long."""
    first, late = items[0], sum(i["stage"] == "overdue" for i in items)
    animal = KANNADA_ANIMALS.get(first["species"], "ಪ್ರಾಣಿ") + " " + (f"(ಟ್ಯಾಗ್ ..{first['ear_tag'][-4:]})" if first["ear_tag"] else str(first["animal_id"]))
    ask = "ಪ್ಯಾರಾವೆಟ್ ಸಂಪರ್ಕಿಸಿ." if role == "farmer" else "ಭೇಟಿಯನ್ನು ಯೋಜಿಸಿ."
    dose = f"{animal}, {first['vaccine']} ಲಸಿಕೆ, {first['next_due']:%d/%m}"
    if len(items) == 1:
        return f"ಪಶುಸೇತು: {dose}{' (ಅವಧಿ ಮೀರಿದೆ)' if late else ''}. {ask}"
    return f"ಪಶುಸೇತು: {len(items)} ಲಸಿಕೆ ಬಾಕಿ{f' ({late} ಅವಧಿ ಮೀರಿದೆ)' if late else ''}. ಮೊದಲು: {dose}. {ask}"


def write_sms(role: str, items: list[dict], language: str | None = None) -> str:
    """Plain English letters and under 160 characters, so it always counts as one SMS."""
    if language == "kn":
        return write_kannada_sms(role, items)

    def animal(i):
        return f"{i['species'] or 'animal'} " + (f"(tag ..{i['ear_tag'][-4:]})" if i["ear_tag"] else f"no. {i['animal_id']}")

    def day(d: date):
        return f"{d.day} {d:%b}"
    ask = "Please contact your paravet." if role == "farmer" else "Please plan a visit."
    if len(items) == 1:
        i = items[0]
        return f"PashuSetu: {i['vaccine']} vaccine for {animal(i)} {'was' if i['stage'] == 'overdue' else 'is'} due on {day(i['next_due'])}. {ask}"
    first, animals = items[0], len({i["animal_id"] for i in items})
    late = sum(i["stage"] == "overdue" for i in items)
    return (f"PashuSetu: {len(items)} vaccines due for {animals} animal{'s' if animals > 1 else ''}"
            f"{f' ({late} overdue)' if late else ''}. First: {first['vaccine']}, {animal(first)}, {day(first['next_due'])}. {ask}")


def left_to_send(db: Session) -> int:
    """How many reminder SMS the daily and monthly caps still allow. Failed ones count too, so errors can't loop."""
    day, month = db.execute(text("""
        SELECT count(*) FILTER (WHERE created_at > clock_timestamp() - interval '1 day'), count(*)
        FROM notify.messages WHERE created_at > clock_timestamp() - interval '30 days'""")).one()
    return max(0, min(MOST_PER_DAY - day, MOST_PER_MONTH - month))


def send(db: Session, most: int = 10) -> dict:
    """Books the reminders first (one transaction), then sends them."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('pashusetu.reminders'))"))  # two people can't both book them
    people = waiting(db)
    booked = people[:min(most, left_to_send(db))]
    for person in booked:
        person["message_id"] = db.execute(text("INSERT INTO notify.messages (role, user_id) VALUES (:r, :u) RETURNING message_id"),
                                          {"r": person["role"], "u": person["user_id"]}).scalar_one()
        db.execute(text("INSERT INTO notify.items (role, user_id, vaccination_id, stage, message_id) VALUES (:r, :u, :v, :s, :m)"),
                   [{"r": person["role"], "u": person["user_id"], "v": i["vaccination_id"], "s": i["stage"],
                     "m": person["message_id"]} for i in person["items"]])
    db.commit()
    sent = 0
    for person in booked:
        ok = sms.send_sms(person["phone"], person["text"])
        sent += ok
        db.execute(text("UPDATE notify.messages SET status = :s WHERE message_id = :m"),
                   {"s": "sent" if ok else "failed", "m": person["message_id"]})
        if not ok:  # forget it, so the next run tries again
            db.execute(text("DELETE FROM notify.items WHERE message_id = :m"), {"m": person["message_id"]})
        db.commit()
    return {"sent": sent, "failed": len(booked) - sent, "still_waiting": len(people) - len(booked),
            "sms_left_today": left_to_send(db)}
