-- Outbreak alerts on the map (PostGIS). Safe to run more than once.

ALTER TABLE outbreak_alerts ADD COLUMN IF NOT EXISTS closed_at TIMESTAMP;   -- empty = still open
ALTER TABLE outbreak_alerts DROP CONSTRAINT IF EXISTS outbreak_radius_limit;
ALTER TABLE outbreak_alerts ADD CONSTRAINT outbreak_radius_limit CHECK (radius_km BETWEEN 1 AND 100);

-- One open alert for each disease and village, even if two admins press the button together.
CREATE UNIQUE INDEX IF NOT EXISTS outbreak_open_once ON outbreak_alerts (disease, village_id) WHERE closed_at IS NULL;
CREATE INDEX IF NOT EXISTS farmers_village_idx  ON farmers (village_id);
CREATE INDEX IF NOT EXISTS paravets_village_idx ON paravets (village_id);
CREATE INDEX IF NOT EXISTS paravet_care_paravet_idx ON paravet_care (paravet_id);
