import os
import json
import time
import argparse
import re
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional

import requests
from dotenv import load_dotenv

# -------------------------------------------------
# LOAD ENV
# -------------------------------------------------
load_dotenv()

GNEWS_ENDPOINT = "https://gnews.io/api/v4/search"

DEFAULT_INDEX_JSONL = os.path.join("scraped_data", "index.jsonl")
DEFAULT_OUTPUT_JSONL = os.path.join("scraped_data", "news_output.jsonl")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_jsonl(path: str):
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def write_jsonl(path: str, obj: Dict[str, Any]):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def resolve_gnews_key(cli_key: Optional[str]) -> str:
    # 1) CLI override
    if cli_key and cli_key.strip():
        return cli_key.strip()

    # 2) .env / environment
    env_key = (os.getenv("GNEWS_API_KEY") or "").strip()
    if env_key:
        return env_key

    # 3) config.yaml fallback (optional)
    try:
        import yaml
        if os.path.exists("config.yaml"):
            with open("config.yaml", "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            key = (
                ((cfg.get("news") or {}).get("gnews_key")) or
                (cfg.get("GNEWS_API_KEY")) or
                ""
            )
            key = str(key).strip()
            if key:
                return key
    except Exception:
        pass

    raise SystemExit(
        "ERROR: GNEWS_API_KEY not found.\n"
        "- Option A: Put it in .env as GNEWS_API_KEY=your_key\n"
        "- Option B: Pass --apikey your_key\n"
        "- Option C: Put it in config.yaml under:\n"
        "  news:\n"
        "    gnews_key: your_key\n"
    )


# -------------------------------------------------
# sanitize + quote query so special chars don't break syntax
# -------------------------------------------------
def build_gnews_query(company_name: str) -> str:
    name = (company_name or "").strip()
    name = re.sub(r"\s+", " ", name)
    name = name.replace('"', "")
    return f'"{name}"'


def fetch_news(
    session: requests.Session,
    api_key: str,
    company_name: str,
    max_results: int = 10,
    lang: str = "en",
    country: str = "in",
    timeout: int = 20,
    max_retries: int = 3,
) -> List[Dict[str, Any]]:
    params = {
        "q": build_gnews_query(company_name),
        "lang": lang,
        "country": country,
        "max": max_results,
        "apikey": api_key,
    }

    last_err: Optional[str] = None

    for attempt in range(1, max_retries + 1):
        try:
            r = session.get(GNEWS_ENDPOINT, params=params, timeout=timeout)

            # classify common failures
            if r.status_code == 401:
                raise RuntimeError("GNews 401 Unauthorized: API key invalid/expired.")
            if r.status_code == 403:
                raise RuntimeError("GNews 403 Forbidden: key blocked / plan restriction.")
            if r.status_code == 429:
                # rate limit → retry with backoff
                last_err = f"GNews 429 Rate limited: {r.text[:200]}"
                sleep_s = min(2 ** attempt, 8)  # 2,4,8
                time.sleep(sleep_s)
                continue
            if 500 <= r.status_code <= 599:
                last_err = f"GNews {r.status_code} Server error: {r.text[:200]}"
                sleep_s = min(2 ** attempt, 8)
                time.sleep(sleep_s)
                continue

            if r.status_code != 200:
                raise RuntimeError(f"GNews API error {r.status_code}: {r.text[:300]}")

            try:
                data = r.json()
            except Exception:
                raise RuntimeError(f"GNews response not JSON. Status={r.status_code}, body={r.text[:300]}")

            articles = data.get("articles", []) or []

            normalized = []
            for a in articles:
                normalized.append({
                    "title": a.get("title"),
                    "description": a.get("description"),
                    "url": a.get("url"),
                    "source": (a.get("source") or {}).get("name"),
                    "published_at": a.get("publishedAt"),
                })

            return normalized

        except requests.Timeout:
            last_err = "Timeout contacting GNews."
            sleep_s = min(2 ** attempt, 8)
            time.sleep(sleep_s)
            continue
        except requests.RequestException as e:
            last_err = f"Network error: {str(e)}"
            sleep_s = min(2 ** attempt, 8)
            time.sleep(sleep_s)
            continue
        except Exception as e:
            # non-retriable error
            raise

    # exhausted retries
    raise RuntimeError(last_err or "Unknown error fetching news.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", default=DEFAULT_INDEX_JSONL, help="Path to scraped_data/index.jsonl")
    parser.add_argument("--out", default=DEFAULT_OUTPUT_JSONL, help="Output path for news_output.jsonl")
    parser.add_argument("--apikey", default="", help="Override GNEWS_API_KEY (optional)")
    parser.add_argument("--limit", type=int, default=0, help="Process first N companies (0 = all)")
    parser.add_argument("--max_results", type=int, default=10, help="News per company")
    parser.add_argument("--sleep", type=float, default=0.5, help="Seconds between API calls")
    parser.add_argument("--lang", default="en", help="GNews language (default: en)")
    parser.add_argument("--country", default="in", help="GNews country (default: in)")
    parser.add_argument("--retries", type=int, default=3, help="Retries per company (default: 3)")
    args = parser.parse_args()

    api_key = resolve_gnews_key(args.apikey)

    index_path = args.index
    out_path = args.out

    if not os.path.exists(index_path):
        raise SystemExit(
            f"ERROR: Input file not found: {index_path}\n"
            "Tip: run from the project root where scraped_data/ exists, OR pass --index with full path."
        )

    # overwrite output each run
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    if os.path.exists(out_path):
        os.remove(out_path)

    session = requests.Session()
    session.headers.update({"User-Agent": "DataEngineV2/1.0 (+news-fetcher)"})

    attempted = 0
    ok = 0

    for row in read_jsonl(index_path):
        if args.limit and attempted >= args.limit:
            break

        uuid = row.get("uuid")
        name = row.get("name")

        if not uuid or not name:
            continue

        attempted += 1

        try:
            news_items = fetch_news(
                session=session,
                api_key=api_key,
                company_name=name,
                max_results=args.max_results,
                lang=args.lang,
                country=args.country,
                max_retries=args.retries,
            )

            output = {
                "uuid": uuid,
                "name": name,
                "news": {
                    "provider": "gnews",
                    "query": build_gnews_query(name),
                    "fetched_at": utc_now(),
                    "items": news_items,
                },
            }

            write_jsonl(out_path, output)
            ok += 1
            print(f"[OK] {attempted} | {name} | news_items={len(news_items)}")

        except Exception as e:
            write_jsonl(out_path, {
                "uuid": uuid,
                "name": name,
                "news": {
                    "provider": "gnews",
                    "query": build_gnews_query(name),
                    "fetched_at": utc_now(),
                    "error": str(e),
                    "items": [],
                },
            })
            print(f"[ERROR] {attempted} | {name}: {e}")

        time.sleep(args.sleep)

    print(f"\nDONE. Total attempted: {attempted} | OK: {ok} | Failed: {attempted - ok}")
    print(f"Output written to: {out_path}")


if __name__ == "__main__":
    main()
