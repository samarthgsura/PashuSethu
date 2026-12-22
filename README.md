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

## 2. Project status (16 Dec 2026)

| Part | Status |
|---|---|
| 🎨 **Frontend:** Figma prototype | ✅ Done (clickable) |
| 🗄️ **Database design:** 13 tables | ✅ Done |
| ⚙️ **Backend Task 1:** FastAPI + PostgreSQL | ✅ Done, tests pass |
| 🔐 **Login:** OTP; admin password + authenticator app; paravet approval; locked audit log | ✅ Works on the laptop. Real SMS needs a TextBee key |
| 📡 **APIs:** animals, vaccinations, sick reports, treatments, reminders, offline sync, outbreak alerts, admin dashboard, daily milk | ✅ Work on the laptop |
| 🌐 New version online, SMS for outbreak alerts | ⏳ Not started |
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
| FastAPI | 0.168.1 | Answers API requests |
| Uvicorn | 0.34.0 | Runs the server (port 8000) |
| PostgreSQL | 19 | Database (port 5432) |
| PostGIS | 3.7 | Map points and distance search |
| SQLAlchemy | 2.0.36 | Python ↔ SQL translator |
| psycopg | 3.2.3 | DB driver |
| GeoAlchemy2 | 0.16.0 | Map types in SQLAlchemy |
| python-dotenv | 1.2.4 | Reads `.env` |
| argon2-cffi | 25.1.0 | Hashes admin passwords (Argon2id) |
| pytest + httpx | 8.3.4 / 0.28.1 | Tests |

### 📁 Folder: `PashuSethu\pashusetu-backend\`
```
schema.sql          13 tables, keys, rules, indexes, 4 vaccines
demo_data.sql       2 villages, 2 admins, 2 farmers, 1 paravet, 3 animals
setup_db.py         builds the database (safe to re-run)
app/database.py     connection + one session per request
app/models.py       the 13 tables as Python classes
app/main.py         the 5 data APIs and the safety rules
app/routers/auth.py login APIs (OTP, admin password + authenticator code)
app/routers/admin.py approve paravets, read and check the audit log
app/audit.py        writes the audit log
app/security.py     sessions, hashing, rate limits, who-is-asking
app/sms.py          sends SMS through TextBee
app/static/         the admin website. kn.js holds its Kannada texts: edit the right-hand side to correct one
geo_schema.sql      outbreak alert rules and indexes
access_schema.sql   the app's limited database account, time limits and Row Level Security
app/routers/outbreaks.py  villages and outbreak alerts (PostGIS)
app/static/barcode.js   our own Code 128 reader for ear tags (no library)
app/static/scan.js  the camera window. Pictures never leave the device
app/routers/language.py   English or Kannada, kept with the account
app/routers/milk.py  daily milk entry and milk drop warnings
app/routers/dashboard.py  numbers for the admin dashboard
app/routers/monitor.py    database health page for admins
postgis_demo.bat    double-click: distances, index speed, Row Level Security, SQL injection
backup.bat          double-click: encrypted backup, then a test restore
lock_database.bat   run as administrator: only this laptop can connect, over TLS
auth_schema.sql     4 login tables, kept apart in the "auth" schema
audit_schema.sql    makes the audit log append-only and tamper-evident
sync_schema.sql     offline sync tables, kept apart in the "sync" schema
app/devices.py      checks that a request really comes from a registered phone
app/routers/sync.py offline sync APIs (push and pull)
app/access.py       which rows each person may see
notify_schema.sql   reminder tables, kept apart in the "notify" schema
app/reminders.py    who needs a reminder, the SMS text, and sending it once
send_reminders.py   sends reminders from a daily schedule
app/records.py      the rules for saving a record, shared by the app APIs and offline sync
app/routers/livestock.py  animal, vaccination and paravet APIs
app/routers/health.py     sick report, voice note, photo and treatment APIs
sync_demo.bat       double-click: shows offline sync with a pretend phone
set_admin_password.bat  double-click: sets an admin password, or resets a lost authenticator
tests/              370 automatic tests
TESTING.md          test criteria + manual checks
start_server.bat    one-click start
.env                password (NOT on GitHub)
.env.example        template for .env
```

### 🗄️ The 13 tables
| Layer | Tables |
|---|---|
| 👥 People | `admins`, `farmers`, `paravets` |
| 🏡 Places | `villages` (with a PostGIS point) |
| 🐄 Animals | `animals` (super key 🔑🔑 = animal_id + farmer_id) |
| 💉 Medicine | `vaccines`, `vaccinations`, `health_reports`, `treatments`, `daily_checkins` (milk each day) |
| 🤝 Care | `paravet_care` (which paravet looks after which cow) |
| 🚨 Alerts | `outbreak_alerts` |
| 📓 Diary | `audit_log` (what each admin did) |

