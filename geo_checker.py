#!/usr/bin/env python3
"""
geo_checker.py — GEO/SEO readiness checker (Python, stdlib only).

Checks a web page (URL or local HTML file) for the signals that matter to
classic search engines *and* to generative engines (AI answer systems that
cite sources). This is the Python companion to my JavaScript SEO·GEO Audit
Toolkit: same checks, rewritten in Python so the logic is portable to
scripts, CI jobs and cron audits without a browser.

Usage:
    python3 geo_checker.py https://example.com/page
    python3 geo_checker.py path/to/page.html
    python3 geo_checker.py page.html --json
    python3 geo_checker.py https://example.com --fail-under 70

Exit codes: 0 = ran (and score >= --fail-under if given), 1 = score below
threshold, 2 = could not fetch/read the target.
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser

USER_AGENT = "geo-checker/1.0 (+https://github.com/beingcrazyasalways/python-geo-checker)"
FETCH_TIMEOUT = 15  # seconds


# ---------------------------------------------------------------------------
# HTML extraction
# ---------------------------------------------------------------------------

@dataclass
class PageData:
    """Everything the checks need, extracted in one parser pass."""
    title: str = ""
    lang: str = ""
    metas: dict = field(default_factory=dict)      # name/property -> content
    canonical: str = ""
    headings: list = field(default_factory=list)    # [(level, text), ...]
    images_total: int = 0
    images_with_alt: int = 0
    jsonld_blocks: list = field(default_factory=list)  # raw strings
    links: list = field(default_factory=list)       # hrefs
    text_len: int = 0


class PageParser(HTMLParser):
    """Single-pass extractor. Deliberately forgiving: real-world HTML is
    messy, so we collect what we can and let the checks judge it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.data = PageData()
        self._in_title = False
        self._heading_level = None
        self._heading_text = []
        self._in_jsonld = False
        self._jsonld_text = []
        self._skip_depth = 0  # inside script/style (non-JSON-LD)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.data.lang = a.get("lang", "")
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = a.get("name") or a.get("property") or a.get("http-equiv")
            if key and "content" in a:
                self.data.metas[key.lower()] = a["content"]
        elif tag == "link":
            if a.get("rel", "").lower() == "canonical":
                self.data.canonical = a.get("href", "")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading_level = int(tag[1])
            self._heading_text = []
        elif tag == "img":
            self.data.images_total += 1
            if a.get("alt", "").strip():
                self.data.images_with_alt += 1
        elif tag == "a":
            if a.get("href"):
                self.data.links.append(a["href"])
        elif tag == "script":
            if a.get("type", "").lower() == "application/ld+json":
                self._in_jsonld = True
                self._jsonld_text = []
            else:
                self._skip_depth += 1
        elif tag == "style":
            self._skip_depth += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._heading_level:
            text = " ".join("".join(self._heading_text).split())
            self.data.headings.append((self._heading_level, text))
            self._heading_level = None
        elif tag == "script":
            if self._in_jsonld:
                self.data.jsonld_blocks.append("".join(self._jsonld_text))
                self._in_jsonld = False
            elif self._skip_depth:
                self._skip_depth -= 1
        elif tag == "style" and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data):
        if self._in_title:
            self.data.title += data
        elif self._in_jsonld:
            self._jsonld_text.append(data)
        elif self._heading_level:
            self._heading_text.append(data)
        if not self._skip_depth and not self._in_jsonld:
            self.data.text_len += len(data.strip())


def parse_html(html: str) -> PageData:
    parser = PageParser()
    parser.feed(html)
    parser.close()
    parser.data.title = " ".join(parser.data.title.split())
    return parser.data


# ---------------------------------------------------------------------------
# Checks. Each returns (points_awarded, max_points, status, detail).
# status: "pass" | "warn" | "fail"
# ---------------------------------------------------------------------------

def check_title(d: PageData):
    t = d.title
    if not t:
        return 0, 10, "fail", "No <title> found"
    if len(t) < 15:
        return 5, 10, "warn", f"Title is short ({len(t)} chars): {t!r}"
    if len(t) > 65:
        return 7, 10, "warn", f"Title is long ({len(t)} chars, may truncate): {t!r}"
    return 10, 10, "pass", f"Title OK ({len(t)} chars): {t!r}"


def check_meta_description(d: PageData):
    desc = d.metas.get("description", "").strip()
    if not desc:
        return 0, 10, "fail", "No meta description"
    if len(desc) < 70:
        return 5, 10, "warn", f"Meta description short ({len(desc)} chars)"
    if len(desc) > 165:
        return 7, 10, "warn", f"Meta description long ({len(desc)} chars, may truncate)"
    return 10, 10, "pass", f"Meta description OK ({len(desc)} chars)"


