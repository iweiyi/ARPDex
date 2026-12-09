CREATE TABLE cloud_sync_manifests (
    filename TEXT PRIMARY KEY NOT NULL,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
