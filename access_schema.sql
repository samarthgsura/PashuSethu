-- What the app's own database account (pashusetu_app) may do. setup_db.py creates the account first.
-- The app never logs in as postgres: a superuser ignores Row Level Security. Safe to run more than once.

-- ---------- 1. Only the rights each table needs. No DROP, no TRUNCATE, and no way to change the rules ----------
REVOKE ALL ON ALL TABLES IN SCHEMA public, auth, sync, notify FROM pashusetu_app;
GRANT USAGE ON SCHEMA public, auth, sync, notify TO pashusetu_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO pashusetu_app;
GRANT INSERT ON villages, farmers, paravets, animals, vaccinations, health_reports, daily_checkins, treatments, paravet_care,
                audit_log, outbreak_alerts TO pashusetu_app;
GRANT DELETE ON vaccinations, health_reports, daily_checkins, treatments, paravet_care TO pashusetu_app;
GRANT UPDATE (village_id, language) ON farmers TO pashusetu_app;
GRANT UPDATE (village_id, language, status, approved_by) ON paravets TO pashusetu_app;
GRANT UPDATE (status, ear_tag, checked_at, checked_by) ON animals TO pashusetu_app;
GRANT UPDATE (milk_total_litres, eating, fever) ON daily_checkins TO pashusetu_app;
GRANT UPDATE (voice_note, voice_type, photo, photo_type, ai_finding, ai_confidence) ON health_reports TO pashusetu_app;
GRANT UPDATE (closed_at) ON outbreak_alerts TO pashusetu_app;
GRANT UPDATE (password_hash) ON admins TO pashusetu_app;          -- admins are added only with set_admin_password.bat
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA auth, sync, notify TO pashusetu_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public, auth, sync, notify TO pashusetu_app;

-- ---------- 2. Limits, so one bad query can't block everybody ----------
ALTER ROLE pashusetu_app SET statement_timeout = '10s';
ALTER ROLE pashusetu_app SET lock_timeout = '5s';
ALTER ROLE pashusetu_app SET idle_in_transaction_session_timeout = '60s';

-- ---------- 3. Row Level Security ----------
-- app/security.py tells PostgreSQL who is asking, at the start of every transaction. If it doesn't, no row is shown.
CREATE OR REPLACE FUNCTION auth.my_role() RETURNS TEXT LANGUAGE sql STABLE AS
    $$ SELECT current_setting('app.role', true) $$;
CREATE OR REPLACE FUNCTION auth.my_id() RETURNS INT LANGUAGE sql STABLE AS
    $$ SELECT NULLIF(current_setting('app.user_id', true), '')::int $$;

-- Runs with the owner's rights: the rule on paravet_care can't look into paravet_care itself.
CREATE OR REPLACE FUNCTION auth.in_my_care(cow INT, owner INT) RETURNS BOOLEAN
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS
    $$ SELECT EXISTS (SELECT 1 FROM paravet_care WHERE animal_id = cow AND farmer_id = owner AND paravet_id = auth.my_id()) $$;
REVOKE ALL ON FUNCTION auth.in_my_care(INT, INT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth.in_my_care(INT, INT) TO pashusetu_app;

-- A new animal goes to an active paravet of the farmer's own village: the one who already looks after this farmer's
-- animals, otherwise the one with the fewest. Animals that already have an active paravet are left alone.
-- Only admins may add to paravet_care themselves, so these two functions are the only other ways in.
CREATE OR REPLACE FUNCTION auth.find_paravets(in_village INT, of_farmer INT DEFAULT NULL, one_animal INT DEFAULT NULL)
    RETURNS INT LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE cow RECORD; who INT; given INT := 0;
BEGIN
    IF NOT COALESCE(CASE auth.my_role()
        WHEN 'admin' THEN true
        WHEN 'farmer' THEN of_farmer = auth.my_id()
        WHEN 'paravet' THEN EXISTS (SELECT 1 FROM paravets WHERE paravet_id = auth.my_id() AND status = 'active' AND village_id = in_village)
        END, false) THEN
        RAISE EXCEPTION 'Not allowed.' USING ERRCODE = 'insufficient_privilege';
    END IF;
    FOR cow IN SELECT a.animal_id, a.farmer_id FROM animals a JOIN farmers f USING (farmer_id)
               WHERE f.village_id = in_village AND a.status = 'active'
                 AND (of_farmer IS NULL OR a.farmer_id = of_farmer) AND (one_animal IS NULL OR a.animal_id = one_animal)
                 AND NOT EXISTS (SELECT 1 FROM paravet_care c JOIN paravets p USING (paravet_id)
                                 WHERE c.animal_id = a.animal_id AND c.farmer_id = a.farmer_id AND p.status = 'active')
               ORDER BY a.animal_id LOOP
        SELECT p.paravet_id INTO who FROM paravets p WHERE p.village_id = in_village AND p.status = 'active'
        ORDER BY EXISTS (SELECT 1 FROM paravet_care c WHERE c.paravet_id = p.paravet_id AND c.farmer_id = cow.farmer_id) DESC,
                 (SELECT count(*) FROM paravet_care c WHERE c.paravet_id = p.paravet_id), p.paravet_id LIMIT 1;
        EXIT WHEN who IS NULL;  -- no paravet in this village
        INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_how)
        VALUES (cow.animal_id, cow.farmer_id, who, 'village') ON CONFLICT DO NOTHING;
        given := given + 1;
    END LOOP;
    RETURN given;
