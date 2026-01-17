# scrape_sites.py
# A robust "crawler-lite + scraper" that:
# 1) Takes discovered URLs (from discover_sources_v2.csv)
# 2) Expands internal URLs via:
#    - Homepage internal link extraction
#    - robots.txt sitemap discovery
#    - /sitemap.xml + common sitemap variants
#    - validated common-path probing (NO blind 404 spam)
# 3) Scrapes official + internal + news + third-party (optional) + linkedin (stores metadata)
# 4) Cleans text (dedupe, remove boilerplate/lorem, reduce nav repetition)
# 5) Writes per-investor JSON + index.jsonl with useful success/fail stats

import csv
import json
import time
import os
import logging
import re
from typing import Optional, Tuple, List, Dict, Set
import requests
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup

from utils.websearch import load_config

# -------------------------
# CONFIG
# -------------------------
CONFIG_PATH = "utils/config.yaml"
INPUT_CSV = "discover_sources_v2.csv"
OUTPUT_DIR = "scraped_data"
LOG_DIR = "logs"

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)

logging.basicConfig(
    filename=os.path.join(LOG_DIR, "scraper.log"),
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

try:
    CFG = load_config(CONFIG_PATH)
except Exception:
    CFG = {"app": {"user_agent": "Mozilla/5.0", "request_timeout_sec": 20, "rate_limit_sleep_ms": 800}}

TIMEOUT = int(CFG["app"].get("request_timeout_sec", 20))
SLEEP_SEC = float(CFG["app"].get("rate_limit_sleep_ms", 800)) / 1000.0

# IMPORTANT: avoid "br" (brotli) to prevent undecoded junk content in some environments
HEADERS = {
    "User-Agent": CFG["app"].get(
        "user_agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}

# Safety caps
MAX_BYTES = 2_000_000
MAX_TEXT_OFFICIAL = 15000
MAX_TEXT_INTERNAL = 12000
MAX_TEXT_NEWS = 7000
MAX_TEXT_THIRDPARTY = 5000

# Crawl caps
MAX_INTERNAL_URLS = 12     # internal pages to fetch per site
MAX_SITEMAP_URLS = 60      # max sitemap-derived URLs to enqueue
MAX_HOME_LINKS = 50        # max internal links from homepage to consider

# Link filtering
SKIP_EXT = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg",
    ".zip", ".rar", ".7z", ".mp4", ".mp3", ".avi", ".mov",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"
)

COMMON_PATHS = [
    "about", "about-us", "who-we-are", "our-story", "overview",
    "team", "our-team", "people", "leadership", "partners",
    "portfolio", "investments", "strategy", "approach", "how-we-invest",
    "funds", "fund", "products", "platform",
    "news", "media", "press", "insights", "blog",
    "contact", "contact-us"
]

# Keywords used to rank internal pages
INTERNAL_KEYWORDS = [
    "about", "team", "people", "leadership", "partners",
    "portfolio", "investment", "investments", "strategy", "approach",
    "fund", "funds", "how-we-invest", "platform",
    "news", "press", "media", "insights", "blog",
    "contact"
]

SOCIAL_HOSTS = (
    "linkedin.com", "x.com", "twitter.com", "facebook.com",
    "instagram.com", "youtube.com"
)

# -------------------------
# Helpers
# -------------------------

def clean_text_spaces(text: str) -> str:
    if not text:
        return ""
    return " ".join(text.split())

def is_skippable_path(path: str) -> bool:
    p = (path or "").lower()
    return any(p.endswith(ext) for ext in SKIP_EXT)

def normalize_url(u: str) -> str:
    u = (u or "").strip()
    if not u:
        return ""
    # drop fragments
    u = u.split("#")[0]
    return u

def same_domain(a: str, b: str) -> bool:
    try:
        return urlparse(a).netloc.lower() == urlparse(b).netloc.lower()
    except Exception:
        return False

def make_soup(text: str, content_type: str) -> BeautifulSoup:
    ct = (content_type or "").lower()
    # Prefer XML parser if content-type indicates XML or it looks like XML
    if ("xml" in ct) or text.lstrip().startswith("<?xml"):
        return BeautifulSoup(text, "xml")
    return BeautifulSoup(text, "html.parser")

def strip_boilerplate(soup: BeautifulSoup) -> None:
    # Remove noisy/boilerplate tags
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.extract()

    # Many sites repeat nav/footer; remove them to reduce repetition.
    for tag in soup.find_all(["nav", "footer", "header"]):
        tag.extract()

def extract_text_structured(html: str, url: str, content_type: str) -> Tuple[str, str, List[str], List[str]]:
    """
    Returns: (title, text, internal_links, social_links)
    """
    soup = make_soup(html, content_type)
    strip_boilerplate(soup)

    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()

    # Extract text from main-ish areas if present, else whole body
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = main.get_text(separator="\n", strip=True)

    base = url
    base_domain = urlparse(url).netloc

    internal_links: Set[str] = set()
    social_links: Set[str] = set()

    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href:
            continue

        full = normalize_url(urljoin(base, href))
        if not full:
            continue

        p = urlparse(full)

        # skip assets
        if is_skippable_path(p.path):
            continue

        host = (p.netloc or "").lower()

        # social
        if any(h in host for h in SOCIAL_HOSTS):
            social_links.add(full)
            continue

        # internal only (same domain)
        if host == base_domain:
            internal_links.add(full)

    return title, text, list(internal_links), list(social_links)

def remove_noisy_lines(text: str) -> str:
    """
    Reduce menu repetition, placeholders, duplicates.
    """
    if not text:
        return ""

    # Normalize line endings and split
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    cleaned: List[str] = []
    for ln in lines:
        low = ln.lower()
        if "lorem ipsum" in low:
            continue
        # throw away pure nav-like micro lines
        if len(ln) <= 2:
            continue
        cleaned.append(ln)

    # Remove repeated lines (case-insensitive)
    seen = set()
    out = []
    for ln in cleaned:
        key = ln.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(ln)

    # Remove long runs of very short "menu" lines
    pruned = []
    short_run = 0
    for ln in out:
        if len(ln) <= 18:
            short_run += 1
        else:
            short_run = 0
        if short_run >= 8:
            # drop excessive nav runs
            continue
        pruned.append(ln)

    return "\n".join(pruned)

def rank_internal_url(url: str) -> int:
    u = url.lower()
    score = 0
    for k in INTERNAL_KEYWORDS:
        if k in u:
            score += 2
    # Prefer shorter URLs
    score += max(0, 4 - (len(u) // 80))
    # Penalize likely login/policy pages
    if any(bad in u for bad in ["login", "signin", "privacy", "terms", "cookie"]):
        score -= 3
    return score

def get_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s

def head_ok(url: str, session: requests.Session) -> bool:
    """
    Return True if url likely exists (200/3xx).
    Uses HEAD first; falls back to GET if HEAD blocked.
    """
    try:
        r = session.head(url, timeout=TIMEOUT, verify=False, allow_redirects=True)
        if r.status_code in (200, 301, 302, 307, 308):
            return True
        if r.status_code in (403, 405):
            r2 = session.get(url, timeout=TIMEOUT, verify=False, allow_redirects=True, stream=True)
            return r2.status_code in (200, 301, 302, 307, 308)
        return False
    except Exception:
        return False

def fetch_url(url: str, session: requests.Session, attempts: int = 3) -> Tuple[Optional[str], Optional[str], Optional[str], Dict]:
    """
    Fetch URL and return (text, final_url, error, debug_meta).
    Reads up to MAX_BYTES. Works for HTML or XML (skips binaries by content-type).
    """
    debug = {
        "attempts": 0,
        "status": None,
        "final_url": None,
        "content_type": None,
        "encoding": None,
        "truncated": False,
        "bytes_read": 0,
        "error": None,
    }

    for i in range(attempts):
        debug["attempts"] = i + 1
        try:
            resp = session.get(
                url,
                timeout=TIMEOUT,
                verify=False,
                stream=True,
                allow_redirects=True
            )
            debug["status"] = resp.status_code
            debug["final_url"] = resp.url
            ctype = (resp.headers.get("Content-Type") or "").lower()
            debug["content_type"] = ctype
            debug["encoding"] = resp.encoding

            resp.raise_for_status()

            # Skip non-text content early (but allow xml)
            if ("text/html" not in ctype) and ("application/xhtml+xml" not in ctype) and ("xml" not in ctype) and ("text/xml" not in ctype):
                msg = f"SKIP non-text Content-Type={ctype}"
                logging.info(f"{msg} url={url}")
                debug["error"] = msg
                return None, None, msg, debug

            raw = resp.raw.read(MAX_BYTES, decode_content=True)
            debug["bytes_read"] = len(raw)

            # Check truncation
            more = resp.raw.read(1)
            if more:
                debug["truncated"] = True
                logging.info(f"TRUNCATED url={url} at {MAX_BYTES} bytes")

            enc = resp.encoding or "utf-8"
            try:
                text = raw.decode(enc, errors="replace")
            except Exception:
                text = raw.decode("utf-8", errors="replace")

            return text, resp.url, None, debug

        except Exception as e:
            debug["error"] = str(e)
            logging.warning(f"FETCH FAIL url={url} attempt={i+1} err={e}")
            time.sleep(min(1.5, SLEEP_SEC + 0.2))

    return None, None, debug["error"], debug

def discover_sitemaps(base_url: str, session: requests.Session) -> List[str]:
    """
    Find sitemap URLs via robots.txt + common locations.
    """
    parsed = urlparse(base_url)
    base = f"{parsed.scheme}://{parsed.netloc}"

    sitemaps: Set[str] = set()

    # 1) robots.txt
    robots = urljoin(base, "/robots.txt")
    txt, final_u, err, _ = fetch_url(robots, session, attempts=2)
    if txt and not err:
        for line in txt.splitlines():
            if line.lower().startswith("sitemap:"):
                sm = line.split(":", 1)[1].strip()
                if sm:
                    sitemaps.add(normalize_url(sm))

    # 2) common
    for sm in ["/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml"]:
        sitemaps.add(urljoin(base, sm))

    # Validate sitemaps quickly (avoid waste)
    out = []
    for sm in sitemaps:
        if head_ok(sm, session):
            out.append(sm)
        time.sleep(0.05)

    return out

def extract_sitemap_locs(xml_text: str) -> List[str]:
    soup = BeautifulSoup(xml_text, "xml")
    locs = []
    for loc in soup.find_all("loc"):
        u = (loc.get_text() or "").strip()
        if u:
            locs.append(u)
    return locs

def add_valid_common_paths(canonical_site: str, session: requests.Session) -> List[str]:
    parsed = urlparse(canonical_site)
    base = f"{parsed.scheme}://{parsed.netloc}"
    valid = []
    for p in COMMON_PATHS:
        u = urljoin(base, f"/{p}")
        if head_ok(u, session):
            valid.append(u)
        time.sleep(0.05)
    return valid

def safe_json_loads(s: str, default):
    try:
        obj = json.loads(s or "")
        return obj if obj is not None else default
    except Exception:
        return default

def uniq_keep_order(items: List[str]) -> List[str]:
    seen = set()
    out = []
    for x in items:
        x = normalize_url(x)
        if not x or x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out

# -------------------------
# Main
# -------------------------

def run_scraper():
    print("Starting Scraper (crawler-lite + scraper)...")

    index_path = os.path.join(OUTPUT_DIR, "index.jsonl")
    total_written = 0
    total_rows = 0

    session = get_session()

    with open(INPUT_CSV, "r", encoding="utf-8") as f_in, \
         open(index_path, "w", encoding="utf-8") as f_index:

        reader = csv.DictReader(f_in)

        for row in reader:
            total_rows += 1

            uuid = (row.get("uuid") or "").strip()
            name = (row.get("name") or "").strip()
            canonical_web = (row.get("canonical_website") or "").strip()
            canonical_linkedin = (row.get("canonical_linkedin") or "").strip()

            if not uuid or not name:
                continue

            print(f"Processing: {name} ({uuid})...")

            # -------- discovered URLs from discover_sources output --------
            thirdparty_urls = safe_json_loads(row.get("thirdparty_urls_json", "[]"), [])
            extra_li_urls = safe_json_loads(row.get("thirdparty_linkedin_urls_json", "[]"), [])
            news_urls = safe_json_loads(row.get("news_urls_json", "[]"), [])

            discovered_urls = {
                "canonical_website": canonical_web,
                "canonical_linkedin": canonical_linkedin,
                "internal_urls": [],
                "social_urls": uniq_keep_order([canonical_linkedin] + (extra_li_urls if isinstance(extra_li_urls, list) else [])),
                "news_urls": uniq_keep_order(news_urls if isinstance(news_urls, list) else []),
                "thirdparty_urls": uniq_keep_order(thirdparty_urls if isinstance(thirdparty_urls, list) else []),
            }

            scraped_pages: List[Dict] = []
            internal_candidates: Set[str] = set()
            social_candidates: Set[str] = set()

            # -------- (1) Fetch Official Home + extract links --------
            if canonical_web:
                html, final_url, err, dbg = fetch_url(canonical_web, session)
                time.sleep(SLEEP_SEC)

                if html:
                    title, raw_text, internal_links, social_links = extract_text_structured(html, final_url, dbg.get("content_type") or "")
                    text = remove_noisy_lines(raw_text)
                    text = clean_text_spaces(text)

                    scraped_pages.append({
                        "source_type": "official_website",
                        "url": canonical_web,
                        "final_url": final_url,
                        "title": title,
                        "content": text[:MAX_TEXT_OFFICIAL],
                        "content_length": len(text),
                        "fetched_ok": True,
                        "error": None,
                        "debug_meta": dbg
                    })

                    # Collect internal from homepage (cap)
                    for u in internal_links[:MAX_HOME_LINKS]:
                        if same_domain(u, final_url):
                            internal_candidates.add(u)

                    # Collect social from homepage
                    for su in social_links:
                        social_candidates.add(su)

                    # Add validated common paths (prevents blind 404 spam)
                    for u in add_valid_common_paths(final_url, session):
                        internal_candidates.add(u)

                    # Discover and expand sitemap URLs
                    sitemaps = discover_sitemaps(final_url, session)
                    for sm in sitemaps:
                        sm_html, sm_final, sm_err, sm_dbg = fetch_url(sm, session, attempts=2)
                        time.sleep(SLEEP_SEC)
                        if not sm_html:
                            continue
                        locs = extract_sitemap_locs(sm_html)
                        # Keep only same-domain, non-asset, cap count
                        count = 0
                        for loc in locs:
                            if count >= MAX_SITEMAP_URLS:
                                break
                            loc = normalize_url(loc)
                            if not loc or not same_domain(loc, final_url):
                                continue
                            if is_skippable_path(urlparse(loc).path):
                                continue
                            internal_candidates.add(loc)
                            count += 1

                    # Store discovered internal/social
                    discovered_urls["social_urls"] = uniq_keep_order(discovered_urls["social_urls"] + list(social_candidates))

                else:
                    scraped_pages.append({
                        "source_type": "official_website",
                        "url": canonical_web,
                        "final_url": "",
                        "title": "",
                        "content": "",
                        "content_length": 0,
                        "fetched_ok": False,
                        "error": err,
                        "debug_meta": dbg
                    })

            # -------- rank + pick internal urls to scrape --------
            internal_list = uniq_keep_order(list(internal_candidates))

            # Prefer high-signal internal URLs
            internal_list.sort(key=rank_internal_url, reverse=True)
            internal_list = internal_list[:MAX_INTERNAL_URLS]

            discovered_urls["internal_urls"] = internal_list

            # -------- (2) Scrape internal pages --------
            for link in internal_list:
                time.sleep(SLEEP_SEC)
                sub_html, sub_final, sub_err, sub_dbg = fetch_url(link, session)
                if not sub_html:
                    scraped_pages.append({
                        "source_type": "official_internal",
                        "url": link,
                        "final_url": sub_final or "",
                        "title": "",
                        "content": "",
                        "content_length": 0,
                        "fetched_ok": False,
                        "error": sub_err,
                        "debug_meta": sub_dbg
                    })
                    continue

                sub_title, sub_raw_text, more_internal, more_social = extract_text_structured(sub_html, sub_final, sub_dbg.get("content_type") or "")
                sub_text = remove_noisy_lines(sub_raw_text)
                sub_text = clean_text_spaces(sub_text)

                scraped_pages.append({
                    "source_type": "official_internal",
                    "url": link,
                    "final_url": sub_final,
                    "title": sub_title,
                    "content": sub_text[:MAX_TEXT_INTERNAL],
                    "content_length": len(sub_text),
                    "fetched_ok": True,
                    "error": None,
                    "debug_meta": sub_dbg
                })

                # collect more socials discovered while crawling internals
                for su in more_social:
                    social_candidates.add(su)

            # update social urls
            discovered_urls["social_urls"] = uniq_keep_order(discovered_urls["social_urls"] + list(social_candidates))

            # -------- (3) News URLs (from discover output) --------
            for news_link in discovered_urls["news_urls"][:3]:
                time.sleep(SLEEP_SEC)
                n_html, n_final, n_err, n_dbg = fetch_url(news_link, session)
                if not n_html:
                    scraped_pages.append({
                        "source_type": "news_article",
                        "url": news_link,
                        "final_url": n_final or "",
                        "title": "",
                        "content": "",
                        "content_length": 0,
                        "fetched_ok": False,
                        "error": n_err,
                        "debug_meta": n_dbg
                    })
                    continue

                n_title, n_raw_text, _, _ = extract_text_structured(n_html, n_final, n_dbg.get("content_type") or "")
                n_text = remove_noisy_lines(n_raw_text)
                n_text = clean_text_spaces(n_text)

                scraped_pages.append({
                    "source_type": "news_article",
                    "url": news_link,
                    "final_url": n_final,
                    "title": n_title,
                    "content": n_text[:MAX_TEXT_NEWS],
                    "content_length": len(n_text),
                    "fetched_ok": True,
                    "error": None,
                    "debug_meta": n_dbg
                })

            # -------- (4) Third-party URLs (optional scraping) --------
            # NOTE: many are PDFs; fetch_url will auto-skip non-text content-type
            for tp in discovered_urls["thirdparty_urls"][:3]:
                time.sleep(SLEEP_SEC)
                t_html, t_final, t_err, t_dbg = fetch_url(tp, session, attempts=2)
                if not t_html:
                    scraped_pages.append({
                        "source_type": "thirdparty",
                        "url": tp,
                        "final_url": t_final or "",
                        "title": "",
                        "content": "",
                        "content_length": 0,
                        "fetched_ok": False,
                        "error": t_err,
                        "debug_meta": t_dbg
                    })
                    continue

                t_title, t_raw_text, _, _ = extract_text_structured(t_html, t_final, t_dbg.get("content_type") or "")
                t_text = remove_noisy_lines(t_raw_text)
                t_text = clean_text_spaces(t_text)

                scraped_pages.append({
                    "source_type": "thirdparty",
                    "url": tp,
                    "final_url": t_final,
                    "title": t_title,
                    "content": t_text[:MAX_TEXT_THIRDPARTY],
                    "content_length": len(t_text),
                    "fetched_ok": True,
                    "error": None,
                    "debug_meta": t_dbg
                })

            # -------- Write output JSON per investor --------
            record = {
                "uuid": uuid,
                "name": name,
                "discovered_urls": discovered_urls,
                "scraped_pages": scraped_pages,
                "meta": {
                    "generated_at_unix": int(time.time()),
                    "input_csv": INPUT_CSV,
                }
            }

            out_path = os.path.join(OUTPUT_DIR, f"{uuid}.json")
            with open(out_path, "w", encoding="utf-8") as f_out:
                json.dump(record, f_out, ensure_ascii=False, indent=2)

            # -------- Write index stats --------
            ok = sum(1 for p in scraped_pages if p.get("fetched_ok"))
            fail = sum(1 for p in scraped_pages if not p.get("fetched_ok"))
            fail_404 = sum(1 for p in scraped_pages if (not p.get("fetched_ok")) and ("404" in (p.get("error") or "")))

            f_index.write(json.dumps({
                "uuid": uuid,
                "name": name,
                "file": out_path,
                "pages_total": len(scraped_pages),
                "pages_ok": ok,
                "pages_failed": fail,
                "failed_404": fail_404,
                "internal_urls": len(discovered_urls.get("internal_urls", [])),
                "social_urls": len(discovered_urls.get("social_urls", [])),
                "news_urls": len(discovered_urls.get("news_urls", [])),
                "thirdparty_urls": len(discovered_urls.get("thirdparty_urls", [])),
            }, ensure_ascii=False) + "\n")

            total_written += 1
            time.sleep(SLEEP_SEC)

    print(f"\nDone! Wrote {total_written} investor JSON files (from {total_rows} rows).")
    print(f"Pretty JSON files in: {OUTPUT_DIR}/<uuid>.json")
    print(f"Index file: {index_path}")


if __name__ == "__main__":
    # Requests SSL warnings can be noisy since we use verify=False
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    run_scraper()
