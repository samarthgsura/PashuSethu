"""PashuSetu API. Start with:  uvicorn app.main:app --reload   then open http://127.0.0.1:8000/docs"""
import re
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from . import demo
from .access import allowed
from .database import DEMO, get_db
from .devices import MAX_BODY
from .models import Animal, Farmer, HealthReport, Paravet, Treatment, Vaccination, Vaccine
from .records import india_today
from .routers import admin, auth, dashboard, health as health_records, language, livestock, milk, monitor, outbreaks, reminders, sync
from .security import User, admin_only, current_user, is_https
from .sms import is_dev

app = FastAPI(title="PashuSetu API", version="0.1.0",
              description="Backend for the Livestock Health Record and Vaccination Tracker (B13)."
              + (" **Demo mode:** running without a database, showing sample data." if DEMO else ""))

TABLES = ["villages", "admins", "audit_log", "farmers", "paravets", "animals", "vaccines",
          "vaccinations", "health_reports", "daily_checkins", "treatments", "paravet_care", "outbreak_alerts"]


app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(dashboard.router)
app.include_router(livestock.router)
app.include_router(health_records.router)
app.include_router(milk.router)
app.include_router(language.router)
app.include_router(reminders.router)
app.include_router(outbreaks.router)
app.include_router(monitor.router)
app.include_router(sync.router)


# ---------- Safety rules for every request ----------
VOICE_PATH = re.compile(r"/sick-reports/[0-9]+/voice")
PHOTO_PATH = re.compile(r"/sick-reports/[0-9]+/photo")


