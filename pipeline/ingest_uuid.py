from pathlib import Path
import csv
import uuid

# Project root: ...\Data engine v2\
ROOT = Path(__file__).resolve().parents[1]

# ✅ IMPORTANT: your file name is "firtstenrowscleaned.csv"
IN_PATH = ROOT / "Input" / "firtstenrowscleaned.csv"
OUT_PATH = ROOT / "Input" / "investors_with_uuid.csv"

print("Reading:", IN_PATH)

if not IN_PATH.exists():
    raise SystemExit(f"ERROR: Input CSV not found: {IN_PATH}")

with IN_PATH.open("r", encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f))

if not rows:
    raise SystemExit(f"ERROR: Input CSV is empty: {IN_PATH}")

fieldnames = list(rows[0].keys())
if "uuid" not in fieldnames:
    fieldnames = ["uuid"] + fieldnames

seen = {}
for r in rows:
    name = (r.get("name") or r.get("Name") or "").strip().lower()
    reg = (r.get("reg_no") or r.get("RegNo") or r.get("registration_no") or "").strip().lower()
    key = (name, reg)

    if key in seen:
        r["uuid"] = seen[key]
    else:
        r["uuid"] = str(uuid.uuid4())
        seen[key] = r["uuid"]

with OUT_PATH.open("w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows)

print("Wrote:", OUT_PATH)
