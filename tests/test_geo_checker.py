#!/usr/bin/env python3
"""Tests for geo_checker.py — stdlib unittest, no network required.

Run:  python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import geo_checker as gc

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def load(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return f.read()


class TestParsing(unittest.TestCase):
    def test_good_fixture_extraction(self):
        d = gc.parse_html(load("good.html"))
        self.assertEqual(d.lang, "en")
        self.assertTrue(d.title.startswith("ASN Finserv"))
        self.assertEqual(d.canonical, "https://example.com/")
        self.assertEqual(d.metas["og:type"], "website")
        self.assertEqual(d.images_total, 2)
        self.assertEqual(d.images_with_alt, 2)
        self.assertEqual(len(d.jsonld_blocks), 1)
        levels = [lvl for lvl, _ in d.headings]
        self.assertEqual(levels, [1, 2, 2, 2])

    def test_bad_fixture_extraction(self):
        d = gc.parse_html(load("bad.html"))
        self.assertEqual(d.title, "Hi")
        self.assertEqual(d.lang, "")
        self.assertEqual(d.images_with_alt, 0)


class TestChecks(unittest.TestCase):
    def setUp(self):
        self.good = gc.parse_html(load("good.html"))
        self.bad = gc.parse_html(load("bad.html"))

    def test_title(self):
        self.assertEqual(gc.check_title(self.good)[2], "pass")
        self.assertEqual(gc.check_title(self.bad)[2], "warn")  # "Hi" is short
        empty = gc.PageData()
        self.assertEqual(gc.check_title(empty), (0, 10, "fail", "No <title> found"))

    def test_meta_description(self):
        self.assertEqual(gc.check_meta_description(self.good)[2], "pass")
        self.assertEqual(gc.check_meta_description(self.bad)[2], "fail")

    def test_canonical(self):
        self.assertEqual(gc.check_canonical(self.good)[2], "pass")
        self.assertEqual(gc.check_canonical(self.bad)[2], "fail")
        rel = gc.PageData(canonical="/page")
        self.assertEqual(gc.check_canonical(rel)[2], "warn")

    def test_open_graph(self):
        pts, _, status, _ = gc.check_open_graph(self.good)
        self.assertEqual((pts, status), (10, "pass"))
        self.assertEqual(gc.check_open_graph(self.bad)[2], "fail")

    def test_jsonld_valid(self):
        pts, _, status, detail = gc.check_jsonld(self.good)
        self.assertEqual((pts, status), (12, "pass"))
        self.assertIn("FinancialService", detail)

    def test_jsonld_invalid(self):
        self.assertEqual(gc.check_jsonld(self.bad)[2], "fail")

    def test_jsonld_list_form(self):
        d = gc.PageData(jsonld_blocks=[json.dumps([
            {"@type": "WebSite"}, {"@type": "Person"}])])
        pts, _, status, detail = gc.check_jsonld(d)
        self.assertEqual((pts, status), (12, "pass"))
        self.assertIn("Person", detail)

    def test_robots_noindex(self):
        d = gc.PageData(metas={"robots": "noindex, nofollow"})
        self.assertEqual(gc.check_robots_meta(d)[2], "fail")
        self.assertEqual(gc.check_robots_meta(self.good)[2], "pass")

    def test_headings(self):
        self.assertEqual(gc.check_headings(self.good)[2], "pass")
        # bad.html: single H3, no H1 -> fail or low warn
        pts, _, status, detail = gc.check_headings(self.bad)
        self.assertIn("no H1", detail)
        self.assertLessEqual(pts, 5)

    def test_heading_level_jump(self):
        d = gc.PageData(headings=[(1, "A"), (3, "B")])
        _, _, _, detail = gc.check_headings(d)
        self.assertIn("jumps", detail)

    def test_image_alt(self):
        self.assertEqual(gc.check_image_alt(self.good)[2], "pass")
        self.assertEqual(gc.check_image_alt(self.bad)[2], "fail")
        self.assertEqual(gc.check_image_alt(gc.PageData())[2], "pass")  # no images

    def test_lang(self):
        self.assertEqual(gc.check_lang(self.good)[2], "pass")
        self.assertEqual(gc.check_lang(self.bad)[2], "warn")

    def test_content_depth(self):
        self.assertEqual(gc.check_content_depth(self.good)[2], "pass")
        self.assertEqual(gc.check_content_depth(self.bad)[2], "fail")


class TestDiscovery(unittest.TestCase):
    def test_local_file_skips(self):
        pts, _, status, _ = gc.check_discovery(None, gc.fetch_url)
        self.assertEqual((pts, status), (0, "warn"))

    def test_fake_fetch(self):
        def fake(url):
            return (200, "content") if url.endswith(("sitemap.xml", "robots.txt")) else (404, "")
        pts, max_pts, status, detail = gc.check_discovery("https://example.com/x", fake)
        self.assertEqual(pts, 7)          # sitemap 4 + robots 3, llms missing
        self.assertEqual(max_pts, 10)
        self.assertIn("llms.txt ✗", detail)


class TestScoringAndCli(unittest.TestCase):
    def test_good_scores_high_bad_scores_low(self):
        for name, lo, hi in (("good.html", 85, 100), ("bad.html", 0, 35)):
            d = gc.parse_html(load(name))
            _, total, maximum = gc.run_checks(d, None, gc.fetch_url)
            pct = round(100 * total / maximum)
            self.assertTrue(lo <= pct <= hi, f"{name} scored {pct}%")

    def test_cli_json_and_exit_codes(self):
        import io
        from contextlib import redirect_stdout
        good = os.path.join(FIXTURES, "good.html")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = gc.main([good, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertGreaterEqual(payload["percent"], 85)
        self.assertEqual(len(payload["checks"]), 11)

        bad = os.path.join(FIXTURES, "bad.html")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(gc.main([bad, "--fail-under", "50"]), 1)

    def test_cli_missing_file(self):
        self.assertEqual(gc.main(["/nonexistent/page.html"]), 2)


if __name__ == "__main__":
    unittest.main()
