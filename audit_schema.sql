-- Makes audit_log append-only. Every row is also sealed with a hash that includes the row before it,
-- so a change made by going around the triggers shows up in GET /admin/audit-log/verify.
-- Safe to run more than once.

ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS details    VARCHAR(200);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS prev_hash  CHAR(64);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS entry_hash CHAR(64);
ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_action_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_action_check CHECK (action IN
    ('approve','reject','block','assign','edit','delete','alert','login','mfa_setup','mfa_failed','password'));

CREATE OR REPLACE FUNCTION audit_log_hash(r audit_log) RETURNS CHAR(64) LANGUAGE sql STABLE AS $$
    SELECT encode(sha256(convert_to(jsonb_build_array(
        r.log_id, r.admin_id, r.action, r.table_name, r.record_id, r.details,
        to_char(r.created_at, 'YYYY-MM-DD HH24:MI:SS.US'), r.prev_hash)::text, 'UTF8')), 'hex')
$$;

-- Seal rows written before this file existed (does nothing on later runs).
DO $$
DECLARE r audit_log; last CHAR(64) := repeat('0', 64);
BEGIN
    IF EXISTS (SELECT 1 FROM audit_log WHERE entry_hash IS NULL) THEN
        FOR r IN SELECT * FROM audit_log ORDER BY log_id LOOP
            r.prev_hash := last;
            last := audit_log_hash(r);
            UPDATE audit_log SET prev_hash = r.prev_hash, entry_hash = last WHERE log_id = r.log_id;
        END LOOP;
    END IF;
END $$;
ALTER TABLE audit_log ALTER COLUMN prev_hash SET NOT NULL, ALTER COLUMN entry_hash SET NOT NULL;

-- New rows: one at a time, with the number, time and seal set here, never by the caller.
CREATE OR REPLACE FUNCTION audit_log_seal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('audit_log'));
    NEW.log_id     := nextval(pg_get_serial_sequence('audit_log', 'log_id'));
    NEW.created_at := clock_timestamp();
    NEW.prev_hash  := COALESCE((SELECT entry_hash FROM audit_log ORDER BY log_id DESC LIMIT 1), repeat('0', 64));
    NEW.entry_hash := audit_log_hash(NEW);
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER audit_log_seal BEFORE INSERT ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_seal();

CREATE OR REPLACE FUNCTION audit_log_locked() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: % is not allowed', TG_OP USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE OR REPLACE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_locked();
CREATE OR REPLACE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_locked();
