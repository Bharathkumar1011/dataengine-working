# discover_sources.py
import csv
import time
import json
import uuid
import argparse
import sys
from typing import List, Dict

# Custom Utils
from utils.websearch import search_web, load_config
from utils.constants import SKIP_PATTERNS
from utils.ranking import get_domain_info, classify_url, score_candidate

# Helper to format JSON for CSV
def clean_json(obj):
    return json.dumps(obj, ensure_ascii=False)

# ---------------------------------------------------------
# 1. Input Loader (Handles your 'firtstenrowscleaned.csv')
# ---------------------------------------------------------
def load_csv(filepath: str):
    data = []
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                if not row.get("Name"): continue
                
                # Use existing UUID if present, else generate one
                row_uuid = row.get("uuid") or str(uuid.uuid4())
                
                data.append({
                    "uuid": row_uuid,
                    "name": row["Name"].strip(),
                    "reg_no": row.get("Registration No.", "").strip(),
                    "email": row.get("Email-Id", "").strip()
                })
    except FileNotFoundError:
        print(f"Error: Input file '{filepath}' not found.")
        sys.exit(1)
    return data

# ---------------------------------------------------------
# 2. Search Logic
# ---------------------------------------------------------
def run_discovery(input_file, output_file, config_path):
    # Load Config (API Keys)
    config = load_config(config_path)
    
    # Load Investors
    investors = load_csv(input_file)
    print(f"Loaded {len(investors)} investors.")

    # Prepare Rich Output (Required for scrape_sites.py)
    fieldnames = [
        "uuid", "name", 
        "canonical_website", "canonical_linkedin", "canonical_about",
        "thirdparty_urls_json", "thirdparty_linkedin_urls_json", "news_urls_json", 
        "all_candidates_json", "website_confidence", "linkedin_confidence"
    ]
    
    with open(output_file, 'w', newline='', encoding='utf-8') as out_f:
        writer = csv.DictWriter(out_f, fieldnames=fieldnames)
        writer.writeheader()

        for i, inv in enumerate(investors, 1):
            print(f"[{i}/{len(investors)}] {inv['name']}...", end="", flush=True)
            
            # --- BUILD QUERIES ---
            queries = [
                f"{inv['name']} official website",
                f"{inv['name']} LinkedIn company"
            ]
            if inv['reg_no']:
                queries.append(f"{inv['name']} {inv['reg_no']}")

            # --- SEARCH & COLLECT ---
            candidates = []
            seen_urls = set()
            
            for q in queries:
                results = search_web(q, config) or []
                time.sleep(0.5) # Slight delay for API safety
                
                for res in results:
                    url = res.get('link') or res.get('url')
                    if not url or url in seen_urls: continue
                    if any(x in url for x in SKIP_PATTERNS): continue
                    
                    seen_urls.add(url)
                    
                    host, is_li, is_dir, is_news, is_white = get_domain_info(url)
                    ctype = classify_url(url, host, is_li, is_dir, is_news)
                    score = score_candidate(url, is_li, is_dir, is_white)
                    
                    candidates.append({
                        "url": url,
                        "type": ctype,
                        "score": score,
                        "title": res.get('title', ''),
                        "snippet": res.get('snippet', '')
                    })

            # --- SELECT BEST URLs ---
            candidates.sort(key=lambda x: x['score'], reverse=True)
            
            # Best Website (Official only)
            web_cands = [c for c in candidates if c['type'] == 'official_candidate']
            canonical_web = web_cands[0]['url'] if web_cands else ""
            
            # Best LinkedIn
            li_cands = [c for c in candidates if c['type'] == 'linkedin']
            canonical_li = li_cands[0]['url'] if li_cands else ""
            
            # Lists for scraping
            directories = [c['url'] for c in candidates if c['type'] == 'directory']
            news = [c['url'] for c in candidates if c['type'] == 'news']
            extra_li = [c['url'] for c in li_cands if c['url'] != canonical_li]

            # Write to CSV
            writer.writerow({
                "uuid": inv['uuid'],
                "name": inv['name'],
                "canonical_website": canonical_web,
                "canonical_linkedin": canonical_li,
                "canonical_about": "", # Will be filled by scraper later
                "thirdparty_urls_json": clean_json(directories),
                "thirdparty_linkedin_urls_json": clean_json(extra_li),
                "news_urls_json": clean_json(news),
                "all_candidates_json": clean_json(candidates),
                "website_confidence": 1.0 if canonical_web else 0.0,
                "linkedin_confidence": 1.0 if canonical_li else 0.0
            })
            
            print(f" Done. (Web: {'Yes' if canonical_web else 'No'}, LI: {'Yes' if canonical_li else 'No'})")

    print(f"\nSuccess! Output saved to: {output_file}")

# ---------------------------------------------------------
# Entry Point
# ---------------------------------------------------------
if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Input CSV file")
    parser.add_argument("--output", default="discover_sources_v2.csv", help="Output CSV file")
    parser.add_argument("--config", default="utils/config.yaml", help="Path to config.yaml")
    args = parser.parse_args()
    
    run_discovery(args.input, args.output, args.config)