END $$;

-- The farmer showed the paravet a QR code made on the farmer's phone. The API checks the code's signature first (app/share.py).
CREATE OR REPLACE FUNCTION auth.take_into_care(cow INT, owner INT) RETURNS TEXT
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE now_status TEXT;
BEGIN
    IF auth.my_role() IS DISTINCT FROM 'paravet'
       OR NOT EXISTS (SELECT 1 FROM paravets WHERE paravet_id = auth.my_id() AND status = 'active') THEN
        RAISE EXCEPTION 'Not allowed.' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT status INTO now_status FROM animals WHERE animal_id = cow AND farmer_id = owner;
    IF now_status IS NULL THEN RETURN 'not_found'; END IF;
    IF now_status <> 'active' THEN RETURN 'not_active'; END IF;
    INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_how)
    VALUES (cow, owner, auth.my_id(), 'qr') ON CONFLICT DO NOTHING;
    RETURN 'ok';
END $$;
REVOKE ALL ON FUNCTION auth.find_paravets(INT, INT, INT), auth.take_into_care(INT, INT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth.find_paravets(INT, INT, INT), auth.take_into_care(INT, INT) TO pashusetu_app;

DO $$
DECLARE
    t TEXT; p RECORD;
    care CONSTANT TEXT := 'CASE WHEN (SELECT auth.my_role()) = ''paravet'' THEN auth.in_my_care(animal_id, farmer_id) ELSE false END';
    mine CONSTANT TEXT := '(SELECT auth.my_role()) = ''farmer'' AND farmer_id = (SELECT auth.my_id())';
    wrote CONSTANT TEXT := '(SELECT auth.my_role()) = ''paravet'' AND paravet_id = (SELECT auth.my_id())';
    admin CONSTANT TEXT := '(SELECT auth.my_role()) = ''admin''';
    visible CONSTANT TEXT := format('%s OR (%s) OR %s', admin, mine, care);
BEGIN
    FOR p IN SELECT policyname, tablename FROM pg_policies WHERE schemaname = 'public' AND 'pashusetu_app' = ANY (roles) LOOP
        EXECUTE format('DROP POLICY %I ON public.%I', p.policyname, p.tablename);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['animals', 'vaccinations', 'treatments', 'health_reports', 'daily_checkins', 'paravet_care'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY see ON public.%I FOR SELECT TO pashusetu_app USING (%s)', t, visible);
    END LOOP;

    EXECUTE format('CREATE POLICY add ON animals FOR INSERT TO pashusetu_app WITH CHECK (%s)', mine);
    EXECUTE format('CREATE POLICY change ON animals FOR UPDATE TO pashusetu_app USING ((%s) OR %s)', mine, care);

    FOREACH t IN ARRAY ARRAY['vaccinations', 'treatments'] LOOP
        EXECUTE format('CREATE POLICY see_own_work ON public.%I FOR SELECT TO pashusetu_app USING (%s)', t, wrote);
        EXECUTE format('CREATE POLICY add ON public.%I FOR INSERT TO pashusetu_app WITH CHECK (%s AND %s)', t, wrote, care);
        EXECUTE format('CREATE POLICY undo ON public.%I FOR DELETE TO pashusetu_app USING (%s)', t, wrote);
    END LOOP;

    EXECUTE format('CREATE POLICY add ON health_reports FOR INSERT TO pashusetu_app WITH CHECK (%s)', mine);
    EXECUTE format('CREATE POLICY change ON health_reports FOR UPDATE TO pashusetu_app USING (%s)', mine);
    EXECUTE format('CREATE POLICY undo ON health_reports FOR DELETE TO pashusetu_app USING (%s)', mine);
    EXECUTE format('CREATE POLICY add ON daily_checkins FOR INSERT TO pashusetu_app WITH CHECK (%s)', mine);
    EXECUTE format('CREATE POLICY change ON daily_checkins FOR UPDATE TO pashusetu_app USING (%s)', mine);
    EXECUTE format('CREATE POLICY undo ON daily_checkins FOR DELETE TO pashusetu_app USING (%s)', mine);
    EXECUTE format('CREATE POLICY assign ON paravet_care FOR INSERT TO pashusetu_app WITH CHECK (%s)', admin);
    EXECUTE format('CREATE POLICY unassign ON paravet_care FOR DELETE TO pashusetu_app USING (%s)', admin);
END $$;

-- A view normally reads with its owner's rights, which would go around the rules above.
ALTER VIEW notify.newest_dose SET (security_invoker = true);
