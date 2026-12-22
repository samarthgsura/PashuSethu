# PashuSetu backend: testing criteria (Task 1)

**Task under test:** FastAPI setup and PostgreSQL tables (B13, owner: Ganesh H R)
**Pass rule:** every test below passes. Automated tests build their own temporary database, so they never touch real data.

---

## 1. Before you test

| Check | How |
|---|---|
| PostgreSQL is running | Windows key, type `services`, find **postgresql-x64-19**: Status = Running |
| Project packages installed | In the project folder: `.venv\Scripts\activate` then `pip install -r requirements.txt -r requirements-dev.txt` |
| `.env` has the right password | `DATABASE_URL=postgresql+psycopg://postgres:<password>@localhost:5432/pashusetu` (special characters URL-encoded, e.g. `!` = `%21`, `@` = `%40`, `#` = `%23`, `$` = `%24`) |
| Database built | `python setup_db.py` prints `13 tables:` and `PostGIS 3.7.0` |

## 2. Run the automated tests (one command)

```
cd C:\Users\smaga\OneDrive\Desktop\PashuSethu\pashusetu-backend
.venv\Scripts\activate
python -m pytest -v
```

**Expected:** `370 passed`. Any `FAILED` line names the test ID below that broke.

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
| B1 | All tables exist | the 13 tables are present |
| B2 | Super key exists | `animals_super_key` = UNIQUE (animal_id, farmer_id) |
| B3 | Super key is used | vaccinations, health_reports, daily_checkins, treatments and paravet_care each have a 2-column FK to animals |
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

### D. API (logged in as an admin)
| ID | Request | Pass when |
|---|---|---|
| D1 | `GET /health` | 200, `status: ok`, PostGIS 3.x |
| D2 | `GET /tables` | 200, lists all 13 tables |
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

### G. Login works
| ID | Criterion |
|---|---|
| G1, G4 | Farmer logs in with an OTP; admin logs in with a password |
| G2 | A new farmer's account is created only after the OTP is correct |
| G3 | A new paravet can't log in until approved |
| G5, G6 | Logout ends the session; the admin site opens, and the old page address leads to it |

### H. Attacks on the code and the password (must FAIL)
| ID | The attacker tries to... |
|---|---|
| H1, H2 | guess an OTP more than 3 times, one by one or 20 at once |
| H3, H4, H5 | reuse a code, use an expired one, or use it for another role or purpose |
| H6 | check many numbers for an account (stopped after 10 in 15 minutes), or get an SMS without one |
| H7, H8 | send many SMS to one number, or guess the admin password |
| H9, H10 | log in with the demo placeholder, or find a code or password stored or echoed back |

### I. Each person sees only what they should
| ID | Criterion |
|---|---|
| I1 | Not logged in: 401 on every data API |
| I2 | Geetha can't see Ramesh's animals, history or due doses |
| I3, I4 | A paravet sees only animals in their care, and is out at once when blocked |

### J. Browser and server safety
| ID | Criterion |
|---|---|
| J1, J2 | Requests from other websites are refused; a planted cookie is replaced |
| J3 | On a real server, cookies need HTTPS and OTPs are never printed |
| J4, J5, J6 | Huge requests, faked IP addresses and bad phone numbers are refused |
| J7 | Saving the SMS key keeps the other settings |

---

### K. Admin login in two steps
| ID | Pass when |
|---|---|
| K1, K2 | A password alone, or a code alone, does not log anyone in |
| K3, K4 | A code never works twice; code guessing stops after 5 tries |
| K5, K6, K7 | The app secret is encrypted; weak passwords are refused; changing a password ends every login |
| K8, K9 | Forged, changed, expired or wrong-purpose JWTs are refused |

### L. Approving paravets
| ID | Pass when |
|---|---|
| L1, L2, L3 | Approve works, reject and block need a reason, impossible decisions are refused |
| L4 | If the audit entry fails, the approval is cancelled too |
| L5, L6, L7 | Only admins get in; SQL typed in a box stays text; unexpected input is refused |

