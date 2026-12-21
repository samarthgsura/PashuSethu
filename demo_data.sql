-- Sample rows matching the explainer videos (Ramesh, cow 12, Lakshmi, Priya).
-- setup_db.py loads this only when the admins table is empty.

INSERT INTO villages (name, location) VALUES
    ('Hosahalli', ST_GeogFromText('POINT(75.57 13.93)')),
    ('Gajanur',   ST_GeogFromText('POINT(75.53 13.86)'));

INSERT INTO admins (name, email, phone, password_hash) VALUES
    ('Priya', 'priya@example.com', '9876500001', 'demo-hash-not-a-real-password'),
    ('Kiran', 'kiran@example.com', '9876500002', 'demo-hash-not-a-real-password');

INSERT INTO farmers (name, phone, village_id) VALUES
    ('Ramesh', '9876512345', 1),
    ('Geetha', '9876512346', 2);

INSERT INTO paravets (name, phone, cadre, village_id, status, approved_by) VALUES
    ('Lakshmi', '9876598765', 'paravet', 1, 'active', 1);

INSERT INTO animals (farmer_id, ear_tag, species) VALUES
    (1, '123456789012', 'cow'),
    (1, '123456789013', 'cow'),
    (2, '123456789020', 'buffalo');

INSERT INTO paravet_care (animal_id, farmer_id, paravet_id, assigned_by) VALUES
    (1, 1, 1, 1), (2, 1, 1, 1);

-- Lakshmi has checked Ramesh's two cows. Geetha's buffalo has no paravet yet, so it is still waiting for a check.
UPDATE animals SET checked_at = '2026-12-01 10:00+05:30', checked_by = 1 WHERE animal_id IN (1, 2);

INSERT INTO vaccinations (animal_id, farmer_id, vaccine_id, paravet_id, given_on, next_due) VALUES
    (1, 1, 1, 1, '2026-12-01', '2027-06-01'),
    (2, 1, 1, 1, '2026-12-01', '2027-06-01');

INSERT INTO health_reports (animal_id, farmer_id, symptoms, urgency) VALUES
    (1, 1, 'fever, not eating', 'urgent');

INSERT INTO treatments (animal_id, farmer_id, paravet_id, report_id, treated_on, medicine) VALUES
    (1, 1, 1, 1, '2026-12-05', 'Meloxicam');

INSERT INTO audit_log (admin_id, action, table_name, record_id) VALUES
    (1, 'approve', 'paravets', '1'),
    (1, 'assign', 'paravet_care', '1-1-1');
