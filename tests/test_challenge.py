"""
Cloudflare challenge detection, the diagnostic endpoint and the API's errors, with mocked
responses only: these tests make no network requests.

Run with: python -m unittest discover tests
"""

import os
import unittest
from unittest import mock

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.placeholder")

import requests  # noqa: E402
from requests.structures import CaseInsensitiveDict  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import api.main as main  # noqa: E402
from scraper import scrape  # noqa: E402
from scraper.scrape import FragranticaChallengeError, FragranticaScraper, is_cloudflare_challenge  # noqa: E402
from utils.auth import get_current_user, verify_admin  # noqa: E402

PERFUME_URL = "https://www.fragrantica.com/perfume/Dior/Sauvage-31861.html"

# The shape of the page Fragrantica served on 2026-12-16 (403, cf-mitigated: challenge)
CHALLENGE_HTML = """<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title>
<meta http-equiv="refresh" content="360"></head><body><div class="main-wrapper" role="main">
<div class="main-content"><noscript>Enable JavaScript and cookies to continue</noscript></div></div>
<script>(function(){window._cf_chl_opt={cvId: '3',cZone: 'www.fragrantica.com',cType: 'managed',
cRay: 'a6ad67b55e296b9e',cH: 'secret-looking-token'};}());</script></body></html>"""

# A real perfume page also loads a Cloudflare script; that must not count as a challenge
PERFUME_HTML = """<!DOCTYPE html><html><head><title>Sauvage Dior cologne - a fragrance for men 2015</title>
<meta property="og:title" content="Sauvage Dior cologne - a fragrance for men 2015"></head>
<body><div id="main-content"><h1 itemprop="name">Sauvage Dior for men</h1>
<p>Sauvage by Dior is a Aromatic Fougere fragrance for men.</p></div>
<script>var u='/cdn-cgi/challenge-platform/scripts/jsd/main.js?ray=a6ad68466ce67248';</script></body></html>"""


def response(status, body="", headers=None, url=PERFUME_URL):
    r = requests.Response()
    r.status_code = status
    r.headers = CaseInsensitiveDict({"content-type": "text/html; charset=UTF-8", "server": "cloudflare", **(headers or {})})
    r._content = body.encode("utf-8")
    r.encoding = "utf-8"
    r.url = url
    return r


def challenge(url=PERFUME_URL):
    return response(403, CHALLENGE_HTML, {"cf-mitigated": "challenge", "cf-ray": "a6ad67b55e296b9e-SIN",
                                          "set-cookie": "__cf_bm=SECRETCOOKIE; path=/"}, url)


def no_sleep(test):
    return mock.patch.object(scrape.time, "sleep", lambda *_: None)(test)


class Detection(unittest.TestCase):
    def test_403_with_cf_mitigated_challenge_is_a_challenge(self):
        self.assertTrue(is_cloudflare_challenge(challenge()))

    def test_challenge_markup_counts_even_without_the_header(self):
        self.assertTrue(is_cloudflare_challenge(response(200, CHALLENGE_HTML)))

    def test_a_real_page_and_a_plain_403_are_not_challenges(self):
        self.assertFalse(is_cloudflare_challenge(response(200, PERFUME_HTML)))
        self.assertFalse(is_cloudflare_challenge(response(403, "<html><title>Forbidden</title></html>")))
        self.assertFalse(is_cloudflare_challenge(response(200, "Just a moment...", {"content-type": "text/plain"})))


