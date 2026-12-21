"""Demo mode: the same sample rows as demo_data.sql, kept in memory.

Used only when no DATABASE_URL is set (for example on a free host with no database),
so every API still answers for a demo. With a real database this file is not used.
"""
from datetime import date

FARMERS = {1: {"name": "Ramesh", "phone": "9876512345"},
           2: {"name": "Geetha", "phone": "9876512346"}}

ANIMALS = {1: {"farmer_id": 1, "ear_tag": "123456789012", "species": "cow", "status": "active"},
           2: {"farmer_id": 1, "ear_tag": "123456789013", "species": "cow", "status": "active"},
           3: {"farmer_id": 2, "ear_tag": "123456789020", "species": "buffalo", "status": "active"}}

# (animal_id, vaccine, given_on, next_due, paravet)
VACCINATIONS = [(1, "FMD", date(2026, 12, 1), date(2027, 6, 1), "Lakshmi"),
                (2, "FMD", date(2026, 12, 1), date(2027, 6, 1), "Lakshmi")]

# (animal_id, treated_on, medicine, symptoms, paravet)
TREATMENTS = [(1, date(2026, 12, 5), "Meloxicam", "fever, not eating", "Lakshmi")]

TABLE_COUNTS = {"villages": 2, "admins": 2, "audit_log": 2, "farmers": 2, "paravets": 1, "animals": 3,
                "vaccines": 4, "vaccinations": 2, "health_reports": 1, "daily_checkins": 0, "treatments": 1,
                "paravet_care": 2, "outbreak_alerts": 0}
