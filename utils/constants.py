# utils/constants.py

DIRECTORY_SITES = {
    "tracxn.com", "pitchbook.com", "crunchbase.com", "angel.co",
    "indianvcs.com", "foundersuite.com", "dealroom.co", "zaubacorp.com",
    "tofler.in", "company360.in", "legalentityidentifier.in", "lei.bloomberg.com"
}

NEWS_SITES = {
    "vccircle.com", "moneycontrol.com", "business-standard.com",
    "economictimes.indiatimes.com", "livemint.com", "thehindubusinessline.com",
    "inc42.com", "yourstory.com", "techcrunch.com", "entrackr.com"
}

WHITELIST_TLDS = {".in", ".com", ".fund", ".capital", ".ventures", ".vc", ".ai", ".co.in", ".org", ".net"}

SKIP_PATTERNS = [
    "facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com",
    "/careers", "/jobs", "/privacy", "/terms", "/cookies", "/login", "/signin", "wikipedia.org"
]
