ALTER TABLE papers ADD COLUMN citation_count INTEGER NOT NULL DEFAULT 0 CHECK (citation_count >= 0);
ALTER TABLE papers ADD COLUMN influential_citation_count INTEGER NOT NULL DEFAULT 0 CHECK (influential_citation_count >= 0);
ALTER TABLE papers ADD COLUMN pdf_url TEXT;
ALTER TABLE papers ADD COLUMN summary_status TEXT NOT NULL DEFAULT 'pending'
    CHECK (summary_status IN ('pending', 'screened', 'summarized', 'failed'));

ALTER TABLE ingestion_runs ADD COLUMN pdf_download_count INTEGER NOT NULL DEFAULT 0 CHECK (pdf_download_count >= 0);
