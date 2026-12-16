-- Migration: indexes for searching a large perfumes table
-- Run this in the Supabase SQL Editor before (or after) importing a big dataset.
--
-- Sillage searches with name/brand ILIKE '%word%', ordered by votes. A plain index can't
-- serve a match in the middle of a word, so without these every search reads the whole
-- table. Trigram indexes (pg_trgm) can.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS idx_perfumes_name_trgm ON perfumes USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_perfumes_brand_trgm ON perfumes USING gin (brand gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_perfumes_votes ON perfumes (votes DESC NULLS LAST);