class Scraper(unittest.TestCase):
    def setUp(self):
        self.s = FragranticaScraper()

    @no_sleep
    def test_a_normal_page_is_fetched_and_parsed(self):
        with mock.patch.object(self.s.session, "get", return_value=response(200, PERFUME_HTML)) as get:
            soup = self.s._get_page(PERFUME_URL)
        self.assertIsNotNone(soup)
        self.assertEqual(soup.find("h1").get_text(), "Sauvage Dior for men")
        self.assertEqual(get.call_count, 1)

    @no_sleep
    def test_a_challenge_stops_at_once_and_is_not_retried(self):
        with mock.patch.object(self.s.session, "get", return_value=challenge()) as get:
            with self.assertRaises(FragranticaChallengeError) as caught:
                self.s._get_page(PERFUME_URL)
        self.assertEqual(get.call_count, 1)  # one request, no retry
        e = caught.exception
        self.assertEqual((e.url, e.status_code, e.cf_ray), (PERFUME_URL, 403, "a6ad67b55e296b9e-SIN"))
        self.assertIn("Cloudflare JavaScript challenge", str(e))
        self.assertNotIn("SECRETCOOKIE", str(e))

    @no_sleep
    def test_a_plain_403_keeps_its_old_behaviour(self):
        with mock.patch.object(self.s.session, "get", return_value=response(403, "<html>Forbidden</html>")) as get:
            self.assertIsNone(self.s._get_page(PERFUME_URL))
        self.assertEqual(get.call_count, 1)

    @no_sleep
    def test_challenge_html_is_never_parsed_as_a_perfume(self):
        with mock.patch.object(self.s.session, "get", return_value=response(200, CHALLENGE_HTML)):
            with self.assertRaises(FragranticaChallengeError):
                self.s.extract_perfume_details(PERFUME_URL)

    @no_sleep
    def test_scrape_by_url_stops_after_the_homepage_challenge(self):
        with mock.patch.object(self.s.session, "get", return_value=challenge(self.s.base_url)) as get:
            with self.assertRaises(FragranticaChallengeError):
                self.s.scrape_perfume_by_url(PERFUME_URL, save_to_file=False)
        self.assertEqual(get.call_count, 1)  # the perfume page was never requested

    @no_sleep
    def test_brand_list_request_raises_on_a_challenge(self):
        with mock.patch.object(self.s, "_extract_designer_id", return_value=123), \
             mock.patch.object(self.s.session, "post", return_value=challenge(self.s.base_url + "/ajax.php")) as post:
            with self.assertRaises(FragranticaChallengeError):
                self.s.get_brand_perfumes_urls("Sospiro", 3)
        self.assertEqual(post.call_count, 1)

    @no_sleep
    def test_brand_scrape_still_works_on_normal_pages(self):
        listing = response(200, '<a href="/perfume/Dior/Sauvage-31861.html">Sauvage</a>')
        with mock.patch.object(self.s.session, "get", return_value=response(200, "<html><title>Fragrantica</title></html>")), \
             mock.patch.object(self.s, "_extract_designer_id", return_value=160), \
             mock.patch.object(self.s.session, "post", return_value=listing), \
             mock.patch.object(self.s, "extract_perfume_details", return_value={"name": "Sauvage", "brand": "Dior"}):
            result = self.s.scrape_by_brand("Dior", 1, save_to_file=False)
        self.assertEqual(result, [{"name": "Sauvage", "brand": "Dior"}])


class Diagnose(unittest.TestCase):
    def test_reports_a_challenge_with_safe_fields_only(self):
        s = FragranticaScraper()
        with mock.patch.object(s.session, "get", return_value=challenge()) as get:
            d = s.diagnose(PERFUME_URL)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs.get("allow_redirects"), True)
        self.assertEqual((d["status"], d["verdict"], d["cf_mitigated"]), (403, "cloudflare_challenge", "challenge"))
        self.assertEqual(d["page_title"], "Just a moment...")
        self.assertEqual(d["content_type"], "text/html; charset=UTF-8")
        flat = repr(d)
        for secret in ("SECRETCOOKIE", "set-cookie", "secret-looking-token", "_cf_chl_opt", "Authorization", "User-Agent"):
            self.assertNotIn(secret, flat)
        self.assertLessEqual(len(d["preview"]), 300)

    def test_reports_a_real_perfume_page(self):
        s = FragranticaScraper()
        with mock.patch.object(s.session, "get", return_value=response(200, PERFUME_HTML, url=PERFUME_URL + "?utm=x#y")):
            d = s.diagnose(PERFUME_URL)
        self.assertEqual(d["verdict"], "perfume_page")
        self.assertEqual(d["og_title"], "Sauvage Dior cologne - a fragrance for men 2015")
        self.assertEqual(d["final_url"], PERFUME_URL)  # query and fragment dropped
        self.assertNotIn("cdn-cgi", d["preview"])

    def test_a_network_error_is_reported_not_retried(self):
        s = FragranticaScraper()
        with mock.patch.object(s.session, "get", side_effect=requests.exceptions.ConnectTimeout("timed out")) as get:
            d = s.diagnose(PERFUME_URL)
        self.assertEqual(get.call_count, 1)
        self.assertIn("ConnectTimeout", d["error"])


USER = {"id": "user-1", "email": "owner@example.com"}


