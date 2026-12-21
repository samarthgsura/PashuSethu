-- Offline sync. Its tables live in their own schema ("sync"), so the 12 project tables keep their columns.
-- Safe to run more than once.

CREATE SCHEMA IF NOT EXISTS sync;

-- A phone that may sync. We keep only its PUBLIC key; the private key never leaves the phone.
CREATE TABLE IF NOT EXISTS sync.devices (
    device_id   UUID        PRIMARY KEY,
    role        VARCHAR(10) NOT NULL CHECK (role IN ('farmer','paravet')),
    user_id     INT         NOT NULL,
    name        VARCHAR(60) NOT NULL,
    public_key  BYTEA       NOT NULL UNIQUE CHECK (octet_length(public_key) = 32),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_sync   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS devices_user_idx ON sync.devices (role, user_id);

-- Request numbers already used, so a copied request can't be sent again.
CREATE TABLE IF NOT EXISTS sync.nonces (
    device_id   UUID        NOT NULL REFERENCES sync.devices ON DELETE CASCADE,
    nonce       VARCHAR(64) NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (device_id, nonce)
);
CREATE INDEX IF NOT EXISTS nonces_expiry_idx ON sync.nonces (expires_at);

-- Every saved operation and its answer, so a repeat gets the same answer and is not saved twice.
CREATE TABLE IF NOT EXISTS sync.operations (
    role        VARCHAR(10) NOT NULL,
    user_id     INT         NOT NULL,
    op_id       UUID        NOT NULL,                  -- made by the phone
    device_id   UUID        NOT NULL,
    body_hash   CHAR(64)    NOT NULL,
    result      JSONB       NOT NULL,
    saved_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (role, user_id, op_id)
);

-- One row per record: its version, its place in the change order, and a tombstone once it is deleted.
CREATE TABLE IF NOT EXISTS sync.records (
    table_name  VARCHAR(20) NOT NULL,
    record_id   INT         NOT NULL,
    animal_id   INT         NOT NULL,
    farmer_id   INT         NOT NULL,
    version     INT         NOT NULL DEFAULT 1,
    seq         BIGINT      NOT NULL UNIQUE,
    deleted     BOOLEAN     NOT NULL DEFAULT false,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (table_name, record_id)
);
CREATE INDEX IF NOT EXISTS records_farmer_idx ON sync.records (farmer_id, seq);
CREATE INDEX IF NOT EXISTS records_animal_idx ON sync.records (animal_id, farmer_id);
CREATE SEQUENCE IF NOT EXISTS sync.change_seq;

-- Writers take this lock before they get a number, so numbers appear in the order they are committed.
-- Without it, a phone could save cursor 8 while change 7 is still being written, and miss 7 for ever.
CREATE OR REPLACE FUNCTION sync.next_seq() RETURNS BIGINT LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('pashusetu.sync'));
    RETURN nextval('sync.change_seq');
END $$;

CREATE OR REPLACE FUNCTION sync.track() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r JSONB;
BEGIN
    IF TG_OP = 'DELETE' THEN r := to_jsonb(OLD); ELSE r := to_jsonb(NEW); END IF;
    IF TG_OP = 'UPDATE' AND to_jsonb(OLD) = r THEN RETURN NULL; END IF;
    INSERT INTO sync.records AS s (table_name, record_id, animal_id, farmer_id, seq, deleted)
    VALUES (TG_TABLE_NAME, (r ->> TG_ARGV[0])::int, (r ->> 'animal_id')::int, (r ->> 'farmer_id')::int,
            sync.next_seq(), TG_OP = 'DELETE')
    ON CONFLICT (table_name, record_id) DO UPDATE SET
        animal_id = excluded.animal_id, farmer_id = excluded.farmer_id, version = s.version + 1,
        seq = excluded.seq, deleted = excluded.deleted, changed_at = clock_timestamp();
    RETURN NULL;
END $$;

-- A paravet who is given an old cow needs its old diary too, so move that cow's rows to the end of the order.
CREATE OR REPLACE FUNCTION sync.resend_cow() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM sync.next_seq();
    UPDATE sync.records SET seq = nextval('sync.change_seq')
    WHERE animal_id = NEW.animal_id AND farmer_id = NEW.farmer_id;
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER sync_track AFTER INSERT OR UPDATE OR DELETE ON public.animals
    FOR EACH ROW EXECUTE FUNCTION sync.track('animal_id');
CREATE OR REPLACE TRIGGER sync_track AFTER INSERT OR UPDATE OR DELETE ON public.vaccinations
    FOR EACH ROW EXECUTE FUNCTION sync.track('vaccination_id');
CREATE OR REPLACE TRIGGER sync_track AFTER INSERT OR UPDATE OR DELETE ON public.treatments
    FOR EACH ROW EXECUTE FUNCTION sync.track('treatment_id');
CREATE OR REPLACE TRIGGER sync_track AFTER INSERT OR UPDATE OR DELETE ON public.health_reports
    FOR EACH ROW EXECUTE FUNCTION sync.track('report_id');
CREATE OR REPLACE TRIGGER sync_resend AFTER INSERT OR UPDATE ON public.paravet_care
    FOR EACH ROW EXECUTE FUNCTION sync.resend_cow();

-- Rows that were there before sync existed.
INSERT INTO sync.records (table_name, record_id, animal_id, farmer_id, seq)
SELECT t, id, animal_id, farmer_id, nextval('sync.change_seq') FROM (
    SELECT 'animals' AS t, animal_id AS id, animal_id, farmer_id FROM animals
    UNION ALL SELECT 'vaccinations', vaccination_id, animal_id, farmer_id FROM vaccinations
    UNION ALL SELECT 'treatments', treatment_id, animal_id, farmer_id FROM treatments
    UNION ALL SELECT 'health_reports', report_id, animal_id, farmer_id FROM health_reports) AS old_rows
ON CONFLICT (table_name, record_id) DO NOTHING;

-- Two phones can't both record the same dose for the same cow on the same day.
CREATE UNIQUE INDEX IF NOT EXISTS vaccinations_once_a_day ON public.vaccinations (animal_id, vaccine_id, given_on);