def check_canonical(d: PageData):
    if not d.canonical:
        return 0, 8, "fail", "No canonical link"
    if not d.canonical.startswith(("http://", "https://")):
        return 4, 8, "warn", f"Canonical is relative: {d.canonical}"
    return 8, 8, "pass", f"Canonical: {d.canonical}"


def check_open_graph(d: PageData):
    wanted = ["og:title", "og:description", "og:image", "og:url", "og:type"]
    present = [k for k in wanted if d.metas.get(k)]
    pts = round(10 * len(present) / len(wanted))
    missing = [k for k in wanted if k not in present]
    if not missing:
        return pts, 10, "pass", "All core Open Graph tags present"
    if present:
        return pts, 10, "warn", f"Missing Open Graph: {', '.join(missing)}"
    return 0, 10, "fail", "No Open Graph tags (weak social/AI previews)"


def check_jsonld(d: PageData):
    if not d.jsonld_blocks:
        return 0, 12, "fail", "No JSON-LD structured data (generative engines rely on it)"
    valid_types = []
    invalid = 0
    for block in d.jsonld_blocks:
        try:
            parsed = json.loads(block)
        except json.JSONDecodeError:
            invalid += 1
            continue
        items = parsed if isinstance(parsed, list) else [parsed]
        for item in items:
            if isinstance(item, dict) and item.get("@type"):
                valid_types.append(str(item["@type"]))
    if invalid and not valid_types:
        return 2, 12, "fail", f"{invalid} JSON-LD block(s), all invalid JSON"
    if invalid:
        return 8, 12, "warn", f"JSON-LD types {valid_types}; {invalid} invalid block(s)"
    if not valid_types:
        return 6, 12, "warn", "JSON-LD present but no @type found"
    return 12, 12, "pass", f"JSON-LD valid, types: {', '.join(sorted(set(valid_types)))}"


def check_robots_meta(d: PageData):
    robots = d.metas.get("robots", "").lower()
    if "noindex" in robots:
        return 0, 8, "fail", f"robots meta blocks indexing: {robots!r}"
    if "nofollow" in robots:
        return 5, 8, "warn", f"robots meta restricts following: {robots!r}"
    return 8, 8, "pass", "No indexing block in robots meta"


def check_headings(d: PageData):
    if not d.headings:
        return 0, 10, "fail", "No headings found"
    h1s = [t for lvl, t in d.headings if lvl == 1]
    pts, notes = 10, []
    if len(h1s) == 0:
        pts -= 5
        notes.append("no H1")
    elif len(h1s) > 1:
        pts -= 3
        notes.append(f"{len(h1s)} H1s (prefer one)")
    # Skipped levels hurt outline extraction by AI readers.
    prev = 0
    for lvl, _ in d.headings:
        if prev and lvl > prev + 1:
            pts -= 2
            notes.append(f"heading level jumps H{prev} -> H{lvl}")
            break
        prev = lvl
    empty = [lvl for lvl, t in d.headings if not t]
    if empty:
        pts -= 2
        notes.append(f"{len(empty)} empty heading(s)")
    pts = max(pts, 0)
    status = "pass" if pts == 10 else ("warn" if pts >= 5 else "fail")
    detail = f"{len(d.headings)} headings, {len(h1s)} H1"
    if notes:
        detail += "; " + "; ".join(notes)
    return pts, 10, status, detail


def check_image_alt(d: PageData):
    if d.images_total == 0:
        return 8, 8, "pass", "No images (nothing to caption)"
    coverage = d.images_with_alt / d.images_total
    pts = round(8 * coverage)
    detail = f"{d.images_with_alt}/{d.images_total} images have alt text"
    if coverage == 1:
        return pts, 8, "pass", detail
    if coverage >= 0.7:
        return pts, 8, "warn", detail
    return pts, 8, "fail", detail + " (AI readers can't see uncaptioned images)"


def check_lang(d: PageData):
    if d.lang:
        return 4, 4, "pass", f"html lang={d.lang!r}"
    return 0, 4, "warn", "No lang attribute on <html>"


def check_content_depth(d: PageData):
    # Generative engines cite pages with real, extractable substance.
    if d.text_len >= 3000:
        return 10, 10, "pass", f"Substantial extractable text ({d.text_len} chars)"
    if d.text_len >= 1200:
        return 7, 10, "warn", f"Moderate text depth ({d.text_len} chars)"
    if d.text_len >= 300:
        return 4, 10, "warn", f"Thin content ({d.text_len} chars)"
    return 1, 10, "fail", f"Almost no extractable text ({d.text_len} chars) — JS-rendered?"


