"""The admin dashboard: what is going on, and what needs attention today. Counts only, never anybody's phone number."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import security as sec
from ..database import get_db
from ..records import india_today

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(sec.needs_database)])

# One query, so every number is from the same moment and they always agree with each other.
# Overdue, due and protected use the newest dose of each vaccine, for animals that are not sold or dead.
QUERY = text("""
WITH animal AS MATERIALIZED (
        SELECT a.animal_id, a.farmer_id, COALESCE(a.species, 'not set') AS species, f.village_id, a.checked_at IS NOT NULL AS checked
        FROM animals a JOIN farmers f USING (farmer_id) WHERE a.status = 'active'),
    dose AS MATERIALIZED (
        SELECT d.farmer_id, d.disease, d.next_due, f.village_id, a.checked_at IS NOT NULL AS checked
        FROM notify.newest_dose d JOIN farmers f USING (farmer_id) LEFT JOIN animals a USING (animal_id, farmer_id)),
    sick AS MATERIALIZED (
        SELECT h.urgency, f.village_id FROM health_reports h JOIN farmers f USING (farmer_id)
        WHERE NOT EXISTS (SELECT 1 FROM treatments t WHERE t.report_id = h.report_id)),
    week AS (
        SELECT monday::date FROM generate_series(date_trunc('week', CAST(:today AS timestamp)) - make_interval(weeks => :weeks - 1),
                                                 date_trunc('week', CAST(:today AS timestamp)), '1 week') AS monday),
    first_day AS (SELECT min(monday) AS d FROM week),
    given AS (SELECT date_trunc('week', given_on)::date AS monday, count(*) AS n FROM vaccinations
              WHERE given_on >= (SELECT d FROM first_day) GROUP BY 1),
    treated AS (SELECT date_trunc('week', treated_on)::date AS monday, count(*) AS n FROM treatments
                WHERE treated_on >= (SELECT d FROM first_day) GROUP BY 1),
    reported AS (SELECT date_trunc('week', created_at::timestamptz AT TIME ZONE 'Asia/Kolkata')::date AS monday, count(*) AS n
                 FROM health_reports WHERE created_at >= (SELECT d FROM first_day) - 1 GROUP BY 1),
    trouble AS (SELECT village_id, sum(late)::int AS doses_overdue, sum(ill)::int AS sick_open FROM (
                    SELECT village_id, 1 AS late, 0 AS ill FROM dose WHERE next_due < :today
                    UNION ALL SELECT village_id, 0, 1 FROM sick) x GROUP BY 1)
SELECT jsonb_build_object(
    'totals', jsonb_build_object(
        'farmers', (SELECT count(*) FROM farmers),
        'paravets', (SELECT count(*) FROM paravets WHERE status = 'active'),
        'villages', (SELECT count(*) FROM villages),
        'animals', (SELECT count(*) FROM animal),
        'animals_by_species', (SELECT COALESCE(jsonb_object_agg(species, n), '{}') FROM (SELECT species, count(*) AS n FROM animal GROUP BY 1) s)),
    'attention', jsonb_build_object(
        'paravets_waiting', (SELECT count(*) FROM paravets WHERE status = 'pending'),
        'sick_open', (SELECT count(*) FROM sick),
        'sick_urgent', (SELECT count(*) FROM sick WHERE urgency = 'urgent'),
        'milk_drops', (SELECT count(*) FROM notify.milk_drop),
        'doses_overdue', (SELECT count(*) FROM dose WHERE next_due < :today),
        'doses_due_7_days', (SELECT count(*) FROM dose WHERE next_due BETWEEN :today AND :today + 7),
        'animals_without_paravet', (SELECT count(*) FROM animal a WHERE NOT EXISTS (
            SELECT 1 FROM paravet_care c JOIN paravets p USING (paravet_id)
            WHERE c.animal_id = a.animal_id AND c.farmer_id = a.farmer_id AND p.status = 'active')),
        'farmers_without_village', (SELECT count(*) FROM farmers WHERE village_id IS NULL),
        'animals_unchecked', (SELECT count(*) FROM animal WHERE NOT checked),
        'outbreaks_open', (SELECT count(*) FROM outbreak_alerts WHERE closed_at IS NULL)),
    'coverage', (SELECT COALESCE(jsonb_agg(jsonb_build_object('vaccine', v.disease, 'protected', c.n, 'animals', t.n,
                     'percent', floor(100.0 * c.n / NULLIF(t.n, 0))) ORDER BY v.vaccine_id), '[]')
                 FROM vaccines v CROSS JOIN (SELECT count(*) AS n FROM animal WHERE checked) t
                 CROSS JOIN LATERAL (SELECT count(*) AS n FROM dose WHERE disease = v.disease AND next_due >= :today AND checked) c),
    'weeks', (SELECT jsonb_agg(jsonb_build_object('monday', week.monday, 'doses', COALESCE(given.n, 0),
                  'sick_reports', COALESCE(reported.n, 0), 'treatments', COALESCE(treated.n, 0)) ORDER BY week.monday)
              FROM week LEFT JOIN given USING (monday) LEFT JOIN reported USING (monday) LEFT JOIN treated USING (monday)),
    'villages', (SELECT COALESCE(jsonb_agg(jsonb_build_object('village', name, 'doses_overdue', doses_overdue, 'sick_open', sick_open)
                     ORDER BY doses_overdue + sick_open DESC, name), '[]')
                 FROM (SELECT v.name, doses_overdue, sick_open FROM trouble LEFT JOIN villages v USING (village_id)
                       ORDER BY doses_overdue + sick_open DESC, v.name LIMIT 5) top))
""")


@router.get("/dashboard")
def dashboard(weeks: Annotated[int, Query(ge=1, le=52, description="How many weeks of history")] = 8,
              db: Session = Depends(get_db), admin: sec.User = Depends(sec.admin_only)):
    """Totals, what needs attention, vaccine coverage, weekly activity and the 5 villages that need the most help.

    Coverage counts every active, checked animal for every vaccine, also those that don't need it (goats and LSD, for example).
    Animals still waiting for a paravet's check are left out: nobody has seen them yet."""
    sec.limit(db, f"dashboard:{admin.id}", 60, 60)
    today = india_today()
    return {"today": today, **db.execute(QUERY, {"today": today, "weeks": weeks}).scalar_one()}
