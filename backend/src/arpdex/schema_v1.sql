CREATE TABLE papers (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    abstract TEXT NOT NULL DEFAULT '',
    authors TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(authors) AND json_type(authors) = 'array'),
    published_date TEXT,
    venue TEXT,
    arxiv_id TEXT UNIQUE,
    doi TEXT UNIQUE,
    semantic_scholar_id TEXT UNIQUE,
    openalex_id TEXT UNIQUE,
    score REAL CHECK (score BETWEEN 0 AND 100),
    category TEXT,
    tags TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(tags) AND json_type(tags) = 'array'),
    code_url TEXT,
    pdf_path TEXT,
    obsidian_note_path TEXT,
    read_status TEXT NOT NULL DEFAULT 'unread' CHECK (read_status IN ('unread', 'reading', 'read', 'archived')),
    source TEXT NOT NULL,
    source_url TEXT,
    normalized_title TEXT NOT NULL,
    dedup_fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX papers_dedup_fingerprint_idx ON papers (dedup_fingerprint);

CREATE TABLE paper_notes (
    id INTEGER PRIMARY KEY,
    paper_id INTEGER NOT NULL REFERENCES papers (id) ON DELETE CASCADE,
    source_version TEXT NOT NULL,
    one_sentence TEXT NOT NULL DEFAULT '',
    research_question TEXT NOT NULL DEFAULT '',
    core_method TEXT NOT NULL DEFAULT '',
    key_experiments TEXT NOT NULL DEFAULT '',
    limitations_and_insights TEXT NOT NULL DEFAULT '',
    related_topics TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(related_topics) AND json_type(related_topics) = 'array'),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (paper_id, source_version)
);

CREATE TABLE ingestion_runs (
    id INTEGER PRIMARY KEY,
    task TEXT NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed', 'partial')),
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    window_start TEXT,
    window_end TEXT,
    fetched_count INTEGER NOT NULL DEFAULT 0 CHECK (fetched_count >= 0),
    inserted_count INTEGER NOT NULL DEFAULT 0 CHECK (inserted_count >= 0),
    duplicate_count INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0),
    error TEXT
);

CREATE TABLE llm_usage_logs (
    id INTEGER PRIMARY KEY,
    task TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    input_tokens INTEGER CHECK (input_tokens >= 0),
    output_tokens INTEGER CHECK (output_tokens >= 0),
    estimated_cost_usd REAL CHECK (estimated_cost_usd >= 0),
    error_type TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX llm_usage_task_model_idx ON llm_usage_logs (task, provider, model, created_at);

CREATE VIRTUAL TABLE papers_fts USING fts5(title, abstract, tags, summary, tokenize = 'trigram');

CREATE VIEW paper_search_content AS
SELECT papers.id AS rowid, title, abstract,
       coalesce((SELECT group_concat(value, char(10)) FROM json_each(papers.tags)), '') AS tags,
       coalesce((
           SELECT group_concat(concat_ws(char(10), one_sentence, research_question, core_method,
                                         key_experiments, limitations_and_insights,
                                         (SELECT group_concat(value, char(10)) FROM json_each(related_topics))),
                               char(10) ORDER BY id)
           FROM paper_notes WHERE paper_id = papers.id
       ), '') AS summary
FROM papers;

INSERT INTO papers_fts (rowid, title, abstract, tags, summary)
SELECT rowid, title, abstract, tags, summary FROM paper_search_content;

CREATE TRIGGER papers_fts_insert AFTER INSERT ON papers BEGIN
    INSERT INTO papers_fts (rowid, title, abstract, tags, summary)
    SELECT rowid, title, abstract, tags, summary FROM paper_search_content WHERE rowid = NEW.id;
END;

CREATE TRIGGER papers_fts_update AFTER UPDATE OF id, title, abstract, tags ON papers BEGIN
    DELETE FROM papers_fts WHERE rowid = OLD.id;
    INSERT INTO papers_fts (rowid, title, abstract, tags, summary)
    SELECT rowid, title, abstract, tags, summary FROM paper_search_content WHERE rowid = NEW.id;
END;

CREATE TRIGGER papers_fts_delete AFTER DELETE ON papers BEGIN
    DELETE FROM papers_fts WHERE rowid = OLD.id;
END;

CREATE TRIGGER paper_notes_fts_insert AFTER INSERT ON paper_notes BEGIN
    DELETE FROM papers_fts WHERE rowid = NEW.paper_id;
    INSERT INTO papers_fts (rowid, title, abstract, tags, summary)
    SELECT rowid, title, abstract, tags, summary FROM paper_search_content WHERE rowid = NEW.paper_id;
END;

CREATE TRIGGER paper_notes_fts_update AFTER UPDATE ON paper_notes BEGIN
    DELETE FROM papers_fts WHERE rowid IN (OLD.paper_id, NEW.paper_id);
    INSERT INTO papers_fts (rowid, title, abstract, tags, summary)
    SELECT rowid, title, abstract, tags, summary FROM paper_search_content WHERE rowid IN (OLD.paper_id, NEW.paper_id);
END;

CREATE TRIGGER paper_notes_fts_delete AFTER DELETE ON paper_notes BEGIN
    DELETE FROM papers_fts WHERE rowid = OLD.paper_id;
    INSERT INTO papers_fts (rowid, title, abstract, tags, summary)
    SELECT rowid, title, abstract, tags, summary FROM paper_search_content WHERE rowid = OLD.paper_id;
END;
