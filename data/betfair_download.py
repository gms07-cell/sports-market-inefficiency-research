"""
Betfair Historical Data Downloader
===================================
Downloads purchased football Match Odds bz2 files via the Betfair Historical Data API.

Usage:
    python data/betfair_download.py --ssoid YOUR_SSOID

Or set env var first:
    export BF_SSOID=your_ssoid_here
    python data/betfair_download.py

Reads BETFAIR_APP_KEY from the environment (see .env.example).

SSOID: get it by logging in to Betfair, then check the 'ssoid' cookie in your browser
       (DevTools → Application → Cookies → betfair.com). It looks like a long hex string.
       It expires when you log out or after ~24h of inactivity.
"""

import argparse
import os
import sys
import time
import json
from pathlib import Path

import requests

APP_KEY  = os.environ["BETFAIR_APP_KEY"]
BASE_URL = "https://historicdata.betfair.com/api"
OUT_DIR  = Path(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data/betfair_raw"))

# Competitions we want (must match names returned by GetMyData)
TARGET_KEYWORDS = [
    "segunda",        # SP2 Spanish Segunda Division
    "super lig",      # T1 Turkish Super Lig
    "serie b",        # I2 Italian Serie B
    "league 1",       # E2 English League 1
    "league 2",       # E3 English League 2
]

TARGET_SEASONS = {
    "2019", "2020", "2021", "2022", "2023", "2024", "2025",
}


def make_headers(ssoid: str) -> dict:
    return {
        "ssoid":   ssoid,
        "appkey":  APP_KEY,
        "Content-Type": "application/json",
    }


def get_file_list(ssoid: str) -> list[dict]:
    """Returns list of all purchased file descriptors from GetMyData."""
    resp = requests.get(
        f"{BASE_URL}/GetMyData",
        headers=make_headers(ssoid),
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()

    if isinstance(data, dict) and "faultstring" in data:
        print(f"API error: {data['faultstring']}")
        sys.exit(1)

    return data if isinstance(data, list) else []


def filter_files(file_list: list[dict]) -> list[dict]:
    """Keep only football Match Odds files for target leagues/seasons."""
    wanted = []
    for f in file_list:
        name  = (f.get("name", "") or "").lower()
        ftype = (f.get("marketType", "") or "").lower()
        sport = (f.get("sport", "") or "").lower()

        # Must be football Match Odds
        if sport and "soccer" not in sport and "football" not in sport:
            continue
        if ftype and "match_odds" not in ftype and "match odds" not in ftype:
            continue

        # Must match one of our target competition keywords
        if not any(kw in name for kw in TARGET_KEYWORDS):
            continue

        # Must be in one of our target seasons/years
        if not any(yr in name for yr in TARGET_SEASONS):
            continue

        wanted.append(f)

    return wanted


def download_file(ssoid: str, file_info: dict, out_dir: Path) -> Path | None:
    """Download a single file. Returns local path on success, None on skip."""
    file_path = file_info.get("name", "")   # server-side path like /soccer/2022/...
    if not file_path:
        return None

    # Mirror the server directory structure locally
    local_path = out_dir / file_path.lstrip("/")
    if local_path.exists():
        return local_path   # already downloaded

    local_path.parent.mkdir(parents=True, exist_ok=True)

    resp = requests.get(
        f"{BASE_URL}/DownloadListOfFiles",
        headers=make_headers(ssoid),
        params={"filePath": file_path},
        stream=True,
        timeout=120,
    )

    if resp.status_code != 200:
        print(f"  FAILED {file_path}: HTTP {resp.status_code}")
        return None

    size = 0
    with open(local_path, "wb") as fh:
        for chunk in resp.iter_content(chunk_size=65536):
            fh.write(chunk)
            size += len(chunk)

    if size < 100:
        local_path.unlink(missing_ok=True)
        print(f"  EMPTY  {file_path} ({size} bytes) — skipping")
        return None

    return local_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ssoid", default=os.environ.get("BF_SSOID", ""),
                        help="Betfair session token (or set BF_SSOID env var)")
    parser.add_argument("--list-only", action="store_true",
                        help="Print matching files but don't download")
    args = parser.parse_args()

    if not args.ssoid:
        print("Error: provide --ssoid or set BF_SSOID env var")
        print("Get it from Betfair login cookie (DevTools → Application → Cookies → betfair.com → ssoid)")
        sys.exit(1)

    print("Fetching purchased file list from Betfair...")
    all_files = get_file_list(args.ssoid)
    print(f"Total purchased items: {len(all_files)}")

    # Show everything in account so user can see what's purchased
    from collections import Counter
    sports = Counter(f.get("sport", "unknown") for f in all_files)
    print("\nPurchased data by sport:")
    for sport, count in sports.most_common():
        print(f"  {sport:<30}: {count} items")

    soccer_items = [f for f in all_files if "soccer" in (f.get("sport","") or "").lower()
                    or "football" in (f.get("sport","") or "").lower()]
    print(f"\nSoccer/Football items: {len(soccer_items)}")
    if not soccer_items:
        print("\n⚠️  No football data in your account.")
        print("   Go to historicdata.betfair.com → My Data → Add Data")
        print("   Sport: Soccer | Plan: Basic (free) | Market: Match Odds")
        print("   Competitions: Segunda Division, Super Lig, Serie B, League 1, League 2")
        print("   Seasons: 2019-20 through 2024-25")
        sys.exit(1)

    wanted = filter_files(all_files)
    print(f"Matching target leagues/seasons: {len(wanted)} files")

    if not wanted:
        print("\nSoccer data exists but no files matched target leagues/seasons.")
        print("Available soccer items:")
        for f in soccer_items[:20]:
            print(f"  sport={f.get('sport')} | plan={f.get('plan')} | date={f.get('forDate')} | id={f.get('purchaseItemId')}")
        sys.exit(1)

    # Show breakdown
    from collections import Counter
    names = [f.get("name","") for f in wanted]
    print("\nFiles to download:")
    for kw in TARGET_KEYWORDS:
        count = sum(1 for n in names if kw in n.lower())
        print(f"  {kw:<20}: {count} files")
    print()

    if args.list_only:
        for f in wanted:
            print(f"  {f.get('name')}")
        return

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    downloaded = 0
    skipped    = 0
    failed     = 0

    for i, f in enumerate(wanted, 1):
        name = f.get("name", "")
        print(f"[{i:>4}/{len(wanted)}] {name}", end=" ... ", flush=True)
        result = download_file(args.ssoid, f, OUT_DIR)
        if result is None:
            failed += 1
        elif str(result) in [str(OUT_DIR / n.lstrip("/")) for n in [name]]:
            downloaded += 1
            print("OK")
        else:
            skipped += 1
            print("already exists")

        # Be polite to the API
        if i % 20 == 0:
            time.sleep(1)

    print(f"\nDone: {downloaded} downloaded, {skipped} skipped (already existed), {failed} failed")
    print(f"Files saved to: {OUT_DIR}")
    print("\nNext step: python data/betfair_bsp_parser.py")


if __name__ == "__main__":
    main()
