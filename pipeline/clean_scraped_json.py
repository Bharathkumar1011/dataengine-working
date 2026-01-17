# pipeline/clean_scraped_json.py
import os
import re
import json
import glob
import argparse
import hashlib
from typing import Dict, Any, List, Tuple


BOILERPLATE_PATTERNS = [
    r"\b(all rights reserved)\b",
    r"\bcopyright\b",
    r"\bdisclaimer\b",
    r"\bprivacy policy\b",
    r"\bterms of use\b",
    r"\bcookie\b",
    r"\bsubscribe\b",
    r"\bsign up\b",
    r"\blogin\b",
    r"\bsubmit\b",
    r"\bview on map\b",
]

def normalize_ws(text: str) -> str:
    text = (text or "")
    text = text.replace("\u00a0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text

def looks_like_boilerplate(text: str) -> bool:
    t = (text or "").lower()
    if len(t) < 120:
        return True
    hit = 0
    for p in BOILERPLATE_PATTERNS:
        if re.search(p, t):
            hit += 1
    # if many boilerplate cues and low unique signal
    return hit >= 3 and len(t) < 1200

def content_hash(text: str) -> str:
    return hashlib.md5((text or "").encode("utf-8", errors="ignore")).hexdigest()

def clean_page_content(text: str, max_chars: int = 12000) -> str:
    """
    Keep content fairly large (12k chars) so we don't lose
    ticket size / corpus / address details. Chunking happens later.
    """
    t = normalize_ws(text)

    # remove repeated UI fragments a bit (light touch, not too aggressive)
    t = re.sub(r"\b(Read more|Know More|Connect Now|Ready to Invest\?|Let’s Connect)\b", " ", t, flags=re.I)
    t = normalize_ws(t)

    return t[:max_chars]

def clean_investor_json(data: Dict[str, Any]) -> Dict[str, Any]:
    uuid = data.get("uuid")
    name = data.get("name")

    pages = data.get("scraped_pages", []) or []

    seen_hashes = set()
    cleaned_pages = []

    for p in pages:
        # Skip non-fetched or empty
        if not p.get("fetched_ok"):
            continue

        content = (p.get("content") or "").strip()
        if not content:
            continue

        # Skip explicit pdf skips etc.
        err = (p.get("error") or "")
        if "application/pdf" in err.lower():
            continue

        c = clean_page_content(content)

        if not c or looks_like_boilerplate(c):
            continue

        h = content_hash(c)
        if h in seen_hashes:
            continue
        seen_hashes.add(h)

        cleaned_pages.append({
            "source_type": p.get("source_type"),
            "url": p.get("url"),
            "final_url": p.get("final_url") or p.get("url"),
            "title": p.get("title"),
            "content": c,
        })

    return {
        "uuid": uuid,
        "name": name,
        "discovered_urls": data.get("discovered_urls", {}),
        "scraped_pages": cleaned_pages,
        "meta": data.get("meta", {}),
    }

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in_dir", default="scraped_data")
    ap.add_argument("--out_dir", default="cleaned_scraped_data")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    files = sorted(glob.glob(os.path.join(args.in_dir, "*.json")))
    if args.limit and args.limit > 0:
        files = files[:args.limit]

    if not files:
        raise SystemExit(f"No json files found in {args.in_dir}")

    kept_pages_total = 0
    for fp in files:
        with open(fp, "r", encoding="utf-8") as f:
            data = json.load(f)

        out = clean_investor_json(data)
        kept_pages_total += len(out["scraped_pages"])

        out_fp = os.path.join(args.out_dir, os.path.basename(fp))
        with open(out_fp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)

    print("✅ Cleaned JSON written to:", args.out_dir)
    print("✅ Total cleaned pages kept:", kept_pages_total)

if __name__ == "__main__":
    main()
