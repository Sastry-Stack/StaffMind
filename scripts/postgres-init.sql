-- StaffMind — Postgres initialization
-- Runs once on first container boot.
-- Per docs/02-architecture.md + docs/03-data-model.md.

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";   -- UUID generation
CREATE EXTENSION IF NOT EXISTS "pg_trgm";     -- fuzzy account dedup
CREATE EXTENSION IF NOT EXISTS "vector";      -- pgvector — transcript embeddings (AGT-16)

-- Helpful immutable function for normalized name dedup (used by accounts table)
CREATE OR REPLACE FUNCTION pinacca_normalize_name(name text) RETURNS text
  LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT lower(regexp_replace(
      regexp_replace(name, '\s+(inc|inc\.|incorporated|llc|pvt|pvt\.|ltd|ltd\.|limited|gmbh|ag)\s*\.?\s*$', '', 'i'),
      '\s+', ' ', 'g'
    ));
  $$;