### M. The audit log can't be changed
| ID | Pass when |
|---|---|
| M1 | UPDATE, DELETE and TRUNCATE are refused by PostgreSQL |
| M2, M3 | A row changed or removed by going around the lock is detected |
| M4, M5 | Nobody can fake the time or seal; admin logins are recorded |
| M6 | 24 entries written at once keep one unbroken chain (skipped unless the database name ends in `_dev`) |

### N to S. Offline sync
| ID | Pass when |
|---|---|
| N1 to N5 | Copied, changed, old or wrongly signed requests are refused; a login or a key alone is not enough |
| N6 to N10 | Old logins can't add phones; 3 phones at most; lost phones and blocked paravets are shut out |
| O1 to O4 | Saved with the right due date; a repeat is never saved twice; one bad record doesn't stop the others |
| O5 to O10 | Bad input and SQL are harmless; people can only touch their own animals and do their own job |
| P1 to P5 | Conflicts are reported; deleted records stay deleted; only the writer can delete |
| Q1 to Q6 | Only changes are sent; pages miss nothing; nobody gets other people's records |
| R1 to R5 | Size limits, zip bombs, rate limits, "busy" answers and GZIP work |
| S1, S2 | The phone's file can't be read or edited; the signature covers everything |

### T, U, V. Animals, vaccinations, paravets
| ID | Pass when |
|---|---|
| T1 to T3 | Farmers add only their own animals; everyone sees only what they should |
| T4 to T6 | Search and pages work; a second change gets 409; only paravets link ear tags |
| U1 to U3 | Doses get the right due date; wrong or repeated doses are refused; only paravets record them |
| U4 to U6 | Only the writer can undo; online doses reach offline phones; too many writes are slowed down |
| V1 to V7 | Right profile numbers; nobody does another role's job; assigning opens and closes access; only admins assign; always in the audit log |

### X, Y. Sick reports and treatments
| ID | Pass when |
|---|---|
| X1, X2 | A report goes from farmer to paravet to treated; open and urgent ones come first |
| X3, X4 | People see only their own animals and do only their own job |
| X5, X6, X7 | The same open report twice is refused; undo works only before treatment; bad input is refused |
| Y1 to Y3 | Treatments work with or without a report; the report must match the animal; a double tap is saved once |
| Y4 to Y6 | Bad input is refused; only the writer can undo; online records reach offline phones |

### W. Vaccine reminders
| ID | Pass when |
|---|---|
| W1 to W3 | Right stage for each day; a newer dose cancels the old reminder; sold and dead animals are skipped |
| W4, W11 | People see only their own animals; blocked paravets get nothing |
| W5 | No SMS unless the person switched it on |
| W6, W7, W8 | Each reminder goes once; many animals make one SMS; it always fits in one SMS |
| W9, W10 | A failed SMS is tried again; daily and monthly caps keep SMS free for OTPs |
| W12, W13 | Admins can look before sending; sending is in the audit log; bad settings are refused |

### Z. Outbreak alerts and Row Level Security
| What | Pass when |
|---|---|
| Distances | Hosahalli to Gajanur is 8.9 km; a circle of 8 km has 1 village, 9 km has 2 |
| Alerts | Only people inside see them; one open alert per disease and village; closing needs a reason; all in the audit log |
| Roles | Only admins raise, close, preview and add villages |
| Row Level Security | With no filter in the query, each person still sees only their own rows, and nobody sees any if the app doesn't say who is asking |
| Limited account | It can't drop tables, switch the rules off, edit the audit log, add admins or change an owner |
| Limits | A slow query is stopped; a link to another computer always uses TLS; the map index is used |

### AA. Admin dashboard
| What | Pass when |
|---|---|
| Numbers | Each one changes exactly when the data does, and agrees with the due list, the sick report list and the approval list |
| Dates | Due today is not overdue; weeks start on Monday in Indian time, even if the server runs elsewhere |
| Edge cases | Works with no animals; farmers without a village are counted; only the 5 worst villages are shown |
| Coverage | Counts only animals a paravet has checked; a vaccinated but unchecked animal is added the moment it is checked |
| Privacy | Admins only; no names, phone numbers or symptoms in the answer |

