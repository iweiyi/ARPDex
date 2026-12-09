ALTER TABLE paper_notes ADD COLUMN language TEXT CHECK (language IN ('en', 'zh-CN', 'zh-TW', 'ja'));
