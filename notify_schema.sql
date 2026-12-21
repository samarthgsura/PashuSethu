-- Vaccine reminders. They live in their own schema ("notify"), so the project tables stay as they are.
-- Safe to run more than once.

CREATE SCHEMA IF NOT EXISTS notify;

-- Who asked for SMS reminders. No row = no SMS. Only a logged-in person can switch it on,
-- so their phone number has already been proven with an OTP.
CREATE TABLE IF NOT EXISTS notify.settings (
    role        VARCHAR(10) NOT NULL CHECK (role IN ('farmer','paravet')),
    user_id     INT         NOT NULL,
    sms         BOOLEAN     NOT NULL,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (role, user_id)
);

-- One row per reminder SMS. It is written BEFORE sending, so a crash can never cause a second SMS.
CREATE TABLE IF NOT EXISTS notify.messages (
    message_id  SERIAL      PRIMARY KEY,
    role        VARCHAR(10) NOT NULL,
    user_id     INT         NOT NULL,
    status      VARCHAR(10) NOT NULL DEFAULT 'sending' CHECK (status IN ('sending','sent','failed')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS messages_time_idx ON notify.messages (created_at);

-- What each SMS was about. The key stops a second reminder for the same dose and stage.
CREATE TABLE IF NOT EXISTS notify.items (
    role            VARCHAR(10) NOT NULL,
    user_id         INT         NOT NULL,
    vaccination_id  INT         NOT NULL REFERENCES public.vaccinations ON DELETE CASCADE,
    stage           VARCHAR(10) NOT NULL CHECK (stage IN ('soon','now','overdue')),
    message_id      INT         NOT NULL REFERENCES notify.messages ON DELETE CASCADE,
    PRIMARY KEY (role, user_id, vaccination_id, stage)
);
CREATE INDEX IF NOT EXISTS items_message_idx ON notify.items (message_id);

-- The newest dose of each vaccine for each living, unsold animal. An older dose no longer needs a reminder.
CREATE OR REPLACE VIEW notify.newest_dose AS
SELECT DISTINCT ON (v.animal_id, v.vaccine_id)
       v.vaccination_id, v.animal_id, v.farmer_id, a.species, a.ear_tag, c.disease, v.given_on, v.next_due
FROM public.vaccinations v
JOIN public.animals  a USING (animal_id, farmer_id)
JOIN public.vaccines c USING (vaccine_id)
WHERE a.status = 'active'
ORDER BY v.animal_id, v.vaccine_id, v.given_on DESC, v.vaccination_id DESC;

-- Animals that suddenly give less milk: the newest entry (today or yesterday, Indian time) is at least 30% below the
-- average of the 7 days before it. Fewer than 3 earlier entries, or under 1 litre a day, is too little to judge.
-- It reads the last 9 days once, instead of looking up every animal separately.
CREATE OR REPLACE VIEW notify.milk_drop WITH (security_invoker = true) AS
SELECT d.animal_id, d.farmer_id, d.newest AS check_date, d.litres, round(d.usual, 1) AS usual,
       round(100 * (1 - d.litres / d.usual))::int AS percent
FROM (SELECT animal_id, farmer_id, newest, max(milk_total_litres) FILTER (WHERE check_date = newest) AS litres,
             avg(milk_total_litres) FILTER (WHERE check_date BETWEEN newest - 7 AND newest - 1) AS usual,
             count(*) FILTER (WHERE check_date BETWEEN newest - 7 AND newest - 1) AS days
      FROM (SELECT *, max(check_date) OVER (PARTITION BY animal_id) AS newest FROM public.daily_checkins
            WHERE check_date >= (now() AT TIME ZONE 'Asia/Kolkata')::date - 8) recent
      WHERE newest >= (now() AT TIME ZONE 'Asia/Kolkata')::date - 1
      GROUP BY animal_id, farmer_id, newest) d
JOIN public.animals a USING (animal_id, farmer_id)
WHERE a.status = 'active' AND d.days >= 3 AND d.usual >= 1 AND d.litres <= 0.7 * d.usual;

-- Outbreak SMS. They share notify.messages (and so the daily and monthly caps) with the reminders.
ALTER TABLE notify.messages ADD COLUMN IF NOT EXISTS kind VARCHAR(10) NOT NULL DEFAULT 'reminder';
ALTER TABLE notify.messages DROP CONSTRAINT IF EXISTS messages_kind;
ALTER TABLE notify.messages ADD CONSTRAINT messages_kind CHECK (kind IN ('reminder', 'outbreak'));

-- Who got an SMS about which alert. The key means one SMS per person per alert, however often the admin presses Send.
CREATE TABLE IF NOT EXISTS notify.outbreak_sms (
    alert_id    INT         NOT NULL REFERENCES public.outbreak_alerts ON DELETE CASCADE,
    role        VARCHAR(10) NOT NULL CHECK (role IN ('farmer','paravet')),
    user_id     INT         NOT NULL,
    message_id  INT         NOT NULL REFERENCES notify.messages ON DELETE CASCADE,
    PRIMARY KEY (alert_id, role, user_id)
);
CREATE INDEX IF NOT EXISTS outbreak_sms_message_idx ON notify.outbreak_sms (message_id);