class Api(unittest.TestCase):
    def setUp(self):
        main.app.dependency_overrides = {verify_admin: lambda: USER, get_current_user: lambda: USER}
        self.client = TestClient(main.app)

    def tearDown(self):
        main.app.dependency_overrides = {}

    def blocked(self, *_args, **_kwargs):
        raise FragranticaChallengeError(PERFUME_URL, 403, "a6ad67b55e296b9e-SIN")

    def test_scrape_url_reports_a_challenge_clearly(self):
        with mock.patch.object(main, "scrape_fragrantica_by_url", self.blocked), \
             mock.patch.object(main, "insert_perfumes_batch") as insert:
            r = self.client.post("/scrape/url", json={"perfume_url": PERFUME_URL})
        self.assertEqual(r.status_code, 502)
        body = r.json()
        self.assertEqual(body["error"], "cloudflare_challenge")
        self.assertIn("Cloudflare JavaScript challenge", body["detail"])
        self.assertEqual((body["scraped_count"], body["inserted_count"]), (0, 0))
        insert.assert_not_called()

    def test_scrape_brand_reports_a_challenge_clearly(self):
        with mock.patch.object(main, "scrape_fragrantica_by_brand", self.blocked):
            r = self.client.post("/scrape/brand", json={"brand_name": "Sospiro", "limit": 3})
        self.assertEqual((r.status_code, r.json()["error"]), (502, "cloudflare_challenge"))

    def test_scrape_and_scrape_brands_report_a_challenge_too(self):
        with mock.patch.object(main, "scrape_fragrantica", self.blocked):
            self.assertEqual(self.client.post("/scrape", json={"limit": 1}).status_code, 502)
        with mock.patch.object(main, "scrape_fragrantica_brands", self.blocked):
            self.assertEqual(self.client.post("/scrape/brands", json={"brands": ["Dior"]}).status_code, 502)

    def test_successful_scrape_and_supabase_insert_are_unchanged(self):
        perfume = {"name": "Sauvage", "brand": "Dior", "perfume_url": PERFUME_URL}

        async def insert(rows):
            return len(rows)

        with mock.patch.object(main, "scrape_fragrantica_by_url", return_value=perfume), \
             mock.patch.object(main, "insert_perfumes_batch", side_effect=insert) as ins:
            r = self.client.post("/scrape/url", json={"perfume_url": PERFUME_URL})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "success")
        self.assertEqual((r.json()["scraped_count"], r.json()["inserted_count"]), (1, 1))
        ins.assert_called_once_with([perfume])

    def test_nothing_scraped_is_not_reported_as_success(self):
        with mock.patch.object(main, "scrape_fragrantica_by_url", return_value=None):
            self.assertEqual(self.client.post("/scrape/url", json={"perfume_url": PERFUME_URL}).json()["status"], "error")
        with mock.patch.object(main, "scrape_fragrantica_by_brand", return_value=[]):
            self.assertEqual(self.client.post("/scrape/brand", json={"brand_name": "Dior"}).json()["status"], "warning")

    def test_diagnostics_returns_the_one_response(self):
        report = {"status": 403, "verdict": "cloudflare_challenge", "cf_mitigated": "challenge"}
        with mock.patch.object(FragranticaScraper, "diagnose", return_value=report) as diag:
            r = self.client.get("/diagnostics/fragrantica", params={"url": PERFUME_URL})
        self.assertEqual((r.status_code, r.json()), (200, report))
        diag.assert_called_once_with(PERFUME_URL)

    def test_diagnostics_only_accepts_fragrantica_pages(self):
        for bad in ("http://www.fragrantica.com/", "https://evil.example/", "https://www.fragrantica.com.evil.example/",
                    "https://user@www.fragrantica.com/", "https://www.fragrantica.com:8443/", "file:///etc/passwd"):
            with mock.patch.object(FragranticaScraper, "diagnose") as diag:
                self.assertEqual(self.client.get("/diagnostics/fragrantica", params={"url": bad}).status_code, 400, bad)
                diag.assert_not_called()

    def test_diagnostics_can_be_limited_to_admin_accounts(self):
        with mock.patch.dict(os.environ, {"DIAGNOSTICS_ADMIN_EMAILS": "someone-else@example.com"}), \
             mock.patch.object(FragranticaScraper, "diagnose") as diag:
            self.assertEqual(self.client.get("/diagnostics/fragrantica").status_code, 403)
            diag.assert_not_called()
        with mock.patch.dict(os.environ, {"DIAGNOSTICS_ADMIN_EMAILS": " Owner@Example.com "}), \
             mock.patch.object(FragranticaScraper, "diagnose", return_value={"status": 200}):
            self.assertEqual(self.client.get("/diagnostics/fragrantica").status_code, 200)

    def test_diagnostics_and_scraping_need_sign_in(self):
        main.app.dependency_overrides = {}
        with mock.patch.object(FragranticaScraper, "diagnose") as diag:
            self.assertEqual(self.client.get("/diagnostics/fragrantica").status_code, 401)
            diag.assert_not_called()
        self.assertEqual(self.client.post("/scrape/url", json={"perfume_url": PERFUME_URL}).status_code, 401)

    def test_existing_read_endpoints_still_work(self):
        async def count():
            return 7

        async def all_perfumes(limit=100, offset=0):
            return [{"id": "1", "name": "Sauvage", "brand": "Dior", "notes_top": [], "notes_middle": [], "notes_base": [],
                     "created_at": "2026-12-16T00:00:00Z"}]

        with mock.patch.object(main, "get_perfume_count", side_effect=count), \
             mock.patch.object(main, "get_all_perfumes", side_effect=all_perfumes):
            self.assertEqual(self.client.get("/health").json()["perfumes_count"], 7)
            self.assertEqual(self.client.get("/stats").status_code, 200)
            r = self.client.get("/perfumes")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["perfumes"][0]["name"], "Sauvage")
        self.assertEqual(self.client.get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
