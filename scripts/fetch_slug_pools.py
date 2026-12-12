#!/usr/bin/env python3
"""Refresh vendored ATS slug pools into seeds/ats_slugs/ and print stats.

Sources:
  - github.com/Feashliaa/job-board-aggregator  data/*.json (CC BY-NC 4.0)
  - figshare article 33154145 "ATS Company Directory" (CC BY 4.0)

Run locally or on the VM:  ./venv/bin/python scripts/fetch_slug_pools.py
Ingest happens automatically via harvest.reseed() (7-day gate), or force with:
  ./venv/bin/python -c "import harvest; print(harvest.reseed())"
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

SEED_DIR = Path(__file__).resolve().parent.parent / "seeds" / "ats_slugs"
GH_BASE = ("https://raw.githubusercontent.com/Feashliaa/"
           "job-board-aggregator/main/data")
GH_FILES = [
    "ashby_companies.json",
    "greenhouse_companies.json",
    "lever_companies.json",
    "bamboohr_companies.json",
    "icims_companies.json",
    "paylocity_companies_clean.json",
    "workday_companies.json",
]
FIGSHARE = {
    "figshare_ats_directory.csv": "https://ndownloader.figshare.com/files/67239956",
    "figshare_README.txt": "https://ndownloader.figshare.com/files/67239959",
}


def fetch(url: str, dest: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "job-search-pipeline/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
            f.write(r.read())
        return True
    except Exception as e:
        print(f"  !! {dest.name}: {e}", file=sys.stderr)
        return False


def main() -> int:
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    ok = 0
    total = len(GH_FILES) + len(FIGSHARE)
    for name in GH_FILES:
        print(f"downloading {name} ...")
        ok += fetch(f"{GH_BASE}/{name}", SEED_DIR / name)
    for name, url in FIGSHARE.items():
        print(f"downloading {name} ...")
        ok += fetch(url, SEED_DIR / name)
    print(f"\n{ok}/{total} files refreshed in {SEED_DIR}")

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from harvest import load_slug_pools
    pools = load_slug_pools()
    for src in sorted(pools):
        print(f"  pool[{src}] = {len(pools[src]):,} boards")
    print(f"  TOTAL: {sum(len(v) for v in pools.values()):,}")
    return 0 if ok == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