**Voice notes** are kept in `health_reports` (up to 500 KB, about 30 seconds), so the same privacy rules and the same backup cover them. Recording needs `https://` or `127.0.0.1`.

**Who gets a new animal.** It goes at once to an active paravet of the farmer's village (`auth.find_paravets`). With no paravet there, the farmer shows a QR code in the app and the paravet scans it, even with both phones offline. The code is signed by the farmer's phone; the server checks the signature, the owner and the age (7 days) when the paravet's phone syncs (`animal.share`, `app/share.py`). An admin can still assign or remove a paravet.

**Animal check.** An animal a farmer adds (`POST /animals`) is "Not checked yet". A paravet who looks after it stands at the animal and scans its ear tag (`POST /animals/{id}/check`, or the sync operation `animal.check` when offline). An untagged animal gets the scanned tag; a tagged one must match. Until then the animal is left out of vaccine coverage and the app gives no vaccination proof. The admin site lists these animals under **Waiting for check** in the Animals tab, with a Paravets button to send someone. The database keeps the rules too: a new animal can't start checked, only an active paravet in its care can check it, and a check can't be undone.

**Outbreak SMS.** Raising an outbreak alert also sends one SMS to each farmer and paravet inside the circle who switched "SMS alerts" on in the app (nearest first, 10 at a time; **Send SMS** on the alert sends the rest). English fits in one SMS, Kannada in two. Nobody gets a second SMS for the same alert, and outbreaks and reminders together stay under 40 SMS a day, so login codes always get through.

**Photos and the photo AI.** A farmer can add one photo to a sick report (`PUT /sick-reports/{id}/photo`, JPEG or PNG, up to 1 MB).
The server saves it again as a plain JPEG of at most 1600 pixels: hidden data such as the farm's GPS position and the phone's
name is dropped, and broken files, scripts dressed as pictures and "pixel bombs" are refused. The phone app's photo AI runs on
the phone, without internet, and its result is sent with the photo (`ai_finding`: `possible_lsd`, `possible_fmd`, `looks_healthy`
or `unclear`, and `ai_confidence` from 0 to 1). It is shown to the paravet and the admin as **a hint, not a diagnosis**. The result
always belongs to its photo: a new photo or a deleted photo removes it, and the database refuses a result without a photo.

**Kannada:** the page texts were translated once with Google Translate and saved in `kn.js`. The page never talks to Google. Symptoms are saved in English and shown in each person's language.

**Key rules:**
- 🔑🔑 **Super key:** 5 tables link to the pair (animal, farmer), so a record can't name the wrong farmer.
- 🔁 **ON UPDATE CASCADE:** a sold cow's records follow the new owner.
- ✅ **CHECKs:** urgency, status, cadre, and radius > 0.
- 🗺️ **GIST index:** fast "villages within X km" searches.

### 🌐 Data APIs (all GET, login needed except `/health`)
| API | Shows |
|---|---|
| `/health` | PostgreSQL and PostGIS versions |
| `/tables` | Row count of all 13 tables |
| `/farmers/{farmer_id}/animals` | One farmer's animals |
| `/animals/{animal_id}/history` | One cow's vaccinations and treatments, plus the paravet |
| `/vaccinations/due?days=30` | Doses due soon or overdue, with a message when none are due |

---

### 🐄 Animal, vaccination and paravet APIs

| API | Who | What it does |
|---|---|---|
| `GET /animals` | All | List and search. Farmers get their own, paravets the ones in their care |
| `POST /animals` | Farmer | Adds their own animal |
| `GET /animals/{id}` | All | One animal, and the paravets who look after it |
| `PATCH /animals/{id}` | Farmer, paravet | Marks it sold or dead. Paravets can also link an ear tag |
| `GET /vaccines` | All | The vaccine menu |
| `GET /vaccinations` | All | Doses given |
| `POST /vaccinations` | Paravet | Records a dose. The server sets the next due date |
| `DELETE /vaccinations/{id}` | Paravet | Undoes their own wrong entry |
| `GET /paravets/me` | Paravet | Own profile and numbers |
| `POST /admin/paravets/{id}/animals` | Admin | Puts an animal in a paravet's care (in the audit log) |
| `DELETE /admin/paravets/{id}/animals/{animal_id}` | Admin | Takes it out of their care (in the audit log) |

### 🩺 Sick report and treatment APIs

