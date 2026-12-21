"""Sick report and treatment APIs, for when the app is online. Offline sync saves through the same rules."""
from io import BytesIO
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from PIL import Image, ImageOps
from sqlalchemy import case, select, text
from sqlalchemy.orm import Session

from .. import security as sec
from ..access import allowed
from ..database import get_db
from ..models import Animal, Farmer, HealthReport, Paravet, Treatment
from ..records import Refused, ReportIn, TreatmentIn, add_report, add_treatment
from .livestock import AfterId, Limit, PathId, farmer_only, paravet_only, save, undo

router = APIRouter(dependencies=[Depends(sec.needs_database)])
AnimalFilter = Annotated[int, Query(ge=1, le=2_147_483_647)]
TREATED = select(Treatment.treatment_id).where(Treatment.report_id == HealthReport.report_id).exists()


# ---------- Sick reports ----------
def report_rows(user: sec.User):
    return allowed(select(HealthReport, Animal, Farmer, TREATED.label("treated"))
                   .join(Animal, Animal.animal_id == HealthReport.animal_id)
                   .join(Farmer, Farmer.farmer_id == HealthReport.farmer_id), HealthReport, user)


def show_report(row) -> dict:
    r, cow, farmer, treated = row
    return {"report_id": r.report_id, "animal_id": r.animal_id, "species": cow.species, "ear_tag": cow.ear_tag,
            "owner": farmer.name, "owner_phone": farmer.phone, "symptoms": r.symptoms, "urgency": r.urgency,
            "reported_at": r.created_at, "has_voice": r.voice_type is not None, "has_photo": r.photo_type is not None,
            "ai": ai_result(r.ai_finding, r.ai_confidence), "status": "treated" if treated else "open"}


@router.post("/sick-reports", status_code=201, tags=["sick reports"])
def report_sick_animal(body: ReportIn, db: Session = Depends(get_db), user: sec.User = Depends(farmer_only)):
    """A farmer reports their own sick animal. Its paravets see it at once."""
    def work():
        _, new_id = add_report(db, user, body)
        same = db.execute(text("SELECT 1 FROM health_reports h WHERE animal_id = :a AND lower(symptoms) = lower(:s) AND report_id <> :n "
                               "AND NOT EXISTS (SELECT 1 FROM treatments t WHERE t.report_id = h.report_id)"),
                          {"a": body.animal_id, "s": body.symptoms, "n": new_id}).first()
        if same:
            raise Refused("already_recorded", "You already reported this. The paravet can see it.")
        return new_id
    new_id = save(db, user, work)
    return show_report(db.execute(report_rows(user).where(HealthReport.report_id == new_id)).one())


