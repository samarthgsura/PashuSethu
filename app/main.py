"""PashuSetu API. Start with:  uvicorn app.main:app --reload   then open http://127.0.0.1:8000/docs"""
import os
from datetime import date, timedelta

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from . import demo
from .database import get_db
from .models import Animal, Farmer, HealthReport, Paravet, Treatment, Vaccination, Vaccine

# No DATABASE_URL (e.g. a free host with no database) -> answer from the in-memory demo rows.
DEMO = not os.environ.get("DATABASE_URL")

app = FastAPI(title="PashuSetu API", version="0.1.0",
              description="Backend for the Livestock Health Record and Vaccination Tracker (B13)."
              + (" **Demo mode:** running without a database, showing sample data." if DEMO else ""))

TABLES = ["villages", "admins", "audit_log", "farmers", "paravets", "animals", "vaccines",
          "vaccinations", "health_reports", "treatments", "paravet_care", "outbreak_alerts"]


@app.get("/", include_in_schema=False)
def home():
    return {"app": "PashuSetu API", "docs": "/docs", "mode": "demo" if DEMO else "database"}


@app.get("/health", tags=["setup"])
def health(db: Session = Depends(get_db)):
    """Is the API up, and can it reach PostgreSQL and PostGIS?"""
    if DEMO:
        return {"status": "ok", "mode": "demo (no database)", "postgresql": None, "postgis": None}
    pg = db.execute(text("SHOW server_version")).scalar()
    gis = db.execute(text("SELECT postgis_lib_version()")).scalar()
    return {"status": "ok", "postgresql": pg, "postgis": gis}


@app.get("/tables", tags=["setup"])
def table_counts(db: Session = Depends(get_db)):
    """Row count of each of the 12 tables."""
    if DEMO:
        return demo.TABLE_COUNTS
    return {t: db.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in TABLES}


@app.get("/farmers/{farmer_id}/animals", tags=["demo"])
def farmer_animals(farmer_id: int, db: Session = Depends(get_db)):
    """Only this farmer's animals, found through animals.farmer_id."""
    if DEMO:
        if farmer_id not in demo.FARMERS:
            raise HTTPException(404, "Farmer not found")
        return {"farmer": demo.FARMERS[farmer_id]["name"],
                "animals": [{"animal_id": i, "ear_tag": a["ear_tag"], "species": a["species"], "status": a["status"]}
                            for i, a in demo.ANIMALS.items() if a["farmer_id"] == farmer_id]}
    farmer = db.get(Farmer, farmer_id)
    if farmer is None:
        raise HTTPException(404, "Farmer not found")
    animals = db.scalars(select(Animal).where(Animal.farmer_id == farmer_id)).all()
    return {"farmer": farmer.name,
            "animals": [{"animal_id": a.animal_id, "ear_tag": a.ear_tag,
                         "species": a.species, "status": a.status} for a in animals]}


@app.get("/animals/{animal_id}/history", tags=["demo"])
def animal_history(animal_id: int, db: Session = Depends(get_db)):
    """One cow's diary: every vaccination and treatment, with the paravet who did it."""
    if DEMO:
        cow = demo.ANIMALS.get(animal_id)
        if cow is None:
            raise HTTPException(404, "Animal not found")
        shots = [(d, g, n, p) for a, d, g, n, p in demo.VACCINATIONS if a == animal_id]
        meds = [(t, m, s, p) for a, t, m, s, p in demo.TREATMENTS if a == animal_id]
        farmer_id, ear_tag = cow["farmer_id"], cow["ear_tag"]
    else:
        cow = db.get(Animal, animal_id)
        if cow is None:
            raise HTTPException(404, "Animal not found")
        shots = db.execute(
            select(Vaccine.disease, Vaccination.given_on, Vaccination.next_due, Paravet.name)
            .join(Vaccine, Vaccine.vaccine_id == Vaccination.vaccine_id)
            .join(Paravet, Paravet.paravet_id == Vaccination.paravet_id)
            .where(Vaccination.animal_id == animal_id, Vaccination.farmer_id == cow.farmer_id)
            .order_by(Vaccination.given_on)).all()
        meds = db.execute(
            select(Treatment.treated_on, Treatment.medicine, HealthReport.symptoms, Paravet.name)
            .join(Paravet, Paravet.paravet_id == Treatment.paravet_id)
            .outerjoin(HealthReport, HealthReport.report_id == Treatment.report_id)
            .where(Treatment.animal_id == animal_id, Treatment.farmer_id == cow.farmer_id)
            .order_by(Treatment.treated_on)).all()
        farmer_id, ear_tag = cow.farmer_id, cow.ear_tag
    return {
        "animal_id": animal_id, "farmer_id": farmer_id, "ear_tag": ear_tag,
        "vaccinations": [{"vaccine": d, "given_on": g, "next_due": n, "paravet": p} for d, g, n, p in shots],
        "treatments": [{"treated_on": t, "medicine": m, "for": s, "paravet": p} for t, m, s, p in meds],
    }


@app.get("/vaccinations/due", tags=["demo"])
def due_soon(days: int = Query(30, ge=0, le=3650, description="Look this many days ahead (0 = today only)"),
             db: Session = Depends(get_db)):
    """Doses due within the next N days, plus any already overdue: the list the SMS reminders will use."""
    today = date.today()
    until = today + timedelta(days=days)
    if DEMO:
        owner = lambda a: demo.FARMERS[demo.ANIMALS[a]["farmer_id"]]
        rows = sorted(((a, owner(a)["name"], owner(a)["phone"], d, n)
                       for a, d, g, n, p in demo.VACCINATIONS if n <= until), key=lambda r: r[4])
        later = [n for a, d, g, n, p in demo.VACCINATIONS if n > until]
        nxt = min(later) if later else None
    else:
        rows = db.execute(
            select(Vaccination.animal_id, Farmer.name, Farmer.phone, Vaccine.disease, Vaccination.next_due)
            .join(Farmer, Farmer.farmer_id == Vaccination.farmer_id)
            .join(Vaccine, Vaccine.vaccine_id == Vaccination.vaccine_id)
            .where(Vaccination.next_due <= until)
            .order_by(Vaccination.next_due)).all()
        nxt = None if rows else db.execute(
            select(func.min(Vaccination.next_due)).where(Vaccination.next_due > until)).scalar()
    due = [{"animal_id": a, "farmer": n, "phone": ph, "vaccine": d, "next_due": nd,
            "days_left": (nd - today).days, "overdue": nd < today}
           for a, n, ph, d, nd in rows]
    if due:
        message = f"{len(due)} dose(s) due by {until.isoformat()}"
    else:
        message = (f"Nothing due by {until.isoformat()}. "
                   + (f"Next dose is due on {nxt.isoformat()} ({(nxt - today).days} days from today)."
                      if nxt else "No upcoming doses recorded."))
    return {"today": today, "checking_until": until, "count": len(due), "message": message, "due": due}
