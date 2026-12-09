ALTER TABLE papers ADD COLUMN hf_upvotes INTEGER NOT NULL DEFAULT 0 CHECK (hf_upvotes >= 0);
ALTER TABLE papers ADD COLUMN summary_error TEXT;

CREATE TABLE paper_embeddings (
    paper_id INTEGER NOT NULL REFERENCES papers (id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    dims INTEGER NOT NULL CHECK (dims > 0),
    vector BLOB NOT NULL CHECK (typeof(vector) = 'blob' AND length(vector) = dims * 4),
    content_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (paper_id, model)
);

CREATE INDEX paper_embeddings_model_idx ON paper_embeddings (model);