| API | Who | What it does |
|---|---|---|
| `POST /sick-reports` | Farmer | Reports their own sick animal, urgent or can wait |
| `GET /sick-reports` | All | Open ones first, then urgent, then the longest waiting |
| `GET /sick-reports/{id}` | All | One report and its treatments |
| `DELETE /sick-reports/{id}` | Farmer | Undoes their own report, if it was not treated yet |
| `POST /treatments` | Paravet | Records a treatment. With a `report_id` it closes that report |
| `GET /treatments` | All | Treatments given |
| `DELETE /treatments/{id}` | Paravet | Undoes their own wrong entry. The report opens again |

All of these and offline sync save through the same rules in `app/records.py`.

### 🔔 Vaccine reminders

| API | Who | What it does |
|---|---|---|
| `GET /reminders` | Farmer, paravet | Vaccines due in 7 days or overdue |
| `PUT /reminders/settings` | Farmer, paravet | Switches own SMS reminders on or off. **Off until the person asks** |
| `GET /admin/reminders` | Admin | Shows who would get an SMS, and the text. Sends nothing |
| `POST /admin/reminders/send` | Admin | Sends up to 10 at a time (in the audit log) |

- At most 3 SMS per dose: 7 to 2 days before, the day before or the day itself, and once when overdue.
- All of a person's animals go in one SMS. A newer dose cancels the old reminder.
- At most 30 reminder SMS in 24 hours and 200 in 30 days, because TextBee's free plan is small and OTPs need it too.
- **Nothing is sent by itself yet.** To send every day, let Windows Task Scheduler run
  `.venv\Scripts\python send_reminders.py --send` at 9 in the morning. The laptop must be on.

### 🗺️ Villages and outbreak alerts (PostGIS)

| API | Who | What it does |
|---|---|---|
| `GET /villages` | Everyone logged in | Villages by first letters, or the nearest to a `lat` and `lon` |
| `POST /admin/villages` | Admin | Puts a village on the map |
| `GET`, `PUT /me/village` | Farmer, paravet | Your own village. Without one, a farmer gets no alerts |
| `GET /admin/outbreaks/preview` | Admin | Who is inside a circle of 1 to 100 km. Saves nothing |
| `POST /admin/outbreaks` | Admin | Raises an alert (in the audit log). One open alert per disease and village |
| `POST /admin/outbreaks/{id}/close` | Admin | Ends it, with a reason. It stays as history |
| `GET /outbreaks` | Everyone logged in | Alerts that reach you. Paravets also get the ones near animals in their care |
| `GET /outbreaks/map` | Everyone logged in | The same alerts as circles (GeoJSON), for a map |
| `GET /admin/database` | Admin | Size, connections, safety settings, and what needs attention |

Alerts show on the page after login. **No SMS is sent for them.** Distances are from village to village.

**Database safety**

| Asked for | State |
|---|---|
| Parameterized queries | ✅ Input is always sent as values |
| Role-based access | ✅ In the API, and again as database rights |
| Row Level Security | ✅ On 5 tables: animals, vaccinations, treatments, health_reports, paravet_care. The app logs in as `pashusetu_app`, because a superuser skips these rules |
| Query limits | ✅ 10 s per query, 5 s waiting for a lock, at most 100 km and 200 rows per page |
| Backup encryption | ✅ `backup.bat`, AES-256-GCM. Keep a copy of `BACKUP_KEY` away from the laptop |
| TLS and network isolation | 🟡 `lock_database.bat` does it on the laptop. To another computer the app always asks for TLS |
| Patching | 🟡 By hand: `GET /admin/database` shows the version. Compare it with postgresql.org |
| Disk encryption | 🟡 A Windows setting, not part of this code |

**Scalability** (measured on a laptop with 30,000 villages and 400,000 animals, all made up)

| Asked for | State |
|---|---|
| GiST index | ✅ On `villages.location`. `postgis_demo.bat` measures it |
| Query optimisation | ✅ Finding who is within 10 km: 6 ms. Alerts for a paravet: from about 1 s to 14 ms, by finding their villages only once |
| Resource management | ✅ At most 20 connections, and the limits above |
| Caching | ✅ The village list is kept for 1 minute |
| Geometry simplification | ✅ Alert circles have 33 points and 4 decimals. Villages are single points, so there is nothing to simplify |
| Monitoring | 🟡 `GET /admin/database`. It sends no warnings by itself |
| PgBouncer | ❌ Not needed with one server: the app has its own pool. Useful with many servers |
| Read replicas | ❌ Needs a second server |
| Table partitioning | ❌ Too early. Our tables are small, and it would force the date into our keys, including the super key links |