def check_discovery(base_url, fetch):
    """Site-level discovery: sitemap.xml, robots.txt, llms.txt.
    Only meaningful for http(s) targets; fetch(url) -> (status, body)."""
    if not base_url:
        return 0, 10, "warn", "Skipped (local file — no site root to probe)"
    root = urllib.parse.urljoin(base_url, "/")
    found, notes = 0, []
    for name, pts in (("sitemap.xml", 4), ("robots.txt", 3), ("llms.txt", 3)):
        status, body = fetch(root + name)
        if status == 200 and body.strip():
            found += pts
            notes.append(f"{name} ✓")
        else:
            notes.append(f"{name} ✗ ({status or 'unreachable'})")
    status = "pass" if found == 10 else ("warn" if found >= 4 else "fail")
    return found, 10, status, "; ".join(notes)


CHECKS = [
    ("Title", check_title),
    ("Meta description", check_meta_description),
    ("Canonical URL", check_canonical),
    ("Open Graph", check_open_graph),
    ("Structured data (JSON-LD)", check_jsonld),
    ("Robots meta", check_robots_meta),
    ("Heading structure", check_headings),
    ("Image alt coverage", check_image_alt),
    ("Language attribute", check_lang),
    ("Content depth", check_content_depth),
]


def run_checks(data: PageData, base_url=None, fetch=None):
    results = []
    for name, fn in CHECKS:
        pts, max_pts, status, detail = fn(data)
        results.append({"check": name, "score": pts, "max": max_pts,
                        "status": status, "detail": detail})
    pts, max_pts, status, detail = check_discovery(base_url, fetch)
    results.append({"check": "Site discovery (sitemap/robots/llms)",
                    "score": pts, "max": max_pts, "status": status,
                    "detail": detail})
    total = sum(r["score"] for r in results)
    maximum = sum(r["max"] for r in results)
    return results, total, maximum


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def fetch_url(url):
    """Returns (status, body_text). Never raises: network problems are a
    finding, not a crash."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.status, resp.read().decode(charset, errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, ""


def load_target(target):
    """Returns (html, base_url or None). Raises ValueError on hard failure."""
    if target.startswith(("http://", "https://")):
        status, body = fetch_url(target)
        if status != 200 or not body:
            raise ValueError(f"Could not fetch {target} (HTTP {status or 'network error'})")
        return body, target
    with open(target, "r", encoding="utf-8", errors="replace") as f:
        return f.read(), None


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

ICONS = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}


def grade(percent):
    if percent >= 90:
        return "A — citation-ready"
    if percent >= 75:
        return "B — strong, small gaps"
    if percent >= 55:
        return "C — visible to search, weak for AI citation"
    if percent >= 35:
        return "D — major gaps"
    return "F — effectively invisible"


def render_text(target, results, total, maximum):
    percent = round(100 * total / maximum) if maximum else 0
    lines = [
        f"GEO/SEO readiness — {target}",
        f"Score: {total}/{maximum} ({percent}%)  Grade: {grade(percent)}",
        "-" * 72,
    ]
    for r in results:
        lines.append(f"[{ICONS[r['status']]}] {r['check']:<36} {r['score']:>2}/{r['max']:<2}  {r['detail']}")
    lines.append("-" * 72)
    fixes = [r for r in results if r["status"] != "pass"]
    if fixes:
        lines.append("Fix first:")
        for r in sorted(fixes, key=lambda x: x["max"] - x["score"], reverse=True):
            lines.append(f"  - {r['check']}: {r['detail']}")
    else:
        lines.append("No fixes needed. Ship it.")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="GEO/SEO readiness checker (stdlib only)")
    ap.add_argument("target", help="URL (http/https) or path to an HTML file")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of text")
    ap.add_argument("--fail-under", type=int, default=None, metavar="PCT",
                    help="exit 1 if score percent is below PCT (CI gate)")
    args = ap.parse_args(argv)

    try:
        html, base_url = load_target(args.target)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    data = parse_html(html)
    results, total, maximum = run_checks(data, base_url, fetch_url)
    percent = round(100 * total / maximum) if maximum else 0

    if args.json:
        print(json.dumps({
            "target": args.target, "score": total, "max": maximum,
            "percent": percent, "grade": grade(percent), "checks": results,
        }, indent=2))
    else:
        print(render_text(args.target, results, total, maximum))

    if args.fail_under is not None and percent < args.fail_under:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
