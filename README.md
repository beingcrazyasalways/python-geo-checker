# python-geo-checker

A GEO/SEO readiness checker in pure-stdlib Python: point it at a URL or an
HTML file and it scores how well the page can be found, understood and
*cited* — by classic search engines and by generative engines (AI answer
systems) alike.

This is the Python companion to my
[SEO·GEO Audit Toolkit](https://github.com/beingcrazyasalways/seo-geo-audit-toolkit):
same checks, rewritten in Python so the audit runs in scripts, cron jobs and
CI without a browser.

## Checks (100 points)

| Check | Pts | Why it matters |
|---|---|---|
| Title | 10 | First relevance signal; length guards truncation |
| Meta description | 10 | The snippet humans and AI summaries quote |
| Canonical URL | 8 | One authoritative URL per page |
| Open Graph | 10 | Social + AI preview cards |
| Structured data (JSON-LD) | 12 | Machine-readable facts generative engines cite |
| Robots meta | 8 | Catches accidental `noindex` |
| Heading structure | 10 | One H1, no skipped levels — outline extraction |
| Image alt coverage | 8 | AI readers can't see uncaptioned images |
| Language attribute | 4 | Correct language routing |
| Content depth | 10 | Thin/JS-only pages give engines nothing to cite |
| Site discovery | 10 | `sitemap.xml`, `robots.txt`, `llms.txt` at the site root |

Grades: A ≥90 · B ≥75 · C ≥55 · D ≥35 · F below. `--fail-under PCT` turns
the score into a CI gate (exit 1).

## Run it

Python 3.10+, no dependencies.

```bash
python3 geo_checker.py https://example.com/page
python3 geo_checker.py path/to/page.html
python3 geo_checker.py page.html --json
python3 geo_checker.py https://example.com --fail-under 70   # CI gate
python3 -m unittest discover -s tests -v                     # 20 tests
```

## Sample output (real run on my own portfolio, Dec 2026)

```
GEO/SEO readiness — https://beingcrazyasalways.github.io/Suryansh-Portfolio/
Score: 81/100 (81%)  Grade: B — strong, small gaps
------------------------------------------------------------------------
[WARN] Title                                 7/10  Title is long (85 chars, may truncate)
[WARN] Meta description                      7/10  Meta description long (374 chars, may truncate)
[PASS] Canonical URL                         8/8   Canonical: https://beingcrazyasalways.github.io/Suryansh-Portfolio/
[PASS] Open Graph                           10/10  All core Open Graph tags present
[PASS] Structured data (JSON-LD)            12/12  JSON-LD valid, types: CreativeWork, FAQPage, Person, WebSite
[PASS] Robots meta                           8/8   No indexing block in robots meta
[PASS] Heading structure                    10/10  68 headings, 1 H1
[FAIL] Image alt coverage                    5/8   2/3 images have alt text
[PASS] Language attribute                    4/4   html lang='en'
[PASS] Content depth                         10/10  Substantial extractable text (19826 chars)
[FAIL] Site discovery (sitemap/robots/llms)  0/10  sitemap.xml ✗ (404); robots.txt ✗ (404); llms.txt ✗ (404)
```

Yes — it found real gaps on my own site (discovery files live at the
`github.io` domain root, not the project path, and one image lacks alt
text). That's the point of running your own tools on your own work.

## Engineering notes

- **Parsing**: one forgiving pass with `html.parser` collects title, metas,
  canonical, headings, images, JSON-LD blocks and visible-text length.
  Script/style bodies are excluded from the text count (JSON-LD is captured
  separately), so "content depth" measures what a crawler can extract.
- **Checks are pure functions** over the extracted `PageData` — each returns
  `(points, max, status, detail)`, which keeps scoring transparent and every
  check independently testable. Discovery is the only network check and takes
  an injectable `fetch`, so tests run offline with a fake.
- **JSON-LD validation** parses every block, accepts object or list form,
  and reports the `@type`s found; invalid JSON is a finding, not a crash.
- **Failure behaviour**: fetch errors return exit 2 with a plain message;
  malformed HTML degrades into low scores with reasons, never a traceback.
- **Honest scope**: static HTML only — no JavaScript rendering, no Core Web
  Vitals, no backlink data. Discovery probes the domain root, which is
  correct for real domains and conservative for project-page subpaths.

## Layout

```
geo_checker.py          the tool (single file, stdlib only)
tests/test_geo_checker.py   20 unittest tests
tests/fixtures/         good.html (scores A) · bad.html (scores F)
```

MIT licensed.
