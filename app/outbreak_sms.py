"""Outbreak SMS: tells the people inside an alert's circle, once each.

Only people who switched SMS on in the app get one. Their number was proven with an OTP when they did, and nobody
gets an SMS they never asked for. Outbreaks may use more of TextBee's daily allowance than reminders do, because they
are urgent, but some is always kept for login codes.
"""
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import sms

MOST_PER_DAY = 40      # TextBee's free plan: 50 a day, 300 a month. 10 a day stay free for OTPs.
MOST_PER_MONTH = 280
VILLAGE_LETTERS = 24   # a long village name must not push the SMS over its length

# The people inside the circle who asked for SMS: farmers who live there, and approved paravets who live there or
# look after an animal there. Nearest first, so if the allowance runs out, the closest hear first.
INSIDE = """
    WITH alert AS MATERIALIZED (SELECT o.alert_id, o.disease, o.radius_km, v.name AS village, v.location
                                FROM outbreak_alerts o JOIN villages v USING (village_id)
                                WHERE o.alert_id = :a AND o.closed_at IS NULL),
    near AS MATERIALIZED (SELECT v.village_id, ST_Distance(v.location, a.location) AS metres
                          FROM villages v, alert a WHERE ST_DWithin(v.location, a.location, a.radius_km * 1000)),
    person AS (
        SELECT 'farmer' AS role, f.farmer_id AS user_id, f.phone, f.language, n.metres
        FROM farmers f JOIN near n USING (village_id)
        UNION ALL
        SELECT 'paravet', p.paravet_id, p.phone, p.language, min(n.metres)
        FROM paravets p JOIN near n ON n.village_id = p.village_id OR EXISTS (
            SELECT 1 FROM paravet_care c JOIN farmers f USING (farmer_id) JOIN animals x USING (animal_id, farmer_id)
            WHERE c.paravet_id = p.paravet_id AND f.village_id = n.village_id AND x.status = 'active')
        WHERE p.status = 'active' GROUP BY p.paravet_id, p.phone, p.language)
    SELECT p.role, p.user_id, p.phone, p.language, a.disease, a.village, a.radius_km
    FROM person p CROSS JOIN alert a
    JOIN notify.settings s ON s.role = p.role AND s.user_id = p.user_id AND s.sms
    WHERE p.phone IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM notify.outbreak_sms o WHERE o.alert_id = :a AND o.role = p.role AND o.user_id = p.user_id)
    ORDER BY p.metres, p.role, p.user_id"""


def write_sms(role: str, disease: str, village: str, radius_km: int, language: str | None) -> str:
    """English: plain letters, at most 160, so 1 SMS. Kannada: at most 134 letters, so at most 2 SMS."""
    village = village if len(village) <= VILLAGE_LETTERS else village[:VILLAGE_LETTERS - 1] + "."
    if language == "kn":
        ask = "ಪ್ರಾಣಿಗಳನ್ನು ಬೇರೆ ಇರಿಸಿ, ಮಾರಾಟ ಬೇಡ. ಪ್ಯಾರಾವೆಟ್‌ಗೆ ಕರೆ ಮಾಡಿ." if role == "farmer" else "ನಿಮ್ಮ ಆರೈಕೆಯ ಪ್ರಾಣಿಗಳನ್ನು ಪರೀಕ್ಷಿಸಿ."
        return f"ಪಶುಸೇತು ಎಚ್ಚರಿಕೆ: {village} ಬಳಿ {disease} ರೋಗ, {radius_km} ಕಿ.ಮೀ ಒಳಗೆ. {ask}"
    ask = ("Keep your animals apart, don't buy or sell animals, call your paravet." if role == "farmer"
           else "Check the animals in your care and tell their owners.")
    return f"PashuSetu ALERT: {disease} outbreak near {village}, within {radius_km} km. {ask}"


def waiting(db: Session, alert_id: int) -> list[dict]:
    rows = db.execute(text(INSIDE), {"a": alert_id})
    return [{**r._mapping, "text": write_sms(r.role, r.disease, r.village, r.radius_km, r.language)} for r in rows]


def left_to_send(db: Session) -> int:
    day, month = db.execute(text("""
        SELECT count(*) FILTER (WHERE created_at > clock_timestamp() - interval '1 day'), count(*)
        FROM notify.messages WHERE created_at > clock_timestamp() - interval '30 days'""")).one()
    return max(0, min(MOST_PER_DAY - day, MOST_PER_MONTH - month))


def send(db: Session, alert_id: int, most: int = 10) -> dict:
    """Books up to `most` SMS first (one transaction, so a crash can't send twice), then sends them."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('pashusetu.reminders'))"))  # same lock and caps as reminders
    people = waiting(db, alert_id)
    booked = people[:min(most, left_to_send(db))]
    for p in booked:
        p["message_id"] = db.execute(text("INSERT INTO notify.messages (role, user_id, kind) VALUES (:r, :u, 'outbreak') "
                                          "RETURNING message_id"), {"r": p["role"], "u": p["user_id"]}).scalar_one()
        db.execute(text("INSERT INTO notify.outbreak_sms (alert_id, role, user_id, message_id) VALUES (:a, :r, :u, :m)"),
                   {"a": alert_id, "r": p["role"], "u": p["user_id"], "m": p["message_id"]})
    db.commit()
    sent = 0
    for p in booked:
        ok = sms.send_sms(p["phone"], p["text"])
        sent += ok
        db.execute(text("UPDATE notify.messages SET status = :s WHERE message_id = :m"),
                   {"s": "sent" if ok else "failed", "m": p["message_id"]})
        if not ok:  # forget it, so pressing Send again tries this person again
            db.execute(text("DELETE FROM notify.outbreak_sms WHERE message_id = :m"), {"m": p["message_id"]})
        db.commit()
    return {"sent": sent, "failed": len(booked) - sent, "still_waiting": len(people) - len(booked),
            "sms_left_today": left_to_send(db)}


def summary(db: Session, alert_id: int) -> dict:
    """How many got the SMS, and how many inside with SMS on are still waiting."""
    told = db.execute(text("SELECT count(*) FROM notify.outbreak_sms o JOIN notify.messages m USING (message_id) "
                           "WHERE o.alert_id = :a AND m.status = 'sent'"), {"a": alert_id}).scalar()
    return {"sent": told, "still_waiting": len(waiting(db, alert_id)), "sms_left_today": left_to_send(db)}
