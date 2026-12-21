\set QUIET on
\pset pager off
\pset border 2
\pset null '-'
\set animals 'SELECT a.animal_id, a.ear_tag, a.species, a.farmer_id, f.name AS owner, a.status FROM animals a JOIN farmers f USING (farmer_id) ORDER BY 1;'
\set farmers 'SELECT f.farmer_id, f.name, v.name AS village FROM farmers f LEFT JOIN villages v USING (village_id) ORDER BY 1;'
\set paravets 'SELECT p.paravet_id, p.name, p.cadre, p.status, a.name AS approved_by FROM paravets p LEFT JOIN admins a ON a.admin_id = p.approved_by ORDER BY 1;'
\set vaccinations 'SELECT v.animal_id, f.name AS owner, c.disease, v.given_on, v.next_due, p.name AS paravet FROM vaccinations v JOIN farmers f USING (farmer_id) JOIN vaccines c USING (vaccine_id) JOIN paravets p USING (paravet_id) ORDER BY 1;'
\set treatments 'SELECT t.animal_id, h.symptoms, t.medicine, t.treated_on, p.name AS paravet FROM treatments t JOIN paravets p USING (paravet_id) LEFT JOIN health_reports h USING (report_id) ORDER BY 1;'
\set wrong 'INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on) VALUES (1, 2, 1, 1, CURRENT_DATE);'
\set audit 'SELECT l.log_id, a.name AS admin, l.action, l.table_name, l.record_id, l.details, l.created_at::timestamp(0) AS at FROM audit_log l JOIN admins a USING (admin_id) ORDER BY 1 DESC LIMIT 15;'
\set cheat 'DELETE FROM audit_log;'
\set nearby 'SELECT a.name AS village, b.name AS other, round((ST_Distance(a.location, b.location) / 1000)::numeric, 1) AS km, ST_DWithin(a.location, b.location, 10000) AS within_10_km FROM (SELECT * FROM villages ORDER BY village_id LIMIT 10) a JOIN (SELECT * FROM villages ORDER BY village_id LIMIT 10) b ON a.village_id < b.village_id ORDER BY km LIMIT 15;'
\set alerts 'SELECT o.alert_id, o.disease, v.name AS village, o.radius_km, o.created_at::timestamp(0) AS since, o.closed_at::timestamp(0) AS closed FROM outbreak_alerts o JOIN villages v USING (village_id) ORDER BY 1 DESC LIMIT 15;'
\set milk 'SELECT m.animal_id, f.name AS owner, m.check_date, m.milk_total_litres AS litres, m.eating, m.fever FROM daily_checkins m JOIN farmers f USING (farmer_id) ORDER BY m.check_date DESC, 1 LIMIT 20;'
\set rls 'BEGIN; SET LOCAL ROLE pashusetu_app; SET LOCAL app.role = ''farmer''; SET LOCAL app.user_id = ''1''; SELECT animal_id, farmer_id, species FROM animals ORDER BY 1; ROLLBACK;'
\echo
\echo '  PashuSetu database (PostgreSQL)'
\dt public.*
\echo '  Type one of these and press Enter:'
\echo '    :farmers   :paravets   :animals   :vaccinations   :treatments'
\echo '    :nearby       distances between villages (PostGIS)     :alerts   outbreak alerts'
\echo '    :milk         daily milk entries, newest first'
\echo '    :rls          all animals, asked as farmer 1: only their own are shown'
\echo '    \\d animals    shows the super key'
\echo '    :wrong        tries to save a wrong owner (PostgreSQL must refuse it)'
\echo '    :audit        what the admins did'
\echo '    :cheat        tries to wipe the audit log (PostgreSQL must refuse it)'
\echo '    \\q            closes'
\echo
\unset QUIET
