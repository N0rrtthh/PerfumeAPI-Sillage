"""
The Kaggle importer (scripts/import_kaggle.py): mapping, reading, filtering and writing,
with a fake Supabase client. No network.

Run with: python -m unittest discover tests
"""

import csv
import io
import os
import tempfile
import unittest
import zipfile
from unittest import mock

from scripts import import_kaggle as ik

COLUMNS = ["id", "slug", "name", "brand", "year", "collection", "gender", "url", "rating_avg", "vote_count",
           "longevity_avg", "sillage_avg", "day", "night", "accords", "notes_top", "notes_middle", "notes_base",
           "notes_flat", "perfumers", "description"]


def row(**over):
    base = {
        "id": "3", "slug": "Givenchy/Amarige", "name": "Amarige", "brand": "Givenchy", "year": "1991",
        "collection": "", "gender": "female", "url": "https://www.fragrantica.com/perfume/Givenchy/Amarige-3.html",
        "rating_avg": "3.9027", "vote_count": "9251", "longevity_avg": "3.932", "sillage_avg": "2.9477",
        "day": "2116", "night": "2034", "accords": "white floral:100|sweet:52",
        "notes_top": "Orange Blossom:39|Peach:27", "notes_middle": "Tuberose:100|Mimosa:87",
        "notes_base": "Sandalwood:24|Vanilla:12", "notes_flat": "", "perfumers": "Dominique Ropion",
        "description": "Amarige by Givenchy is a Floral fragrance for women.",
    }
    base.update(over)
    return base


def csv_text(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=COLUMNS)
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


class Notes(unittest.TestCase):
    def test_weights_are_dropped_and_order_kept(self):
        self.assertEqual(ik.parse_notes("Bergamot:49|Lemon:5|Mint:0"), ["Bergamot", "Lemon", "Mint"])

    def test_blank_repeats_and_colons_in_names(self):
        self.assertEqual(ik.parse_notes(""), [])
        self.assertEqual(ik.parse_notes("Rose:10|Rose:3| :4"), ["Rose"])
        self.assertEqual(ik.parse_notes("Note: Special:12|Plain"), ["Note: Special", "Plain"])


class Mapping(unittest.TestCase):
    def test_a_full_row_matches_the_scrapers_format(self):
        self.assertEqual(ik.row_to_perfume(row()), {
            "name": "Amarige", "brand": "Givenchy", "release_year": 1991, "gender": "Women",
            "notes_top": ["Orange Blossom", "Peach"], "notes_middle": ["Tuberose", "Mimosa"],
            "notes_base": ["Sandalwood", "Vanilla"], "rating": 3.9, "votes": 9251,
            "description": "Amarige by Givenchy is a Floral fragrance for women.",
            "longevity": 7.9,  # 3.932 out of 5, on the scraper's 0-10 scale
            "sillage": 7.4,    # 2.9477 out of 4
            "image_url": "https://fimgs.net/mdimg/perfume/375x500.3.jpg",
            "perfume_url": "https://www.fragrantica.com/perfume/Givenchy/Amarige-3.html",
        })

    def test_genders(self):
        self.assertEqual(ik.row_to_perfume(row(gender="male"))["gender"], "Men")
        self.assertEqual(ik.row_to_perfume(row(gender="unisex"))["gender"], "Unisex")
        self.assertIsNone(ik.row_to_perfume(row(gender=""))["gender"])

    def test_missing_or_unvoted_values_become_none(self):
        p = ik.row_to_perfume(row(year="", vote_count="0", rating_avg="0", longevity_avg="0", sillage_avg="",
                                  description=""))
        self.assertEqual((p["release_year"], p["rating"], p["votes"], p["longevity"], p["sillage"], p["description"]),
                         (None, None, 0, None, None, None))
        self.assertIsNone(ik.row_to_perfume(row(year="25"))["release_year"])

    def test_flat_notes_go_in_notes_top_like_the_scraper(self):
        p = ik.row_to_perfume(row(notes_top="", notes_middle="", notes_base="", notes_flat="Musk:100|Iris:40"))
        self.assertEqual((p["notes_top"], p["notes_middle"], p["notes_base"]), (["Musk", "Iris"], [], []))

    def test_descriptions_are_cut_or_left_out(self):
        self.assertEqual(len(ik.row_to_perfume(row(description="x" * 5000))["description"]), 2000)
        self.assertIsNone(ik.row_to_perfume(row(), include_description=False)["description"])

    def test_unusable_rows(self):
        self.assertIsNone(ik.row_to_perfume(row(name=" ")))
        self.assertIsNone(ik.row_to_perfume(row(id="x")))
        self.assertIsNone(ik.row_to_perfume(row(url="https://example.com/perfume/a.html")))