### CC. Daily milk
| What | Pass when |
|---|---|
| Saving | The whole herd is saved, or nothing; saving again corrects the day; 0 to 100 litres; no future dates; no sold animals |
| Milk drop | 30% less is shown, 29% is not; needs 3 of the last 7 days; the low day is not part of "usual"; gone after correcting a typing mistake |
| Privacy | A farmer sees only their animals, a paravet only the ones in their care, also when the database is asked without the API |
| Two at once | 40 saves at the same moment for the same 2 cows leave 2 rows |

### DD. Voice notes
| What | Pass when |
|---|---|
| Whole story | The farmer records, listens, deletes or replaces; the paravet of that animal can listen |
| Privacy | Other farmers, and paravets who don't look after the animal, can't hear it or learn that it exists; only the farmer who wrote the report can change it, also when the database is asked without the API |
| Wrong files | Only WebM, Ogg and MP4 sound, checked by the first bytes of the file; at most 500 KB; at most 20 an hour |
| Bad connection | The report is saved first. If the voice note then fails, the page says so and it can be added later |
| Microphone | It goes off when the recording stops, the form is closed or another tab is opened |

### GG. Photos and the photo AI
| What | Pass when |
|---|---|
| Whole story | The farmer adds, replaces or deletes a photo (JPEG or PNG); the animal's paravet and admins can see it |
| AI result | Kept with its photo as a hint; a new photo without a result, or deleting the photo, removes it; only the 4 known findings, 0 to 1, both or neither |
| Privacy | Other farmers and paravets who don't look after the animal can't see it; only the farmer who wrote the report can change it; GPS and phone name are removed |
| Wrong files | GIF, a fake JPEG, a cut-short file, a script, a 36-megapixel picture and an empty body are refused; at most 1 MB; at most 20 an hour |
| Database | Even without the API, a result can't exist without a photo, and unknown findings are refused |

### HH. Animal details and dose details (`tests/test_field_details.py`)
| ID | What | Pass when |
|---|---|---|
| HH1 | Farmer adds name, sex, birth date | Saved and shown; all three stay optional |
| HH2 | Wrong details | Unknown sex, a future or pre-1990 birth date, an empty, too long or control-character name: refused (422) |
| HH3, HH4 | Batch and dose | Saved with the vaccination, sent to phones by sync and shown in the API; both optional |
| HH5 | Wrong batch or dose | 0 or more than 100 mL, 3 decimals, NaN, an empty, too long or multi-line batch: refused as `bad_data` |
| HH6 | Database | Even without the API, a wrong sex, an old birth date, a negative dose or a blank batch are refused |
| HH7 | Sync | Every synced animal carries its name, sex, birth date and village |

### II. Animal check: "Not checked yet" until a paravet scans the tag (`tests/test_animal_check.py`)
| ID | What | Pass when |
|---|---|---|
| II1 | New animal | A farmer's new animal is "not checked"; the admin's "Waiting for check" list and dashboard count show it |
| II2 | Check by scanning | The paravet who looks after it scans the tag: it is checked, by that paravet, at that time; an untagged animal gets the scanned tag |
| II3 | Wrong animal | A tagged animal checked with another tag is refused ("not the tag of this animal") and stays unchecked |
| II4 | Tag of another animal | Refused; the animal stays unchecked |
| II5 | Who may check | Not a paravet outside its care (404), not the owner (403); a bad tag or extra fields are refused (422) |
| II6 | Offline | A check saved on the phone is applied once; a resend is a duplicate; scanning again changes nothing; phones pull the new state |
| II7 | Offline, wrong tag | Comes back as the problem `wrong_tag`, shown in Records |
| II8 | Sold or dead | Can't be checked |
| II9 | Coverage | A vaccinated but unchecked animal is not in coverage; after the check it is |
| II10 | Database | Even without the API: a new animal can't start checked, a check can't be undone or changed, only an active paravet in its care can check, and a check needs a tag |
| II11 | Admin site | Has the "Waiting for check" list with a Paravets button, and the dashboard line |
| **Still to do by hand** | Phone | Farmer adds an animal in the app ("Not checked yet", no proof QR); paravet scans its real tag; the badge goes, the proof appears, coverage goes up |

