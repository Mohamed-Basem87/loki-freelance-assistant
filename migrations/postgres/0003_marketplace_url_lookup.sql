-- Cross-source legacy lookup filters by case-insensitive source and URL.
-- This supports exact canonical variants; project-ID matching also narrows
-- to the source prefix before checking slugged/encoded URL forms.
CREATE INDEX IF NOT EXISTS idx_jobs_source_url_ci
    ON jobs (lower("Source"), lower("URL"));