@router.get("/sick-reports", tags=["sick reports"])
def list_reports(status: Optional[Literal["open", "treated"]] = None, animal_id: Optional[AnimalFilter] = None,
                 skip: Annotated[int, Query(ge=0, le=100_000)] = 0, limit: Limit = 50,
                 db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """Untreated first, then urgent, then the longest waiting. Farmers see their own, paravets the ones in their care."""
    query = report_rows(user)
    if status:
        query = query.where(TREATED if status == "treated" else ~TREATED)
    if animal_id:
        query = query.where(HealthReport.animal_id == animal_id)
    rows = db.execute(query.order_by(TREATED, case((HealthReport.urgency == "urgent", 0), else_=1),
                                     HealthReport.created_at, HealthReport.report_id).offset(skip).limit(limit)).all()
    return {"count": len(rows), "reports": [show_report(r) for r in rows]}


@router.get("/sick-reports/{report_id}", tags=["sick reports"])
def one_report(report_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """One report, with the treatments given for it."""
    row = db.execute(report_rows(user).where(HealthReport.report_id == report_id)).first()
    if row is None:
        raise HTTPException(404, "Report not found")
    given = db.execute(treatment_rows(user).where(Treatment.report_id == report_id).order_by(Treatment.treatment_id))
    return {**show_report(row), "treatments": [show_treatment(t) for t in given]}


@router.delete("/sick-reports/{report_id}", tags=["sick reports"])
def remove_report(report_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(farmer_only)):
    """Undo your own report, for example if you picked the wrong animal. Not possible once it was treated."""
    undo(db, user, "health_reports", report_id)
    return {"deleted": report_id}


# ---------- Voice notes ----------
MAX_VOICE = 500_000  # bytes. 30 seconds of speech is about 100,000
STARTS = {"audio/webm": (0, b"\x1a\x45\xdf\xa3"), "audio/ogg": (0, b"OggS"), "audio/mp4": (4, b"ftyp")}


async def sound(request: Request) -> bytes:
    return await request.body()


@router.put("/sick-reports/{report_id}/voice", tags=["voice notes"], openapi_extra={"requestBody": {
    "required": True, "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in STARTS}}})
def save_voice(report_id: PathId, request: Request, user: sec.User = Depends(farmer_only), db: Session = Depends(get_db),
               data: bytes = Depends(sound)):
    """Add a voice note to your own untreated report, or replace it. Send the sound file itself as the body, up to 500 KB."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind not in STARTS:
        raise HTTPException(415, "Send the voice note as WebM, Ogg or MP4 sound.")
    place, mark = STARTS[kind]
    if data[place:place + len(mark)] != mark:  # what the file is, not what it says it is
        raise HTTPException(422, "This is not a sound file.")
    sec.limit(db, f"voice:{user.id}", 20, 3600)

    def work():
        treated = db.execute(text("SELECT EXISTS (SELECT 1 FROM treatments t WHERE t.report_id = h.report_id) FROM health_reports h "
                                  "WHERE report_id = :r AND farmer_id = :f"), {"r": report_id, "f": user.id}).scalar()
        if treated is None:
            raise Refused("not_found", "Report not found")
        if treated:
            raise Refused("treated", "This report was already treated.")
        db.execute(text("UPDATE health_reports SET voice_note = :v, voice_type = :k WHERE report_id = :r AND farmer_id = :f"),
                   {"v": data, "k": kind, "r": report_id, "f": user.id})
    save(db, user, work)
    return {"report_id": report_id, "has_voice": True, "bytes": len(data)}


@router.get("/sick-reports/{report_id}/voice", tags=["voice notes"], response_class=Response)
def hear_voice(report_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """The sound, for the farmer who recorded it, the paravets who look after the animal, and admins."""
    if db.execute(report_rows(user).where(HealthReport.report_id == report_id)).first() is None:
        raise HTTPException(404, "Report not found")
    row = db.execute(text("SELECT voice_note, voice_type FROM health_reports WHERE report_id = :r AND voice_note IS NOT NULL"),
                     {"r": report_id}).first()
    if row is None:
        raise HTTPException(404, "This report has no voice note.")
    return Response(bytes(row.voice_note), media_type=row.voice_type, headers={
        "Content-Disposition": f'inline; filename="report-{report_id}.{row.voice_type[6:]}"', "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.delete("/sick-reports/{report_id}/voice", tags=["voice notes"])
def remove_voice(report_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(farmer_only)):
    """Delete your own voice note. The report itself stays."""
    def work():
        if not db.execute(text("UPDATE health_reports SET voice_note = NULL, voice_type = NULL WHERE report_id = :r AND farmer_id = :f "
                               "AND voice_note IS NOT NULL RETURNING 1"), {"r": report_id, "f": user.id}).scalar():
            raise Refused("not_found", "This report has no voice note.")
    save(db, user, work)
    return {"report_id": report_id, "has_voice": False}


# ---------- Photos, and what the app's photo AI thought of them ----------
MAX_PHOTO = 1_000_000  # bytes. The app sends about 150,000; a phone's own camera file can be bigger
MOST_PIXELS = 30_000_000  # a bigger picture is refused before it is opened, so a tiny file can't fill the memory
Finding = Literal["possible_lsd", "possible_fmd", "looks_healthy", "unclear"]
PHOTO_STARTS = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")


def ai_result(finding, confidence) -> dict | None:
    return {"finding": finding, "confidence": float(confidence), "note": "A hint from the photo AI, not a diagnosis."} if finding else None


def clean_photo(data: bytes) -> bytes:
    """The photo saved again as a plain JPEG, at most 1600 pixels wide. Hidden data such as the farm's GPS position goes."""
    if not data.startswith(PHOTO_STARTS):  # what the file is, not what it says it is
        raise HTTPException(422, "Send the photo as a JPEG or PNG picture.")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as picture:
            if picture.width * picture.height > MOST_PIXELS:
                raise HTTPException(422, "This photo is too big. Send a smaller one.")
            picture = ImageOps.exif_transpose(picture).convert("RGB")  # the right way up, before the extra data is dropped
            picture.thumbnail((1600, 1600))
            out = BytesIO()
            picture.save(out, "JPEG", quality=85, optimize=True)  # Pillow writes no EXIF unless asked
    except HTTPException:
        raise
    except Exception:  # broken, cut short, or not a picture at all
        raise HTTPException(422, "This photo could not be opened.")
    return out.getvalue()


@router.put("/sick-reports/{report_id}/photo", tags=["photos"], openapi_extra={"requestBody": {
    "required": True, "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in ("image/jpeg", "image/png")}}})
def save_photo(report_id: PathId, ai_finding: Optional[Finding] = None,
               ai_confidence: Annotated[Optional[float], Query(ge=0, le=1)] = None,
               user: sec.User = Depends(farmer_only), db: Session = Depends(get_db), data: bytes = Depends(sound)):
    """Add a photo to your own untreated report, or replace it. Send the picture itself as the body, up to 1 MB.
    The app may add what its photo AI found (ai_finding and ai_confidence, both or neither). It is kept as a hint."""
    if (ai_finding is None) != (ai_confidence is None):
        raise HTTPException(422, "Send ai_finding and ai_confidence together, or neither.")
    if not data.startswith(PHOTO_STARTS):
        raise HTTPException(422, "Send the photo as a JPEG or PNG picture.")
    sec.limit(db, f"photo:{user.id}", 20, 3600)
    clean = clean_photo(data)

    def work():
        treated = db.execute(text("SELECT EXISTS (SELECT 1 FROM treatments t WHERE t.report_id = h.report_id) FROM health_reports h "
                                  "WHERE report_id = :r AND farmer_id = :f"), {"r": report_id, "f": user.id}).scalar()
        if treated is None:
            raise Refused("not_found", "Report not found")
        if treated:
            raise Refused("treated", "This report was already treated.")
        db.execute(text("UPDATE health_reports SET photo = :p, photo_type = 'image/jpeg', ai_finding = :a, ai_confidence = :c "
                        "WHERE report_id = :r AND farmer_id = :f"),
                   {"p": clean, "a": ai_finding, "c": ai_confidence, "r": report_id, "f": user.id})
    save(db, user, work)
    return {"report_id": report_id, "has_photo": True, "bytes": len(clean), "ai": ai_result(ai_finding, ai_confidence)}


@router.get("/sick-reports/{report_id}/photo", tags=["photos"], response_class=Response)
def see_photo(report_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """The photo, for the farmer who took it, the paravets who look after the animal, and admins."""
    if db.execute(report_rows(user).where(HealthReport.report_id == report_id)).first() is None:
        raise HTTPException(404, "Report not found")
    row = db.execute(text("SELECT photo FROM health_reports WHERE report_id = :r AND photo IS NOT NULL"), {"r": report_id}).first()
    if row is None:
        raise HTTPException(404, "This report has no photo.")
    return Response(bytes(row.photo), media_type="image/jpeg", headers={
        "Content-Disposition": f'inline; filename="report-{report_id}.jpg"', "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.delete("/sick-reports/{report_id}/photo", tags=["photos"])
def remove_photo(report_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(farmer_only)):
    """Delete your own photo, and the AI result that came from it. The report itself stays."""
    def work():
        if not db.execute(text("UPDATE health_reports SET photo = NULL, photo_type = NULL, ai_finding = NULL, ai_confidence = NULL "
                               "WHERE report_id = :r AND farmer_id = :f AND photo IS NOT NULL RETURNING 1"),
                          {"r": report_id, "f": user.id}).scalar():
            raise Refused("not_found", "This report has no photo.")
    save(db, user, work)
    return {"report_id": report_id, "has_photo": False}


# ---------- Treatments ----------
def treatment_rows(user: sec.User):
    return allowed(select(Treatment, HealthReport.symptoms, Paravet.name)
                   .join(Paravet, Paravet.paravet_id == Treatment.paravet_id)
                   .outerjoin(HealthReport, HealthReport.report_id == Treatment.report_id), Treatment, user)


def show_treatment(row) -> dict:
    t, symptoms, paravet = row
    return {"treatment_id": t.treatment_id, "animal_id": t.animal_id, "medicine": t.medicine, "treated_on": t.treated_on,
            "report_id": t.report_id, "for": symptoms, "paravet": paravet}


@router.post("/treatments", status_code=201, tags=["treatments"])
def treat_animal(body: TreatmentIn, db: Session = Depends(get_db), user: sec.User = Depends(paravet_only)):
    """Record a treatment. Add the report_id to close a sick report."""
    def work():
        _, new_id = add_treatment(db, user, body)
        # Giving the same medicine twice a day is normal. Saving it twice within 2 minutes is a double tap.
        same = db.execute(text("""
            SELECT 1 FROM treatments t JOIN sync.records r ON r.table_name = 'treatments' AND r.record_id = t.treatment_id
            WHERE t.animal_id = :a AND t.paravet_id = :p AND t.treated_on = :d AND lower(t.medicine) = lower(:m)
              AND t.report_id IS NOT DISTINCT FROM CAST(:r AS int) AND t.treatment_id <> :n
              AND r.changed_at > clock_timestamp() - interval '2 minutes'"""),
            {"a": body.animal_id, "p": user.id, "d": body.treated_on, "m": body.medicine, "r": body.report_id, "n": new_id}).first()
        if same:
            raise Refused("already_recorded", "You just saved this treatment. For a second dose, wait 2 minutes.")
        return new_id
    new_id = save(db, user, work)
    return show_treatment(db.execute(treatment_rows(user).where(Treatment.treatment_id == new_id)).one())


@router.get("/treatments", tags=["treatments"])
def list_treatments(animal_id: Optional[AnimalFilter] = None, after_id: AfterId = 0, limit: Limit = 50,
                    db: Session = Depends(get_db), user: sec.User = Depends(sec.current_user)):
    """Treatments given to the animals you may see."""
    query = treatment_rows(user).where(Treatment.treatment_id > after_id)
    if animal_id:
        query = query.where(Treatment.animal_id == animal_id)
    rows = db.execute(query.order_by(Treatment.treatment_id).limit(limit)).all()
    return {"count": len(rows), "treatments": [show_treatment(r) for r in rows]}


@router.delete("/treatments/{treatment_id}", tags=["treatments"])
def remove_treatment(treatment_id: PathId, db: Session = Depends(get_db), user: sec.User = Depends(paravet_only)):
    """Undo a wrong entry. Only the paravet who wrote it can. Its sick report opens again."""
    undo(db, user, "treatments", treatment_id)
    return {"deleted": treatment_id}
