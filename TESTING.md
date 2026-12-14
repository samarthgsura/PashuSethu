# PashuSetu backend: testing criteria (Task 1)

**Task under test:** FastAPI setup and PostgreSQL tables (B13, owner: Ganesh H R)
**Pass rule:** every test below passes. Automated tests never change real data (each runs in a transaction that is rolled back).

---

## 1. Before you test

| Check | How |
|---|---|
| PostgreSQL is running | Windows key, type `services`, find **postgresql-x64-19**: Status = Running |
| Project packages installed | In the project folder: `.venv\Scripts\activate` then `pip install -r requirements.txt -r requirements-dev.txt` |
| `.env` has the right password | `DATABASE_URL=postgresql+psycopg://postgres:<password>@localhost:5432/pashusetu` (special characters URL-encoded, e.g. `!` = `%21`, `@` = `%40`, `#` = `%23`, `$` = `%24`) |
| Database built | `python setup_db.py` prints `12 tables:` and `PostGIS 3.7.0` |

## 2. Run the automated tests (one command)

```
cd C:\Users\smaga\OneDrive\Desktop\PashuSethu\pashusetu-backend
.venv\Scripts\activate
python -m pytest -v
```

**Expected:** `26 passed`. Any `FAILED` line names the test ID below that broke.

---

## 3. The criteria

### A. Environment
| ID | Criterion | Pass when |
|---|---|---|
| A1 | PostgreSQL version | 17 or newer |
| A2 | PostGIS installed | version starts with 3. |

### B. Structure
| ID | Criterion | Pass when |
|---|---|---|
| B1 | All tables exist | the 12 tables are present |
| B2 | Super key exists | `animals_super_key` = UNIQUE (animal_id, farmer_id) |
| B3 | Super key is used | vaccinations, health_reports, treatments and paravet_care each have a 2-column FK to animals |
| B4 | Vaccine menu seeded | FMD 6, LSD 12, HS 12, BQ 12 months |

### C. Rules the database must enforce (negative tests: the insert must be REJECTED)
| ID | Try to... | Expected |
|---|---|---|
| C1 | vaccinate cow 1 under farmer 2 (wrong owner) | rejected: foreign key |
| C2 | record a dose by paravet 999 (does not exist) | rejected: foreign key |
| C3 | add a farmer with an existing phone | rejected: unique |
| C4 | add a farmer with no name | rejected: not null |
| C5 | set report urgency to 'maybe' | rejected: check |
| C6 | set animal status to 'lost' | rejected: check |
| C7 | assign the same paravet to the same cow twice | rejected: primary key |
| C8 | raise an alert with radius 0 km | rejected: check |
| C9 | sell cow 1 to farmer 2 | **accepted**, and all its vaccinations, reports, treatments and care rows now show farmer 2 |

### D. API
| ID | Request | Pass when |
|---|---|---|
| D1 | `GET /health` | 200, `status: ok`, PostGIS 3.x |
| D2 | `GET /tables` | 200, lists all 12 tables |
| D3 | `GET /farmers/1/animals` | only farmer 1's animals |
| D4 | `GET /farmers/99999/animals` | 404 Farmer not found |
| D5 | `GET /animals/1/history` | has `vaccinations` and `treatments`, each dose shows vaccine, date, paravet |
| D6 | `GET /vaccinations/due?days=400` | sorted by next_due, earliest first |
| D7 | `GET /farmers/abc/animals` | 422 (input must be a number) |

### E. Map (PostGIS)
| ID | Criterion | Pass when |
|---|---|---|
| E1 | Villages near Hosahalli | within 5 km: Hosahalli only. Within 10 km: Hosahalli and Gajanur (about 9 km apart) |

### F. Secrets
| ID | Criterion | Pass when |
|---|---|---|
| F1 | Password kept out of code | `.env` is in `.gitignore`, and no password appears in `app/*.py` or `schema.sql` |

---

## 4. Manual checks in the browser (for the demo)

1. Start the server: `uvicorn app.main:app --reload`
2. Open **http://127.0.0.1:8000/docs**
3. For each row below: click the API, then **Try it out**, fill the box, then **Execute**. Compare the **Response body**.

| Step | API | Input | You should see |
|---|---|---|---|
| M1 | `/health` | none | `"status": "ok"`, `"postgresql": "19.0"`, `"postgis": "3.7.0"` |
| M2 | `/tables` | none | 12 names with counts, e.g. `"vaccines": 4` |
| M3 | `/farmers/{farmer_id}/animals` | `1` | Ramesh with 2 cows |
| M4 | `/farmers/{farmer_id}/animals` | `2` | Geetha with 1 buffalo |
| M5 | `/farmers/{farmer_id}/animals` | `99999` | Code **404** |
| M6 | `/animals/{animal_id}/history` | `1` | FMD by Lakshmi; Meloxicam for fever |
| M7 | `/vaccinations/due` | days `200` | 2 doses due 2027-06-01 |

## 5. Manual check in pgAdmin (optional)

1. Open **pgAdmin 4**, then Servers, PostgreSQL 19, enter the password.
2. Databases, then **pashusetu**, then Schemas, public, **Tables**: 12 tables (plus `spatial_ref_sys` from PostGIS).
3. Right-click `pashusetu`, then **Query Tool**, and run the super key test:
   ```sql
   INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on)
   VALUES (1, 2, 1, 1, CURRENT_DATE);
   ```
   **Expected:** ERROR, violates foreign key constraint `vaccinations_animal_id_farmer_id_fkey`.

## 6. Recording results

| Date | Tester | pytest result | Manual M1 to M7 | Notes |
|---|---|---|---|---|
| | | __ / 26 passed | __ / 7 OK | |

## 7. If something fails

| Symptom | Fix |
|---|---|
| `connection refused` | PostgreSQL service is stopped: start **postgresql-x64-19** in Services |
| `password authentication failed` | wrong password in `.env`, or special characters not encoded |
| `extension "postgis" is not available` | PostGIS not installed for version 19: rerun the PostGIS 3.7 installer |
| `relation ... does not exist` | run `python setup_db.py` |
| `SSL was required` | that is the PEM tool, not our app: ignore PEM |
| D3 to D6 fail but A to C pass | demo rows missing: on an empty database `setup_db.py` reloads them |
