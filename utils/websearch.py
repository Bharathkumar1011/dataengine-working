# utils/websearch.py
import os
import time
import json
import logging
import requests
import yaml
from typing import List, Dict
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# ------------------------------------------------------------
# CONFIG LOADER (HYBRID: YAML + ENV)
# ------------------------------------------------------------
def load_config(config_path: str) -> dict:
    """
    Loads settings from YAML and secrets from .env
    """
    # 1. Load the YAML file
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    # 2. Inject Secrets from Environment Variables (.env)
    # We use .get() so it doesn't crash if the key is missing in .env
    cfg['search']['serpapi_key'] = os.getenv('SERPAPI_KEY')
    cfg['search']['bing_key'] = os.getenv('BING_KEY')
    cfg['search']['google_cse_key'] = os.getenv('GOOGLE_CSE_KEY')
    cfg['search']['google_cse_id'] = os.getenv('GOOGLE_CSE_ID')

    return cfg

def _sleep_ms(ms: int):
    time.sleep(max(ms, 0) / 1000.0)

def _headers(ua: str):
    return {"User-Agent": ua}

# ------------------------------------------------------------
# FINANCE SEARCH TEMPLATES
# ------------------------------------------------------------
def _load_finance_templates():
    # If you have the template file, load it. Otherwise use defaults.
    path = os.path.join(os.path.dirname(__file__), "finance_query_templates.yaml")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)
            
    return {
        "templates": [
            "{name} venture capital fund India",
            "{name} investment manager India",
            "{name} +AIF +registration +SEBI",
            "{name} LinkedIn company"
        ],
        "negative_keywords": ["jobs", "indeed", "facebook", "instagram", "twitter"],
        "whitelist_domains": [".in", ".com", ".fund", ".capital", ".ventures"]
    }

FINANCE_TEMPLATES = _load_finance_templates()

# ------------------------------------------------------------
# CORE SEARCH WRAPPER
# ------------------------------------------------------------
def search_web(query: str, cfg: dict) -> List[Dict]:
    """
    Returns list of {title, url, snippet}.
    """
    provider = (cfg.get("search", {}).get("provider") or "none").lower()
    ua = cfg["app"]["user_agent"]
    timeout = cfg["app"]["request_timeout_sec"]
    rate_sleep = cfg["app"]["rate_limit_sleep_ms"]
    dry_run = cfg["app"]["dry_run"]

    # Keys are now loaded from the cfg dictionary (which got them from .env)
    serp_key = cfg["search"].get("serpapi_key")
    cse_key  = cfg["search"].get("google_cse_key")
    cse_id   = cfg["search"].get("google_cse_id")
    bing_key = cfg["search"].get("bing_key")
    ddg_enabled = cfg["search"].get("duckduckgo_enabled", False)
    max_results = cfg["search"]["max_results"]

    if dry_run:
        print(f"[Dry Run] Skipping search for: {query}")
        return []

    # --- 1. Try SerpAPI ---
    if provider == "serpapi" and serp_key:
        try:
            params = {
                "engine": "google",
                "q": query,
                "api_key": serp_key,
                "num": max_results
            }
            r = requests.get("https://serpapi.com/search.json", params=params, headers=_headers(ua), timeout=timeout)
            data = r.json()
            
            if "error" in data:
                print(f"SerpAPI Error: {data['error']}")
            else:
                results = []
                for i in data.get("organic_results", [])[:max_results]:
                    results.append({
                        "title": i.get("title"),
                        "url": i.get("link"),
                        "snippet": i.get("snippet")
                    })
                _sleep_ms(rate_sleep)
                return results
        except Exception as e:
            print(f"SerpAPI failed: {e}")

    # --- 2. Fallback: DuckDuckGo ---
    if ddg_enabled:
        try:
            # Lazy import so you don't need 'ddgs' installed if you don't use it
            from ddgs import DDGS 
            results = []
            with DDGS() as ddgs:
                # ddgs.text() returns an iterator
                for r in ddgs.text(query, max_results=max_results):
                    results.append({
                        "title": r.get("title"),
                        "url": r.get("href"),
                        "snippet": r.get("body")
                    })
            _sleep_ms(rate_sleep)
            return results
        except ImportError:
            pass # Silently skip if library not installed
        except Exception:
            pass 

    return []
