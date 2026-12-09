ALTER TABLE llm_usage_logs ADD COLUMN origin TEXT NOT NULL DEFAULT 'local' CHECK (origin IN ('local', 'cloud'));
ALTER TABLE llm_usage_logs ADD COLUMN run_uuid TEXT;
ALTER TABLE llm_usage_logs ADD COLUMN status_code INTEGER;
ALTER TABLE llm_usage_logs ADD COLUMN duration_ms INTEGER CHECK (duration_ms >= 0);

CREATE INDEX llm_usage_created_origin_idx ON llm_usage_logs (created_at, origin);
CREATE INDEX llm_usage_run_idx ON llm_usage_logs (run_uuid) WHERE run_uuid IS NOT NULL;

CREATE TABLE external_api_logs (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    operation TEXT NOT NULL,
    method TEXT NOT NULL,
    status_code INTEGER,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    error_type TEXT,
    origin TEXT NOT NULL DEFAULT 'local' CHECK (origin IN ('local', 'cloud')),
    run_uuid TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX external_api_created_source_origin_idx ON external_api_logs (created_at, source, origin);
CREATE INDEX external_api_run_idx ON external_api_logs (run_uuid) WHERE run_uuid IS NOT NULL;