### JJ. Outbreak SMS (`tests/test_outbreak_sms.py`)
| ID | What | Pass when |
|---|---|---|
| JJ1 | Who gets one | Raising an alert sends one SMS to each person inside the circle who switched SMS on; nobody outside |
| JJ2 | Consent | Nobody who never switched SMS on, or switched it off, gets one |
| JJ3 | Only once | Pressing Send SMS again never sends a second SMS to the same person for the same alert |
| JJ4, JJ5 | Paravets | A paravet who looks after an animal inside gets one (with a paravet text); a blocked paravet doesn't |
| JJ6 | Order | 10 at a time, nearest village first; Send SMS again sends the rest |
| JJ7 | Caps | At most 40 SMS a day and 280 a month (shared with reminders), so login codes always get through |
| JJ8 | Failure | A failed SMS is tried again on the next Send SMS |
| JJ9, JJ10 | Choices | An alert can be raised without SMS; a closed alert sends nothing |
| JJ11, JJ12 | Privacy | Answers give counts only, never names or numbers; written to the audit log; admins only |
| JJ13, JJ14 | Text | English fits in 1 SMS, Kannada in 2, also with a long village name; Kannada speakers get Kannada |
| JJ15 | Admin site | Each open alert has a Send SMS button showing how many were told |
| **Still to do by hand** | Phone | Switch on SMS alerts in the app, raise an alert around your village, and receive the SMS |

### EE. English or Kannada
| What | Pass when |
|---|---|
| Choice | Kept with the account, so it follows the person to another phone; the admin site remembers it on that computer |
| Complete | Every text in the admin site has a Kannada text, with the same {words in brackets} |
| SMS | Vaccine reminders use the person's language; a Kannada reminder is at most 2 SMS long |
| Small phones | No sideways scrolling at 320, 360 and 440 pixels |
| **Still to do by hand** | A Kannada reader checks every line of `B13_Kannada_check.csv` |

### FF. Ear tag scanner
| What | Pass when |
|---|---|
| Reading | Code 128 barcodes with 12 digits, also turned, upside down, dark, noisy or blurred; two lines in the picture (and two camera pictures) must agree |
| Refusing | A wrong check number, 10 or 14 digits, letters, a half-hidden barcode or random stripes give no number |
| Privacy | Pictures never leave the device; scanning another farmer's animal says "No animal found" |
| Camera | It goes off after reading, Cancel, Esc, logging out, or leaving the page |
| No camera | The page says so; a photo or typing still works |
| **Still to do by hand** | Scan a real ear tag with a real phone |

### BB. The admin website
| What | Pass when |
|---|---|
| Only admins | Email, password and authenticator code; a farmer's or paravet's login is logged out with "use the app"; no farmer or paravet screens in the code |
| Every tab | Dashboard, People, Animals, Sick, Alerts and Records each load; the animal buttons are Paravets, Milk and History only |
| Waiting for check | The Animals tab starts with the animals no paravet has checked yet; each animal says who checked it and when |
| Actions | Outbreak preview, ear tag scan with the laptop camera, approve and block paravets |
| Safety | Camera allowed, microphone blocked; every API the site calls exists; people's text stays text |
| Logout | The session ends and nothing stays on the page |
| Screens | No sideways scrolling at 320, 768 and 1280 pixels; tabs in one row on a computer |

### KK. How a new animal reaches a paravet: the village, or a QR code (`tests/test_share.py`)

| ID | Test | Expected |
|---|---|---|
| KK1 | Farmer adds an animal | The active paravet of the farmer's village gets it at once and can check it |
| KK2 | Several paravets in the village | The one who already looks after this farmer's animals, otherwise the least busy. Never a pending or blocked one |
| KK3 | No paravet in the village | The answer says so. Choosing another village gives the waiting animals to its paravet |
| KK4 | Admin approves a paravet | Animals waiting in that village go to them |
| KK5 | Paravet changes village again and again | Only the first choice brings animals, so nobody can collect farmers |
| KK6 | Sold animals, or animals with a paravet | Left alone |
| KK7 | QR scanned offline, then checked and vaccinated | All 3 saved at the next sync; scanning again changes nothing |
| KK8 | Changed, made-up, or somebody else's QR code | Refused, and nothing is assigned |
| KK9 | QR code older than 7 days, or a sold animal | Refused |
| KK10 | Lost phone removed; a farmer sends a code | The old codes stop working; only paravets can take an animal |
| KK11 | SQL written by hand | The database keeps the same rules |

