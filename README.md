# 🐄 PashuSetu: Livestock Health Record and Vaccination Tracker

**Team B13 · 3rd sem AIML · JNNCE Shivamogga**

| Name | USN | Role in the backend plan |
|---|---|---|
| Samarth G | 260641 ⚠️ *(check: should match 4JN25AI…)* | Offline sync, outbreak radar, deployment |
| Aryan S Nambiar | 4JN25AI007 | OTP login, SMS via TextBee, API docs |
| Ganesh H R | 4JN25AI019 | **Task 1: FastAPI + PostgreSQL**, admin approval, reminders, dashboard |
| Dhruva D V | 4JN25AI014 | Animal and vaccination API, sick reports, API testing |

---

## 1. What it is
- 📱 An **offline-first** app for paravets and farmers in villages.
- 💉 Keeps each cow's **vaccination and treatment record**.
- ⏰ Reminds farmers when the **next dose is due**.
- 🗺️ Warns nearby villages when a disease breaks out (**outbreak radar**).
- 🧑‍💼 Has an **admin console** that approves paravets and keeps an audit diary.

---

## 2. Project status (14 Dec 2026)

| Part | Status |
|---|---|
| 🎨 **Frontend:** Figma prototype | ✅ Done (clickable) |
| 🗄️ **Database design:** 12 tables | ✅ Done |
| ⚙️ **Backend Task 1:** FastAPI + PostgreSQL | ✅ Done, 26/26 tests pass |
| 🔐 Task 2 and later: login, approval, sync, alerts | ⏳ Planned, 3–29 Dec |
| 📱 Real app (Flutter) and web console (React) | ⏳ Not started (design only) |

---

## 3. Frontend (design)

**Tool:** Figma · **File:** figma.com/design/Bk4Eo0ihleGm1NJetLeokO

| Flow | Screens |
|---|---|
| 👩‍⚕️ **Paravet app** | 01 Login → Today → Animals → Animal detail → Vaccinate → Review → **Swipe to confirm** → Saved offline → Records, plus Herd batch vaccination, Lost tag / Link new tag, Sold / Dead, Sick reports, Outbreak alerts, Profile |
| 👨‍🌾 **Farmer app** | 12 My animals → Daily check-in → Report sick → Vaccination proof → SMS proof → Farmer profile (P2) |
| 📝 **Registration** | R0 Choose role → R1 Vet/Paravet → R2 Farmer → R3 Submitted → R4 Admin access |
| 🧑‍💼 **Admin console** (desktop) | Dashboard · Approvals · Users · Vaccine schedules & alerts · Records & sync |
| 🇮🇳 **ಕನ್ನಡ** | Kannada versions of Login, Today, Farmer home, Create account, Admin dashboard |

- **Links:** 164 prototype links, so you can tap through it with ▶ Present.
- **Colours:** pasture green and lime. Red means overdue, amber means due, green means done.
- **Extras:** an EN | ಕನ್ನಡ toggle and Sign out on both profiles.
- **Planned real build:**
  - Flutter app, with SQLite for offline storage.
  - React admin console.
  - Google ML Kit to scan ear tags.

---

## 4. Backend (Task 1)

### 🧱 Stack
| Tool | Version | Job |
|---|---|---|
| Python | 3.13 | Language |
| FastAPI | 0.115.6 | Answers API requests |
| Uvicorn | 0.34.0 | Runs the server (port 8000) |
| PostgreSQL | 19 | Database (port 5432) |
| PostGIS | 3.7 | Map points and distance search |
| SQLAlchemy | 2.0.36 | Python ↔ SQL translator |
| psycopg | 3.2.3 | DB driver |
| GeoAlchemy2 | 0.16.0 | Map types in SQLAlchemy |
| python-dotenv | 1.0.1 | Reads `.env` |
| pytest + httpx | 8.3.4 / 0.28.1 | Tests |

### 📁 Folder: `PashuSethu\pashusetu-backend\`
```
schema.sql          12 tables, keys, rules, indexes, 4 vaccines
demo_data.sql       2 villages, 2 admins, 2 farmers, 1 paravet, 3 animals
setup_db.py         builds the database (safe to re-run)
app/database.py     connection + one session per request
app/models.py       the 12 tables as Python classes
app/main.py         the 5 APIs
tests/              26 automatic tests
TESTING.md          test criteria + manual checks
start_server.bat    one-click start
.env                password (NOT on GitHub)
.env.example        template for .env
```

### 🗄️ The 12 tables
| Layer | Tables |
|---|---|
| 👥 People | `admins`, `farmers`, `paravets` |
| 🏡 Places | `villages` (with a PostGIS point) |
| 🐄 Animals | `animals` (super key 🔑🔑 = animal_id + farmer_id) |
| 💉 Medicine | `vaccines`, `vaccinations`, `health_reports`, `treatments` |
| 🤝 Care | `paravet_care` (which paravet looks after which cow) |
| 🚨 Alerts | `outbreak_alerts` |
| 📓 Diary | `audit_log` (what each admin did) |

**Key rules:**
- 🔑🔑 **Super key:** 4 tables link to the pair (animal, farmer), so a record can't name the wrong farmer.
- 🔁 **ON UPDATE CASCADE:** a sold cow's records follow the new owner.
- ✅ **CHECKs:** urgency, status, cadre, and radius > 0.
- 🗺️ **GIST index:** fast "villages within X km" searches.

### 🌐 APIs (all GET)
| API | Shows |
|---|---|
| `/health` | PostgreSQL and PostGIS versions |
| `/tables` | Row count of all 12 tables |
| `/farmers/{farmer_id}/animals` | One farmer's animals |
| `/animals/{animal_id}/history` | One cow's vaccinations and treatments, plus the paravet |
| `/vaccinations/due?days=30` | Doses due soon or overdue, with a message when none are due |

---

## 5. How to run

**First time only:**
```bat
cd PashuSethu\pashusetu-backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env        &:: then put your PostgreSQL password in .env
.venv\Scripts\python setup_db.py
```
> If the password has symbols, encode them: `!`→`%21` `@`→`%40` `#`→`%23` `$`→`%24`

**Every time:** double-click **`start_server.bat`**. The test page opens at **http://127.0.0.1:8000/docs**.

**Run the tests:**
```bat
.venv\Scripts\python -m pytest -v
```
Expected result: **26 passed**.

---

## 6. Problems we hit and fixes
| Problem | Fix |
|---|---|
| winget download blocked (403) | Installed PostgreSQL from the browser download |
| PostGIS for pg17 didn't fit | Used the **pg19** PostGIS bundle |
| "SSL is required" (PEM agent) | Skipped PEM; it's optional. The app connects without SSL on the same laptop |
| Password with `!@#$` broke the URL | URL-encoded it in `.env` |
| `/vaccinations/due?days=1` showed nothing | That was correct, so the API now explains it ("Next dose is due on …") |

---

## 7. 🔐 Security
- The password is only in `.env`, and `.gitignore` keeps it off GitHub.
- Never push `.env`. Use `.env.example` to share the format.
