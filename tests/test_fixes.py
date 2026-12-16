"""Run with: python -m unittest discover tests"""

import os
import unittest

# utils.db connects at import time; these placeholders only let it import (nothing is called)
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.placeholder")

from scraper.scrape import designer_slug  # noqa: E402
from utils.db import check_perfumes_table  # noqa: E402


class DesignerSlug(unittest.TestCase):
    def test_lowercase_names_are_title_cased(self):
        self.assertEqual(designer_slug("armaf"), "Armaf")
        self.assertEqual(designer_slug("sospiro"), "Sospiro")
        self.assertEqual(designer_slug("jean paul gaultier"), "Jean-Paul-Gaultier")

    def test_short_joining_words_stay_lowercase(self):
        self.assertEqual(designer_slug("parfums de marly"), "Parfums-de-Marly")
        self.assertEqual(designer_slug("de nicolai"), "De-Nicolai")  # but not as the first word

    def test_names_typed_with_capitals_are_kept(self):
        self.assertEqual(designer_slug("Jean Paul Gaultier"), "Jean-Paul-Gaultier")
        self.assertEqual(designer_slug("BDK Parfums"), "BDK-Parfums")
        self.assertEqual(designer_slug("Xerjoff"), "Xerjoff")

    def test_spaces_and_ampersands(self):
        self.assertEqual(designer_slug("  Abercrombie & Fitch "), "Abercrombie-Fitch")
        self.assertEqual(designer_slug("maison  francis   kurkdjian"), "Maison-Francis-Kurkdjian")


class _Query:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    def table(self, name):
        self.calls.append(("table", name))
        return self

    def select(self, *args, **kwargs):
        self.calls.append(("select", args, kwargs))
        return self

    def limit(self, n):
        return self

    def rpc(self, *args, **kwargs):  # must never be used: Supabase has no exec_sql
        raise AssertionError("rpc called")

    def execute(self):
        if self.error:
            raise self.error
        return self.result


class _Result:
    count = 3


class PerfumesTableCheck(unittest.TestCase):
    def test_finds_the_table_without_running_sql(self):
        client = _Query(result=_Result())
        self.assertTrue(check_perfumes_table(client))
        self.assertIn(("table", "perfumes"), client.calls)

    def test_explains_how_to_create_a_missing_table(self):
        client = _Query(error=RuntimeError('relation "public.perfumes" does not exist'))
        self.assertFalse(check_perfumes_table(client))


if __name__ == "__main__":
    unittest.main()
