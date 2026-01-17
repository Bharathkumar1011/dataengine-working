# utils/ranking.py
import tldextract
from .constants import DIRECTORY_SITES, NEWS_SITES, WHITELIST_TLDS

def get_domain_info(url: str):
    try:
        ext = tldextract.extract(url)
        # Handle cases like "co.in" correctly
        host = ".".join([p for p in [ext.subdomain, ext.domain, ext.suffix] if p]).lower()
        
        is_li = "linkedin.com/company" in url.lower()
        is_dir = host in DIRECTORY_SITES
        is_news = host in NEWS_SITES
        is_white = any(host.endswith(t) for t in WHITELIST_TLDS)
        
        return host, is_li, is_dir, is_news, is_white
    except:
        return "", False, False, False, False

def classify_url(url: str, host: str, is_li: bool, is_dir: bool, is_news: bool) -> str:
    if is_li: return "linkedin"
    if is_dir: return "directory"
    if is_news: return "news"
    # If it's a "SEBI" link (common in your old file), treat it as directory/other
    if "sebi.gov.in" in host: return "directory" 
    return "official_candidate"

def score_candidate(url: str, is_li: bool, is_dir: bool, is_white: bool) -> float:
    score = 0.0
    if is_white: score += 1.0
    if is_li: score += 5.0
    if is_dir: score += 1.5
    # Penalize very long URLs (likely deep articles or filings, not homepages)
    if len(url) > 60: score -= 1.0
    return score
