-- Migration: let apps read the perfumes table
-- Run this in the Supabase SQL Editor.
--
-- Sillage searches perfumes straight from Supabase with the publishable (anon) key. With row
-- level security on and no read policy, those searches quietly return no rows. This allows
-- reading only: inserts, updates and deletes still need the service key (the API and the
-- import script).

ALTER TABLE perfumes ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Anyone can read perfumes" ON perfumes;
CREATE POLICY "Anyone can read perfumes" ON perfumes
    FOR SELECT
    TO anon, authenticated
    USING (true);

GRANT SELECT ON perfumes TO anon, authenticated;
