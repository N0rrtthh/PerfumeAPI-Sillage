"""
Import the Kaggle dataset "Fragrantica Perfumes: Ratings, Notes, Votes & More"
(https://www.kaggle.com/datasets/ledecanteur/fragrantica-perfumes, by Le Decanteur,
CC BY-NC-SA 4.0) into the perfumes table.

A dry run unless you pass --write: it reads the file, maps every row the way the scraper
would have stored it, and prints the counts and a few sample rows. Nothing is sent anywhere.

    python scripts/import_kaggle.py ~/Downloads/fragrantica-perfumes.zip
    python scripts/import_kaggle.py perfumes.csv --min-votes 50
    python scripts/import_kaggle.py perfumes.csv --min-votes 50 --write

--write needs SUPABASE_URL and a key that may insert into perfumes (SUPABASE_SERVICE_KEY,
or SUPABASE_KEY), from the environment or .env. Rows already in the table (same
perfume_url) are left alone unless you pass --update-existing.

The licence asks for credit and non-commercial use, and the data itself comes from
Fragrantica, whose terms limit its content to personal, non-commercial use.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
import zipfile
from typing import Any, Dict, Iterable, Iterator, List, Optional, TextIO

DATASET = "ledecanteur/fragrantica-perfumes"
CSV_NAME = "perfumes.csv"
IMAGE_URL = "https://fimgs.net/mdimg/perfume/375x500.{id}.jpg"
PERFUME_PAGE = "https://www.fragrantica.com/perfume/"

# The same labels the scraper stores
GENDERS = {"male": "Men", "female": "Women", "unisex": "Unisex"}
# The scraper keeps descriptions to 2,000 characters
DESCRIPTION_MAX = 2000

REQUIRED_COLUMNS = {
    "id", "name", "brand", "year", "gender", "url", "rating_avg", "vote_count",
    "longevity_avg", "sillage_avg", "notes_top", "notes_middle", "notes_base", "notes_flat", "description",
}


class ImportError_(Exception):
    """A problem with the file or the database that stops the import."""


def parse_notes(cell: str) -> List[str]:
    """'Bergamot:49|Lemon:5' → ['Bergamot', 'Lemon']: weights dropped, order kept, no repeats."""
    names: List[str] = []
    for entry in (cell or "").split("|"):
        name, sep, weight = entry.rpartition(":")
        if not sep or not weight.strip().isdigit():
            name = entry  # no weight after the last ':', so the colon is part of the name
        name = name.strip()
        if name and name not in names:
            names.append(name)
    return names


def _int(value: str) -> Optional[int]:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _float(value: str) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # NaN → None


def _scaled(avg: Optional[float], out_of: int) -> Optional[float]:
    """The scraper stores longevity and sillage on a 0–10 scale: average / maximum × 10."""
    if not avg or avg <= 0:
        return None  # 0 means nobody voted
    return round(avg / out_of * 10, 1)


def row_to_perfume(row: Dict[str, str], include_description: bool = True) -> Optional[Dict[str, Any]]:
    """One CSV row as a perfumes-table row, in the scraper's format. None if it can't be used."""
    name = (row.get("name") or "").strip()
    url = (row.get("url") or "").strip()
    perfume_id = _int(row.get("id", ""))
    if not name or perfume_id is None or not url.startswith(PERFUME_PAGE):
        return None

    votes = _int(row.get("vote_count", "")) or 0
    rating = _float(row.get("rating_avg", ""))
    year = _int(row.get("year", ""))

    top = parse_notes(row.get("notes_top", ""))
    middle = parse_notes(row.get("notes_middle", ""))
    base = parse_notes(row.get("notes_base", ""))
    if not (top or middle or base):
        # an untiered list: the scraper puts notes it can't place into notes_top too
        top = parse_notes(row.get("notes_flat", ""))

    description = (row.get("description") or "").strip()
    return {
        "name": name,
        "brand": (row.get("brand") or "").strip() or None,
        "release_year": year if year is not None and 1000 <= year <= 2100 else None,
        "gender": GENDERS.get((row.get("gender") or "").strip().lower()),
        "notes_top": top,
        "notes_middle": middle,
        "notes_base": base,
        "rating": round(rating, 2) if rating is not None and votes > 0 else None,
        "votes": votes,
        "description": description[:DESCRIPTION_MAX] if include_description and description else None,
        "longevity": _scaled(_float(row.get("longevity_avg", "")), 5),
        "sillage": _scaled(_float(row.get("sillage_avg", "")), 4),
        "image_url": IMAGE_URL.format(id=perfume_id),
        "perfume_url": url,
    }


def open_csv(path: str) -> TextIO:
    """The CSV itself, or perfumes.csv inside the zip Kaggle downloads."""
    path = os.path.expanduser(path)
    if not os.path.isfile(path):
        raise ImportError_(f"No file at {path}")
    if zipfile.is_zipfile(path):
        archive = zipfile.ZipFile(path)
        if CSV_NAME not in archive.namelist():
            raise ImportError_(f"{path} has no {CSV_NAME} (is it the {DATASET} download?)")
        return io.TextIOWrapper(archive.open(CSV_NAME), encoding="utf-8", newline="")
    return open(path, encoding="utf-8", newline="")


def read_rows(f: TextIO) -> Iterator[Dict[str, str]]:
    csv.field_size_limit(min(sys.maxsize, 2**31 - 1))
    reader = csv.DictReader(f)
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
    if missing:
        raise ImportError_(f"The CSV is missing columns {sorted(missing)}; is it the {DATASET} perfumes.csv?")
    return iter(reader)


def select(rows: Iterable[Dict[str, str]], min_votes: int, limit: Optional[int], include_description: bool):
    """Mapped rows with at least min_votes ratings, plus counts of what was left out."""
    kept: List[Dict[str, Any]] = []
    stats = {"read": 0, "unusable": 0, "below_min_votes": 0}
    for row in rows:
        stats["read"] += 1
        perfume = row_to_perfume(row, include_description)
        if perfume is None:
            stats["unusable"] += 1
        elif perfume["votes"] < min_votes:
            stats["below_min_votes"] += 1
        else:
            kept.append(perfume)
            if limit is not None and len(kept) >= limit:
                break
    return kept, stats


def payload_mb(perfumes: List[Dict[str, Any]]) -> float:
    return sum(len(json.dumps(p, ensure_ascii=False).encode("utf-8")) for p in perfumes) / 1_000_000


def make_client():
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_KEY") or os.getenv("SUPABASE_KEY")
    if not url or not key:
        raise ImportError_("--write needs SUPABASE_URL and SUPABASE_SERVICE_KEY (or SUPABASE_KEY) in the environment or .env")
    try:
        from supabase import create_client
    except ImportError as e:
        raise ImportError_(
            f"This Python can't load the supabase package ({e}). Install the project's packages first: "
            "python -m pip install -r requirements.txt"
        ) from e
    return create_client(url, key)


def count_rows(client) -> int:
    return client.table("perfumes").select("id", count="exact", head=True).execute().count or 0


def write(client, perfumes: List[Dict[str, Any]], batch_size: int, update_existing: bool, start_at: int = 0,
          out=print) -> int:
    """
    Send the rows in batches, keyed on perfume_url. Stops at the first failed batch and says
    where to resume; a batch that already went in is never sent twice in one run.
    Returns how many rows the table gained.
    """
    before = count_rows(client)
    total = len(perfumes)
    for start in range(start_at, total, batch_size):
        batch = perfumes[start:start + batch_size]
        try:
            client.table("perfumes").upsert(
                batch,
                on_conflict="perfume_url",
                ignore_duplicates=not update_existing,
                returning="minimal",
            ).execute()
        except Exception as e:
            raise ImportError_(
                f"Batch starting at row {start} failed: {e}. Rows before it are saved; "
                f"rerun with --start-at {start} to continue."
            ) from e
        out(f"  sent {min(start + batch_size, total):,} / {total:,}")
    after = count_rows(client)
    return after - before


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=f"Import the Kaggle {DATASET} dataset into the perfumes table.")
    p.add_argument("file", help="perfumes.csv, or the fragrantica-perfumes.zip Kaggle downloads")
    p.add_argument("--min-votes", type=int, default=0, help="only perfumes with at least this many ratings (default 0: all)")
    p.add_argument("--limit", type=int, help="stop after this many perfumes")
    p.add_argument("--no-descriptions", action="store_true", help="leave descriptions out (saves most of the space)")
    p.add_argument("--write", action="store_true", help="save to Supabase (without it, nothing is sent)")
    p.add_argument("--update-existing", action="store_true", help="overwrite rows already in the table")
    p.add_argument("--batch-size", type=int, default=500)
    p.add_argument("--start-at", type=int, default=0, help="resume a --write run from this row")
    args = p.parse_args(argv)

    try:
        with open_csv(args.file) as f:
            perfumes, stats = select(read_rows(f), args.min_votes, args.limit, not args.no_descriptions)
    except ImportError_ as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2

    print(f"Read {stats['read']:,} rows: {len(perfumes):,} to import, "
          f"{stats['below_min_votes']:,} below {args.min_votes} ratings, {stats['unusable']:,} unusable.")
    with_notes = sum(1 for x in perfumes if x["notes_top"] or x["notes_middle"] or x["notes_base"])
    print(f"With notes: {with_notes:,}; with a year: {sum(1 for x in perfumes if x['release_year']):,}; "
          f"with a rating: {sum(1 for x in perfumes if x['rating'] is not None):,}.")
    print(f"Data to send: about {payload_mb(perfumes):,.0f} MB (the table takes more, with its indexes).")
    for sample in perfumes[:3]:
        print(json.dumps({**sample, "description": (sample["description"] or "")[:80] or None}, ensure_ascii=False))

    if not args.write:
        print("Dry run: nothing was sent. Add --write to save these to Supabase.")
        return 0

    try:
        client = make_client()
        print(f"Writing {len(perfumes):,} perfumes in batches of {args.batch_size}...")
        started = time.time()
        gained = write(client, perfumes, args.batch_size, args.update_existing, args.start_at)
    except ImportError_ as e:
        print(f"❌ {e}", file=sys.stderr)
        return 1
    print(f"✅ Done in {time.time() - started:.0f} s: the table gained {gained:,} perfumes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