class Reading(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.rows = [row(), row(id="4", name="Few", vote_count="3", url="https://www.fragrantica.com/perfume/A/Few-4.html"),
                     row(id="5", name="", url="https://www.fragrantica.com/perfume/A/B-5.html")]

    def path(self, name, text):
        p = os.path.join(self.dir.name, name)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return p

    def test_reads_a_csv_and_filters_by_votes(self):
        with ik.open_csv(self.path("perfumes.csv", csv_text(self.rows))) as f:
            kept, stats = ik.select(ik.read_rows(f), min_votes=10, limit=None, include_description=True)
        self.assertEqual([p["name"] for p in kept], ["Amarige"])
        self.assertEqual(stats, {"read": 3, "unusable": 1, "below_min_votes": 1})

    def test_reads_perfumes_csv_inside_the_kaggle_zip(self):
        z = os.path.join(self.dir.name, "fragrantica-perfumes.zip")
        with zipfile.ZipFile(z, "w") as archive:
            archive.writestr("SCHEMA.md", "# schema")
            archive.writestr("perfumes.csv", csv_text(self.rows))
        with ik.open_csv(z) as f:
            kept, _ = ik.select(ik.read_rows(f), 0, None, True)
        self.assertEqual(len(kept), 2)

    def test_limit(self):
        with ik.open_csv(self.path("perfumes.csv", csv_text(self.rows))) as f:
            kept, _ = ik.select(ik.read_rows(f), 0, 1, True)
        self.assertEqual(len(kept), 1)

    def test_wrong_files_are_refused_clearly(self):
        with self.assertRaisesRegex(ik.ImportError_, "missing columns"):
            with ik.open_csv(self.path("other.csv", "a,b\n1,2\n")) as f:
                ik.read_rows(f)
        z = os.path.join(self.dir.name, "other.zip")
        with zipfile.ZipFile(z, "w") as archive:
            archive.writestr("x.txt", "x")
        with self.assertRaisesRegex(ik.ImportError_, "has no perfumes.csv"):
            ik.open_csv(z)
        with self.assertRaisesRegex(ik.ImportError_, "No file"):
            ik.open_csv(os.path.join(self.dir.name, "missing.csv"))


class FakeTable:
    def __init__(self, client):
        self.client = client

    def select(self, *_a, **kw):
        self.client.calls.append(("count", kw))
        return self

    def upsert(self, batch, **kw):
        self.client.calls.append(("upsert", len(batch), kw))
        if self.client.fail_on == len([c for c in self.client.calls if c[0] == "upsert"]):
            raise RuntimeError("network down")
        self.client.rows += len(batch)
        return self

    def execute(self):
        return mock.Mock(count=self.client.rows)


class FakeClient:
    def __init__(self, rows=0, fail_on=None):
        self.rows, self.fail_on, self.calls = rows, fail_on, []

    def table(self, name):
        assert name == "perfumes"
        return FakeTable(self)


class Writing(unittest.TestCase):
    perfumes = [ik.row_to_perfume(row(id=str(i), url=f"https://www.fragrantica.com/perfume/A/P-{i}.html")) for i in range(5)]

    def test_batches_keyed_on_perfume_url_skipping_existing_rows(self):
        client = FakeClient(rows=10)
        gained = ik.write(client, self.perfumes, batch_size=2, update_existing=False, out=lambda *_: None)
        upserts = [c for c in client.calls if c[0] == "upsert"]
        self.assertEqual([c[1] for c in upserts], [2, 2, 1])
        self.assertEqual(upserts[0][2], {"on_conflict": "perfume_url", "ignore_duplicates": True, "returning": "minimal"})
        self.assertEqual(gained, 5)

    def test_update_existing_and_resume(self):
        client = FakeClient()
        ik.write(client, self.perfumes, batch_size=2, update_existing=True, start_at=2, out=lambda *_: None)
        upserts = [c for c in client.calls if c[0] == "upsert"]
        self.assertEqual([c[1] for c in upserts], [2, 1])
        self.assertFalse(upserts[0][2]["ignore_duplicates"])

    def test_a_failed_batch_stops_and_says_where_to_resume(self):
        client = FakeClient(fail_on=2)
        with self.assertRaisesRegex(ik.ImportError_, "rerun with --start-at 2"):
            ik.write(client, self.perfumes, batch_size=2, update_existing=False, out=lambda *_: None)
        self.assertEqual(len([c for c in client.calls if c[0] == "upsert"]), 2)  # never went on past it

    def test_a_dry_run_sends_nothing(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = os.path.join(d.name, "perfumes.csv")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(csv_text([row()]))
        with mock.patch.object(ik, "make_client") as make, mock.patch("builtins.print"):
            self.assertEqual(ik.main([p]), 0)
        make.assert_not_called()

    def test_write_without_a_key_is_refused(self):
        with mock.patch.dict(os.environ, {"SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "", "SUPABASE_KEY": ""}), \
             mock.patch("dotenv.load_dotenv"):
            with self.assertRaisesRegex(ik.ImportError_, "needs SUPABASE_URL"):
                ik.make_client()


if __name__ == "__main__":
    unittest.main()