### 🖥️ The admin website

**Farmers and paravets use the phone app. Only admins use the website.**

Open `http://127.0.0.1:8000/admin`. The old address `/login` goes there too.

| Tab | Can do |
|---|---|
| Dashboard | Totals, what needs attention, vaccine coverage, doses and sick reports of the last 8 weeks, villages that need help |
| People | Approve or reject new paravets (a rejection needs a reason), block a paravet, approve again |
| Animals | Find by ear tag (typed, or scanned with the laptop camera), animals without a paravet, put an animal in a paravet's care, milk chart, history |
| Sick | Open sick reports with the farmer's phone number, the photo and what the photo AI thought, voice notes, milk drop warnings |
| Alerts | Outbreak alerts (who is inside, raise, close with a reason), send vaccine reminder SMS, add villages |
| Records | Database health and the audit log, with its seal check |

- A farmer or paravet who opens the site is logged out and told to use the app.
- The camera may be used (ear tags); the microphone may not. Nothing an admin types is shown as page code.
- It needs a connection. The offline sync APIs, the alert map (GeoJSON) and the list of linked phones have no screen.
- Files: `app/static/admin.html`, `admin.css` and `admin.js`, plus `kn.js` (Kannada), `barcode.js` and `scan.js` (ear tag scanner).
- The farmer and paravet screens of the old page are kept in `backup_before_admin_site` on the Desktop, as a model for the app.

### 🥛 Daily milk entry

| API | Who | What |
|---|---|---|
| `PUT /milk` | Farmer | Save the day's milk for one animal or the whole herd (up to 100). All entries are saved, or none |
| `GET /milk` | Everyone, own animals only | Entries. With `animal_id` also the average; `on` = one day |
| `GET /milk/drops` | Everyone, own animals only | Animals that suddenly give much less milk, worst first |
| `DELETE /milk/{checkin_id}` | Farmer | Remove a wrong entry |

```json
{"entries": [{"animal_id": 1, "litres": 8.5}, {"animal_id": 2, "litres": 6, "eating": false, "fever": true}]}
```

- **One row per animal per day** in `daily_checkins`. Saving the same day again corrects it, so a double tap is harmless.
- **Milk drop:** the newest entry (today or yesterday) is at least 30% below the average of the 7 days before it. It needs 3 earlier
  entries and at least 1 litre a day. It is a sign to check the animal, not a diagnosis. A vet should confirm the 30%.
- The farmer, the paravet and the admin see the warning on the page. No SMS is sent for it.
- Milk can't be saved offline yet: it is not part of the offline sync APIs.

### 📊 Admin dashboard

`GET /admin/dashboard?weeks=8` (admins only). The admin sees it first after logging in.

| Part | What it shows |
|---|---|
| `totals` | Farmers, active paravets, villages, animals by species |
| `attention` | Animals with a milk drop, overdue doses, doses due in 7 days, untreated and urgent sick reports, waiting paravets, animals without a paravet, farmers without a village, open outbreak alerts |
| `coverage` | For each vaccine: how many active animals are still protected |
| `weeks` | Doses, treatments and sick reports per week (Monday to Sunday, Indian time) |
| `villages` | The 5 villages with the most overdue doses and untreated reports |

- One query reads everything at the same moment, so the numbers always agree. It returns counts only, no names or phone numbers.
- Sold and dead animals don't count, except that an untreated sick report stays in the list, as on the sick report page.
- Coverage counts every animal for every vaccine. We don't store which species needs which vaccine yet, so goats lower the LSD number.
- Speed: a few milliseconds now. About 5 to 7 seconds with 100,000 animals, 400,000 doses and 3 million milk entries (made up, on a
  laptop). Queries stop at 10 seconds, so beyond that it needs a summary table.

### 📶 Offline sync APIs (`/v1/sync`, farmers and paravets)

| API | What it does |
|---|---|
| `POST /v1/sync/devices` | Registers a phone's public key, right after login. 3 phones at most |
| `GET /v1/sync/devices`, `DELETE /v1/sync/devices/{id}` | Lists your phones, or removes a lost one |
| `POST /v1/sync/push` | Sends up to 100 offline records. Each gets its own answer: applied, conflict or rejected |
| `GET /v1/sync/pull?cursor=0` | Brings only what changed since the last sync, a page at a time |

**Built on the server**

