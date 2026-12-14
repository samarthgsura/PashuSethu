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
CREATE INDEX IF NOT EXISTS treatments_cow_idx      ON treatments (animal_id, farmer_id);

-- ---------- Starter data: the vaccine menu ----------
INSERT INTO vaccines (disease, repeat_months) VALUES
    ('FMD', 6), ('LSD', 12), ('HS', 12), ('BQ', 12)
ON CONFLICT (disease) DO NOTHING;
