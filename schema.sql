-- PashuSetu (B13) database: 12 tables, PostgreSQL 17 + PostGIS
-- Safe to run more than once: every object uses IF NOT EXISTS.

CREATE EXTENSION IF NOT EXISTS postgis;

-- ---------- Layer 1: the map ----------
CREATE TABLE IF NOT EXISTS villages (
    village_id  SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    location    GEOGRAPHY(POINT, 4326)               -- PostGIS: lat/long spot
);

-- ---------- Layer 2: the people (three separate ID cards) ----------
CREATE TABLE IF NOT EXISTS admins (
    admin_id      SERIAL PRIMARY KEY,
    name          VARCHAR(100) NOT NULL,
    email         VARCHAR(100) NOT NULL UNIQUE,        -- console login
    phone         VARCHAR(15)  UNIQUE,
    password_hash VARCHAR(100) NOT NULL,               -- bcrypt hash, never plain text
    created_at    TIMESTAMP    NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit_log (
    log_id      SERIAL PRIMARY KEY,
    admin_id    INT NOT NULL REFERENCES admins (admin_id),
    action      VARCHAR(30) NOT NULL
                CHECK (action IN ('approve','reject','assign','edit','delete','alert')),
    table_name  VARCHAR(30),
    record_id   VARCHAR(40),                           -- e.g. '12' or '12-5-8'
    created_at  TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS farmers (
    farmer_id   SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    phone       VARCHAR(15)  NOT NULL UNIQUE,          -- OTP login in app
    village_id  INT REFERENCES villages (village_id)
);

CREATE TABLE IF NOT EXISTS paravets (
    paravet_id  SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    phone       VARCHAR(15)  NOT NULL UNIQUE,          -- OTP login in app
    cadre       VARCHAR(10)  NOT NULL DEFAULT 'paravet' CHECK (cadre IN ('paravet','vet')),
    village_id  INT REFERENCES villages (village_id),
    status      VARCHAR(10)  NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','active','blocked')),
    approved_by INT REFERENCES admins (admin_id)
);

-- ---------- Layer 3: the cows ----------
CREATE TABLE IF NOT EXISTS animals (
    animal_id   SERIAL PRIMARY KEY,
    farmer_id   INT NOT NULL REFERENCES farmers (farmer_id),
    ear_tag     VARCHAR(20) UNIQUE,
    species     VARCHAR(20),
    status      VARCHAR(10) NOT NULL DEFAULT 'active' CHECK (status IN ('active','sold','dead')),
    CONSTRAINT animals_super_key UNIQUE (animal_id, farmer_id)   -- the super key
);

-- ---------- Layer 4: the vaccine menu ----------
CREATE TABLE IF NOT EXISTS vaccines (
    vaccine_id    SERIAL PRIMARY KEY,
    disease       VARCHAR(30) NOT NULL UNIQUE,          -- FMD, LSD, HS, BQ
    repeat_months INT NOT NULL CHECK (repeat_months > 0)
);

-- ---------- Layer 5: the cow's diary (all use the super key) ----------
CREATE TABLE IF NOT EXISTS vaccinations (
    vaccination_id SERIAL PRIMARY KEY,
    animal_id   INT  NOT NULL,
    farmer_id   INT  NOT NULL,
    vaccine_id  INT  NOT NULL REFERENCES vaccines (vaccine_id),
    paravet_id  INT  NOT NULL REFERENCES paravets (paravet_id),
    given_on    DATE NOT NULL,
    next_due    DATE,                                   -- given_on + repeat_months (set by API)
    FOREIGN KEY (animal_id, farmer_id)
        REFERENCES animals (animal_id, farmer_id) ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS health_reports (
    report_id   SERIAL PRIMARY KEY,
    animal_id   INT NOT NULL,
    farmer_id   INT NOT NULL,
    symptoms    VARCHAR(200),
    urgency     VARCHAR(10) NOT NULL DEFAULT 'can_wait' CHECK (urgency IN ('urgent','can_wait')),
    created_at  TIMESTAMP NOT NULL DEFAULT now(),
    FOREIGN KEY (animal_id, farmer_id)
        REFERENCES animals (animal_id, farmer_id) ON UPDATE CASCADE
);

-- One row per animal per day. Saving the same day again corrects the row.
CREATE TABLE IF NOT EXISTS daily_checkins (
    checkin_id        SERIAL PRIMARY KEY,
    farmer_id         INT  NOT NULL,
    animal_id         INT  NOT NULL,
    check_date        DATE NOT NULL,
    milk_total_litres DECIMAL(5,2) NOT NULL CHECK (milk_total_litres BETWEEN 0 AND 100),
    eating            BOOLEAN,          -- empty = not asked
    fever             BOOLEAN,
    UNIQUE (animal_id, check_date),
    FOREIGN KEY (animal_id, farmer_id)
        REFERENCES animals (animal_id, farmer_id) ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS treatments (
    treatment_id SERIAL PRIMARY KEY,
    animal_id    INT  NOT NULL,
    farmer_id    INT  NOT NULL,
    paravet_id   INT  NOT NULL REFERENCES paravets (paravet_id),
    report_id    INT  REFERENCES health_reports (report_id),   -- API checks same cow
    treated_on   DATE NOT NULL,
    medicine     VARCHAR(100),
    FOREIGN KEY (animal_id, farmer_id)
        REFERENCES animals (animal_id, farmer_id) ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS paravet_care (
    animal_id   INT  NOT NULL,
    farmer_id   INT  NOT NULL,
    paravet_id  INT  NOT NULL REFERENCES paravets (paravet_id),
    assigned_by INT  NOT NULL REFERENCES admins (admin_id),
    assigned_on DATE NOT NULL DEFAULT CURRENT_DATE,
    PRIMARY KEY (animal_id, farmer_id, paravet_id),
    FOREIGN KEY (animal_id, farmer_id)
        REFERENCES animals (animal_id, farmer_id) ON UPDATE CASCADE
);

-- ---------- Layer 6: the boss stuff ----------
CREATE TABLE IF NOT EXISTS outbreak_alerts (
    alert_id    SERIAL PRIMARY KEY,
    disease     VARCHAR(30) NOT NULL,
    village_id  INT NOT NULL REFERENCES villages (village_id),
    radius_km   INT NOT NULL DEFAULT 10 CHECK (radius_km > 0),
    created_by  INT NOT NULL REFERENCES admins (admin_id),
    created_at  TIMESTAMP NOT NULL DEFAULT now()
);

-- ---------- Indexes for the common lookups ----------
CREATE INDEX IF NOT EXISTS villages_location_gix   ON villages USING GIST (location);
CREATE INDEX IF NOT EXISTS animals_farmer_idx      ON animals (farmer_id);
CREATE INDEX IF NOT EXISTS vaccinations_cow_idx    ON vaccinations (animal_id, farmer_id);
CREATE INDEX IF NOT EXISTS vaccinations_due_idx    ON vaccinations (next_due);
CREATE INDEX IF NOT EXISTS health_reports_cow_idx  ON health_reports (animal_id, farmer_id);
CREATE INDEX IF NOT EXISTS daily_checkins_day_idx  ON daily_checkins (check_date);
CREATE INDEX IF NOT EXISTS treatments_cow_idx      ON treatments (animal_id, farmer_id);

-- ---------- Added later: these lines also update a database that already has the tables ----------
ALTER TABLE farmers  ADD COLUMN IF NOT EXISTS language VARCHAR(2) CHECK (language IN ('en','kn'));   -- empty = never chosen
ALTER TABLE paravets ADD COLUMN IF NOT EXISTS language VARCHAR(2) CHECK (language IN ('en','kn'));
-- The sound itself is kept here, not in a folder, so Row Level Security and the encrypted backup cover it too.
ALTER TABLE health_reports ADD COLUMN IF NOT EXISTS voice_note BYTEA;
ALTER TABLE health_reports ADD COLUMN IF NOT EXISTS voice_type VARCHAR(20);
ALTER TABLE health_reports DROP CONSTRAINT IF EXISTS voice_note_rules;
ALTER TABLE health_reports ADD CONSTRAINT voice_note_rules CHECK (
    (voice_note IS NULL) = (voice_type IS NULL) AND octet_length(voice_note) BETWEEN 1 AND 500000
    AND voice_type IN ('audio/webm','audio/ogg','audio/mp4'));
-- One photo of the sick animal, and what the app's photo AI thought of it. The AI result is a hint for the paravet,
-- never a diagnosis, and it always belongs to the photo it was made from: a new photo or no photo removes it.
ALTER TABLE health_reports ADD COLUMN IF NOT EXISTS photo BYTEA;
ALTER TABLE health_reports ADD COLUMN IF NOT EXISTS photo_type VARCHAR(20);
ALTER TABLE health_reports ADD COLUMN IF NOT EXISTS ai_finding VARCHAR(30);
ALTER TABLE health_reports ADD COLUMN IF NOT EXISTS ai_confidence DECIMAL(4,3);
ALTER TABLE health_reports DROP CONSTRAINT IF EXISTS photo_rules;
ALTER TABLE health_reports ADD CONSTRAINT photo_rules CHECK (
    (photo IS NULL) = (photo_type IS NULL) AND octet_length(photo) BETWEEN 1 AND 1000000 AND photo_type = 'image/jpeg');
ALTER TABLE health_reports DROP CONSTRAINT IF EXISTS ai_rules;
ALTER TABLE health_reports ADD CONSTRAINT ai_rules CHECK (
    (ai_finding IS NULL) = (ai_confidence IS NULL) AND (ai_finding IS NULL OR photo IS NOT NULL)
    AND ai_finding IN ('possible_lsd','possible_fmd','looks_healthy','unclear') AND ai_confidence BETWEEN 0 AND 1);
-- What the paravet sees in the field (all optional): the animal's name, sex and birth date, and each dose's batch and amount.
ALTER TABLE animals ADD COLUMN IF NOT EXISTS name VARCHAR(40);
ALTER TABLE animals ADD COLUMN IF NOT EXISTS sex VARCHAR(6);
ALTER TABLE animals ADD COLUMN IF NOT EXISTS born_on DATE;
ALTER TABLE animals DROP CONSTRAINT IF EXISTS animal_details;
ALTER TABLE animals ADD CONSTRAINT animal_details CHECK (sex IN ('female','male') AND born_on >= DATE '1990-01-01');
ALTER TABLE vaccinations ADD COLUMN IF NOT EXISTS batch VARCHAR(30);
ALTER TABLE vaccinations ADD COLUMN IF NOT EXISTS dose_ml DECIMAL(5,2);
ALTER TABLE vaccinations DROP CONSTRAINT IF EXISTS dose_details;
ALTER TABLE vaccinations ADD CONSTRAINT dose_details CHECK (dose_ml > 0 AND dose_ml <= 100 AND length(trim(batch)) >= 1);
-- Animal check: an animal a farmer adds is "not checked yet" until a paravet who looks after it scans the tag on its ear.
-- Unchecked animals are left out of vaccine coverage and get no vaccination proof.
ALTER TABLE animals ADD COLUMN IF NOT EXISTS checked_at TIMESTAMPTZ;
ALTER TABLE animals ADD COLUMN IF NOT EXISTS checked_by INT REFERENCES paravets (paravet_id);
ALTER TABLE animals DROP CONSTRAINT IF EXISTS animal_check;
ALTER TABLE animals ADD CONSTRAINT animal_check CHECK (
    (checked_at IS NULL) = (checked_by IS NULL) AND (checked_at IS NULL OR ear_tag IS NOT NULL));
-- Also for anyone writing SQL by hand: a new animal starts unchecked, only an active paravet in its care can check it,
-- and a check can't be undone.
CREATE OR REPLACE FUNCTION animal_check_rules() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.checked_at IS NOT NULL OR NEW.checked_by IS NOT NULL THEN
            RAISE EXCEPTION 'A new animal starts unchecked.' USING ERRCODE = 'check_violation', CONSTRAINT = 'animal_check';
        END IF;
    ELSIF (NEW.checked_at, NEW.checked_by) IS DISTINCT FROM (OLD.checked_at, OLD.checked_by) THEN
        IF OLD.checked_at IS NOT NULL THEN
            RAISE EXCEPTION 'A check can''t be undone or changed.' USING ERRCODE = 'check_violation', CONSTRAINT = 'animal_check';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM paravet_care c JOIN paravets p USING (paravet_id)
                       WHERE c.animal_id = NEW.animal_id AND c.farmer_id = NEW.farmer_id
                         AND c.paravet_id = NEW.checked_by AND p.status = 'active') THEN
            RAISE EXCEPTION 'Only a paravet who looks after this animal can check it.' USING ERRCODE = 'check_violation', CONSTRAINT = 'animal_check';
        END IF;
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS animal_check_rules ON animals;
CREATE TRIGGER animal_check_rules BEFORE INSERT OR UPDATE ON animals FOR EACH ROW EXECUTE FUNCTION animal_check_rules();
-- How a paravet got an animal: an admin chose, the farmer's village has this paravet, or the paravet scanned the farmer's QR.
ALTER TABLE paravet_care ALTER COLUMN assigned_by DROP NOT NULL;
ALTER TABLE paravet_care ADD COLUMN IF NOT EXISTS assigned_how VARCHAR(10) NOT NULL DEFAULT 'admin';
ALTER TABLE paravet_care DROP CONSTRAINT IF EXISTS care_how;
ALTER TABLE paravet_care ADD CONSTRAINT care_how CHECK (
    assigned_how IN ('admin','village','qr') AND (assigned_how = 'admin') = (assigned_by IS NOT NULL));

-- ---------- Starter data: the vaccine menu ----------
INSERT INTO vaccines (disease, repeat_months) VALUES
    ('FMD', 6), ('LSD', 12), ('HS', 12), ('BQ', 12)
ON CONFLICT (disease) DO NOTHING;