| Problem | What we do |
|---|---|
| Replayed, changed or cloned requests | Every request is signed by the phone's own key (Ed25519), with a time and a number that works once |
| Same record sent twice | Each record has an `op_id`. A repeat gets the first answer back |
| Two people change one cow | Version numbers. The second one gets a conflict and both copies |
| Deleted records coming back | Tombstones |
| Half-finished sync | One record = one transaction, with its own receipt |
| Wrong phone clock | The server's time is used, and the phone is told the right time |
| Too much data or too many requests | 1 MB, 100 records per push, 500 per page, GZIP, 60 requests a minute, at most 20 database connections |

**The Flutter app's job (not built yet; `sync_demo.py` shows how):** AES-256 for the phone's database, keys in Android
Keystore / Apple Keychain, and waiting longer (with a random part) after each failed try.

**Left out on purpose:** Kafka/RabbitMQ, load balancer, autoscaling, partitioning, circuit breakers. One server handled
30 phones sending 1,500 records in about 7 seconds on a laptop. **OAuth/OIDC:** we use our own OTP login with JWT, which is not OAuth.

**Known limits:** records are saved one at a time across the whole server, so this is the first thing to change for a
much bigger system. `sync.operations` grows for ever.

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
Expected result: **61 passed**.

---

### 🔐 Login
1. Put your own `AUTH_SECRET` in `.env` (the command is in `.env.example`), then run `setup_db.py` again.
2. Start the server. Admins open **http://127.0.0.1:8000/admin**; farmers and paravets log in from the app.
3. On the laptop the OTP is printed in the black server window (`SMS_MODE=console`). To send real SMS, double-click `setup_sms.bat` and paste a TextBee key.
4. Admins: double-click `set_admin_password.bat` once to choose a password. At the first login, scan the QR code with an authenticator app.

| Who | Logs in with | Can see |
|---|---|---|
| Farmer | Phone + OTP | Only their own animals |
| Paravet | Phone + OTP, after admin approval | Only animals in their care |
| Admin | Email + password + 6-digit authenticator code | Everything |

**Rules:** an OTP lasts 5 minutes and allows 3 tries; 3 SMS per number in 30 minutes; 10 password tries in 15 minutes.

**Online server (Render, `render.yaml`):**
1. The service needs `DATABASE_URL` (a Render PostgreSQL 19 database), `AUTH_SECRET` (let Render generate it), `TRUSTED_PROXY_HOPS` = 1 and `TEXTBEE_API_KEY`. Leave out `APP_ENV` and `SMS_MODE`. Type keys only in the Render dashboard.
2. At each start `setup_db.py` builds or upgrades the tables and the app's limited account. Its password is made from `AUTH_SECRET` (`app/account.py`).
3. The sample people have no phone numbers online, so no stranger can get an SMS.
4. Choose the admin password with `set_admin_password_online.bat`.

**Free plan limits:** the server sleeps after 15 quiet minutes and needs about a minute to start (the app waits and says so). The free database ends after 30 days, so keep only demo data there.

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

| Asked for | How it works here |
|---|---|
| Password hashing | Argon2id. The real password is never saved |
| Strong passwords | 12+ characters, capital, small letter, number, symbol; no names or common words |
| Rate limits | Admin login: 10 per email and 10 per IP in 15 min. Authenticator code: 5 in 15 min |
| Multi-factor login | Password, then a 6-digit authenticator code. A code works once. Its secret is stored encrypted |
| JWT validation | Signature, algorithm, issuer, purpose and expiry are checked, then the session must still exist in PostgreSQL |
| Role-based access | `allow_roles("admin")` on every `/admin` API |
| Input validation | Fixed choices and lengths; unknown fields are refused |
| SQL kept apart from input | Values go as bound parameters, never joined into the SQL text |
| Transactions | An approval and its audit entry are saved together, or neither is |
| Audit log | UPDATE, DELETE and TRUNCATE are refused. Each row holds a hash of the row before it |
| HTTPS/TLS | On a real server plain HTTP is refused, and cookies are HTTPS-only. The laptop demo uses http://127.0.0.1 |

**Chosen on purpose:** the login page says when a number has no account, because that is easier for farmers. It also
means a stranger can check if a number is registered, so each IP address gets only 10 tries in 15 minutes.

**Known limits:** the API runs as `pashusetu_app`, which can't change the audit log or switch its triggers off. Someone
with the owner's password (`postgres`) still can. A changed or missing row in the middle is then detected, but deleting
only the *newest* rows is not, so for a real launch copy the last hash somewhere else every day.
Row Level Security trusts the app to say who is asking. It protects against a forgotten filter, not against someone who
has taken over the whole server.

- The password is only in `.env`, and `.gitignore` keeps it off GitHub.
- Never push `.env`. Use `.env.example` to share the format.