@app.middleware("http")
async def guard(request: Request, call_next):
    # On a real server nothing is answered over plain HTTP, so cookies and passwords can't be read on the way.
    # /health stays open for the host's own checks. It returns no personal data.
    if not DEMO and not is_dev() and request.url.path != "/health" and not is_https(request):
        return JSONResponse({"detail": "Use https:// for this site."}, 403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Request came from another website."}, 403)
        # A DELETE has no body, so most apps send no length with it.
        no_body = request.method == "DELETE" and "transfer-encoding" not in request.headers
        size = request.headers.get("content-length", "0" if no_body else "")
        if not size.isdecimal():
            return JSONResponse({"detail": "Content-Length is required."}, 411)
        path = request.url.path
        most = (MAX_BODY if path == "/v1/sync/push" else health_records.MAX_VOICE if VOICE_PATH.fullmatch(path)
                else health_records.MAX_PHOTO if PHOTO_PATH.fullmatch(path) else 10_000)
        if int(size) > most:
            return JSONResponse({"detail": "Request is too large."}, 413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    if not is_dev():
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.exception_handler(PoolTimeout)
@app.exception_handler(OperationalError)
async def too_busy(request: Request, error: Exception):
    """Every database connection is in use, or the database is away. Ask the phone to wait instead of piling up."""
    return JSONResponse({"detail": "The server is busy. Please try again."}, 503, {"Retry-After": "10"})


@app.exception_handler(RequestValidationError)
async def bad_input(request: Request, error: RequestValidationError):
    """422 without repeating what was typed (it could be a password or an OTP)."""
    return JSONResponse({"detail": [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in error.errors()]}, 422)


# ---------- The admin website (fixed files, read once). Farmers and paravets use the phone app ----------
STATIC = Path(__file__).parent / "static"
PAGE = {name: (STATIC / name).read_bytes() for name in ("admin.html", "admin.css", "admin.js", "kn.js", "barcode.js", "scan.js")}
ADMIN_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",  # the camera reads ear tags; admins record nothing
}
SCRIPT = "text/javascript; charset=utf-8"


@app.get("/admin", include_in_schema=False)
def admin_site():
    return Response(PAGE["admin.html"], media_type="text/html", headers=ADMIN_HEADERS)


@app.get("/login", include_in_schema=False)
def old_login_page():
    """The old page for everyone. Admins now use /admin; farmers and paravets use the app."""
    return RedirectResponse("/admin", 308)


@app.get("/admin.css", include_in_schema=False)
def admin_css():
    return Response(PAGE["admin.css"], media_type="text/css")


@app.get("/admin.js", include_in_schema=False)
def admin_js():
    return Response(PAGE["admin.js"], media_type=SCRIPT)


@app.get("/kn.js", include_in_schema=False)
def kannada_js():
    return Response(PAGE["kn.js"], media_type=SCRIPT)


@app.get("/scan.js", include_in_schema=False)
def scan_js():
    return Response(PAGE["scan.js"], media_type=SCRIPT)


@app.get("/barcode.js", include_in_schema=False)
def barcode_js():
    return Response(PAGE["barcode.js"], media_type=SCRIPT)


# ---------- APIs ----------
@app.get("/", include_in_schema=False)
def home():
    return {"app": "PashuSetu API", "docs": "/docs", "admin": "/admin", "mode": "demo" if DEMO else "database"}


@app.get("/health", tags=["setup"])
def health(db: Session = Depends(get_db)):
    """Is the API up, and can it reach PostgreSQL and PostGIS?"""
    if DEMO:
        return {"status": "ok", "mode": "demo (no database)", "postgresql": None, "postgis": None}
    pg = db.execute(text("SHOW server_version")).scalar()
    gis = db.execute(text("SELECT postgis_lib_version()")).scalar()
    return {"status": "ok", "postgresql": pg, "postgis": gis}


@app.get("/tables", tags=["setup"])
def table_counts(db: Session = Depends(get_db), user: User = Depends(admin_only)):
    """Row count of each of the 13 tables. Admins only."""
    if DEMO:
        return demo.TABLE_COUNTS
    return {t: db.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in TABLES}


@app.get("/farmers/{farmer_id}/animals", tags=["demo"])
def farmer_animals(farmer_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Only this farmer's animals. Farmers see their own, paravets see the ones in their care, admins see all."""
    if DEMO:
        if farmer_id not in demo.FARMERS:
            raise HTTPException(404, "Farmer not found")
        return {"farmer": demo.FARMERS[farmer_id]["name"],
                "animals": [{"animal_id": i, "ear_tag": a["ear_tag"], "species": a["species"], "status": a["status"]}
                            for i, a in demo.ANIMALS.items() if a["farmer_id"] == farmer_id]}
    if user.role == "farmer" and user.id != farmer_id:
        raise HTTPException(403, "You can only see your own animals.")
    farmer = db.get(Farmer, farmer_id)
    query = allowed(select(Animal).where(Animal.farmer_id == farmer_id), Animal, user)
    animals = db.scalars(query.order_by(Animal.animal_id)).all()
    if farmer is None or (user.role == "paravet" and not animals):
        raise HTTPException(404, "Farmer not found")
    return {"farmer": farmer.name,
            "animals": [{"animal_id": a.animal_id, "ear_tag": a.ear_tag,
                         "species": a.species, "status": a.status} for a in animals]}


@app.get("/animals/{animal_id}/history", tags=["demo"])
def animal_history(animal_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """One cow's diary: every vaccination and treatment, with the paravet who did it."""
    if DEMO:
        cow = demo.ANIMALS.get(animal_id)
        if cow is None:
            raise HTTPException(404, "Animal not found")
        shots = [(d, g, n, p) for a, d, g, n, p in demo.VACCINATIONS if a == animal_id]
        meds = [(t, m, s, p) for a, t, m, s, p in demo.TREATMENTS if a == animal_id]
        farmer_id, ear_tag = cow["farmer_id"], cow["ear_tag"]
    else:
        # Someone else's animal gives the same 404 as a missing one.
        cow = db.scalar(allowed(select(Animal).where(Animal.animal_id == animal_id), Animal, user))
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


# Once a newer dose is given, or the animal is sold or dead, the old due date no longer counts.
NEWEST = text("vaccinations.vaccination_id IN (SELECT vaccination_id FROM notify.newest_dose)")


@app.get("/vaccinations/due", tags=["vaccinations"])
def due_soon(days: int = Query(30, ge=0, le=3650, description="Look this many days ahead (0 = today only)"),
             db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Doses due within the next N days, plus any already overdue, for the animals you are allowed to see."""
    today = india_today()
    until = today + timedelta(days=days)
    if DEMO:
        owner = lambda a: demo.FARMERS[demo.ANIMALS[a]["farmer_id"]]
        rows = sorted(((a, owner(a)["name"], owner(a)["phone"], d, n)
                       for a, d, g, n, p in demo.VACCINATIONS if n <= until), key=lambda r: r[4])
        later = [n for a, d, g, n, p in demo.VACCINATIONS if n > until]
        nxt = min(later) if later else None
    else:
        rows = db.execute(allowed(
            select(Vaccination.animal_id, Farmer.name, Farmer.phone, Vaccine.disease, Vaccination.next_due)
            .join(Farmer, Farmer.farmer_id == Vaccination.farmer_id)
            .join(Vaccine, Vaccine.vaccine_id == Vaccination.vaccine_id)
            .where(Vaccination.next_due <= until, NEWEST), Vaccination, user)
            .order_by(Vaccination.next_due)).all()
        nxt = None if rows else db.execute(allowed(
            select(func.min(Vaccination.next_due)).where(Vaccination.next_due > until, NEWEST), Vaccination, user)).scalar()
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
