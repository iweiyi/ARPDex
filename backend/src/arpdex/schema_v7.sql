ALTER TABLE external_api_logs ADD COLUMN category TEXT NOT NULL DEFAULT 'academic'
    CHECK (category IN ('academic', 'storage'));

CREATE INDEX external_api_category_created_idx ON external_api_logs (category, created_at);
DROP INDEX external_api_run_idx;
CREATE INDEX external_api_run_category_idx ON external_api_logs (run_uuid, category) WHERE run_uuid IS NOT NULL;