### LL. The app itself, tapped by a test (`pashusetu-app/test/flow_test.dart`)

| ID | Test | Expected |
|---|---|---|
| LL1 | EN / Kannada switch on login and sign up | Switches there and back, twice; the typed number stays |
| LL2 | Farmer adds an animal and taps Done | Back on My animals; the paravet sees "new animals to check", scans the tag, and it is checked |
| LL3 | **Share offline · QR** on the home screen: farmer to paravet and back, both phones offline | The animal, then the dose, arrive by QR; after the sync the server has everything once |
| LL4 | Made-up QR code | Taken off the phone again when the server refuses it |
| LL5 | One phone used by farmer and paravet in turn, 8 logins | Never blocked by the 3-phone limit |
| LL6 | Choose my village | Saved on the server |
| LL7 | Log in again with records waiting | The waiting records are kept and sent |
| LL8 | Camera not allowed on the QR page | The page says how to allow it |
| LL10 | Online server asleep | The app says it is starting and waits up to 90 seconds; a web page is not taken as an answer |
| LL11 | New app version with another server address | Waiting records go to the old server first. Then the phone logs out and starts fresh on the new one |
| LL9 | Version shown on the login screen and in Profile | The same as in pubspec.yaml |

**Not covered:** the real camera, two real phones, and the scan distance. Try these by hand.

## 4. Manual checks in the browser (for the demo)

1. Start the server: `uvicorn app.main:app --reload`
2. Open **http://127.0.0.1:8000/docs**
3. Log in first at **http://127.0.0.1:8000/admin** as an admin (set the password once with `set_admin_password.py`), then come back to `/docs`.
4. For each row below: click the API, then **Try it out**, fill the box, then **Execute**. Compare the **Response body**.

| Step | API | Input | You should see |
|---|---|---|---|
| M1 | `/health` | none | `"status": "ok"`, `"postgresql": "19.0"`, `"postgis": "3.7.0"` |
| M2 | `/tables` | none | 13 names with counts, e.g. `"vaccines": 4` |
| M3 | `/farmers/{farmer_id}/animals` | `1` | Ramesh with 2 cows |
| M4 | `/farmers/{farmer_id}/animals` | `2` | Geetha with 1 buffalo |
| M5 | `/farmers/{farmer_id}/animals` | `99999` | Code **404** |
| M6 | `/animals/{animal_id}/history` | `1` | FMD by Lakshmi; Meloxicam for fever |
| M7 | `/vaccinations/due` | days `200` | 2 doses due 2027-06-01 |

## 5. Manual check in pgAdmin (optional)

1. Open **pgAdmin 4**, then Servers, PashuSetu, enter the password.
2. Databases, then **pashusetu**, then Schemas, public, **Tables**: 13 tables (plus `spatial_ref_sys` from PostGIS).
3. Right-click `pashusetu`, then **Query Tool**, and run the super key test:
   ```sql
   INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on)
   VALUES (1, 2, 1, 1, CURRENT_DATE);
   ```
   **Expected:** ERROR, violates foreign key constraint `vaccinations_animal_id_farmer_id_fkey`.

## 6. Recording results

| Date | Tester | pytest result | Manual M1 to M7 | Notes |
|---|---|---|---|---|
| | | __ / 370 passed | __ / 7 OK | |

## 7. If something fails

| Symptom | Fix |
|---|---|
| `connection refused` | PostgreSQL service is stopped: start **postgresql-x64-19** in Services |
| `Run setup_db.py first` | The app's own database account is missing: run `.venv\Scripts\python setup_db.py` |
| `password authentication failed` | wrong password in `.env`, or special characters not encoded |
| `extension "postgis" is not available` | PostGIS not installed for version 19: rerun the PostGIS 3.7 installer |
| `relation ... does not exist` | run `python setup_db.py` |
| `SSL was required` | that is the PEM tool, not our app: ignore PEM |
| D3 to D6 fail but A to C pass | demo rows missing: on an empty database `setup_db.py` reloads them |
