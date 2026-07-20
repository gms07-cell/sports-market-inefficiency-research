"""
Betfair Historical Data API downloader — no more manual browser downloads.
==========================================================================
Automates the download half of historicdata.betfair.com:

  1. login programmatically (identitysso, creds from .env) → ssoid session token
  2. GetMyData                → list the collections on the account
  3. DownloadListOfFiles      → enumerate every file in a collection
  4. DownloadFile             → fetch each .bz2 (parallel, skip-existing, resumable)

The one step that still needs the website is CHECKOUT of a *new* collection
(the free-tier "purchase" flow has no documented API). Once a collection shows
in "My Data", everything else is scriptable:

  python3 data/bf_historic_downloader.py --list
  python3 data/bf_historic_downloader.py --files  --sport Soccer --from 2019-08 --to 2025-06
  python3 data/bf_historic_downloader.py --download --sport Soccer --from 2019-08 --to 2025-06 \
          --dest "Football_OU_2019-2025" [--market-types OVER_UNDER_25]
"""

from __future__ import annotations
import argparse
import calendar
import concurrent.futures as cf
import json
import os
import sys
import time

import requests

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://historicdata.betfair.com/api"
IDENTITY = "https://identitysso.betfair.com/api/login"


def _load_dotenv():
    path = os.path.join(PROJ, ".env")
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def get_ssoid() -> str:
    """Programmatic login → session token (same flow the betting API uses)."""
    _load_dotenv()
    r = requests.post(
        IDENTITY,
        data={"username": os.environ["BETFAIR_USERNAME"],
              "password": os.environ["BETFAIR_PASSWORD"]},
        headers={"X-Application": os.environ["BETFAIR_APP_KEY"],
                 "Accept": "application/json",
                 "Content-Type": "application/x-www-form-urlencoded"},
        timeout=20)
    j = r.json()
    if j.get("status") != "SUCCESS":
        raise RuntimeError(f"login failed: {j.get('error')}")
    return j["token"]


def _headers(ssoid: str) -> dict:
    return {"ssoid": ssoid, "appkey": os.environ["BETFAIR_APP_KEY"],
            "Content-Type": "application/json"}


def get_my_data(ssoid: str) -> list[dict]:
    r = requests.get(f"{BASE}/GetMyData", headers=_headers(ssoid), timeout=30)
    r.raise_for_status()
    return r.json()


def list_files(ssoid: str, sport: str, from_ym: str, to_ym: str,
               market_types: list[str] | None = None,
               countries: list[str] | None = None,
               plan: str = "Basic Plan") -> list[str]:
    """Enumerate file paths in an owned collection matching the filter."""
    fy, fm = (int(x) for x in from_ym.split("-"))
    ty, tm = (int(x) for x in to_ym.split("-"))
    last_day = calendar.monthrange(ty, tm)[1]   # 31 is invalid for e.g. April/Feb — real bug fix
    body = {
        "sport": sport, "plan": plan,
        "fromDay": 1, "fromMonth": fm, "fromYear": fy,
        "toDay": last_day, "toMonth": tm, "toYear": ty,
        "marketTypesCollection": market_types or [],
        "countriesCollection": countries or [],
        "fileTypeCollection": [],
    }
    last_err = None
    for attempt in range(5):
        try:
            r = requests.post(f"{BASE}/DownloadListOfFiles", headers=_headers(ssoid),
                              json=body, timeout=120)
            r.raise_for_status()
            return r.json()
        except requests.exceptions.HTTPError as e:
            last_err = e
            if r.status_code == 429:      # rate-limited — back off and retry
                wait = min(5 * 2 ** attempt, 60)
                print(f"  rate-limited (429), waiting {wait}s before retry "
                     f"{attempt+1}/5...", flush=True)
                time.sleep(wait)
            else:
                raise   # real errors (400 bad filter etc.) fail immediately
    raise last_err


def list_files_chunked(ssoid: str, sport: str, from_ym: str, to_ym: str,
                       market_types=None, countries=None, plan: str = "Basic Plan",
                       chunk_months: int = 12) -> list[str]:
    """Same as list_files but requests <=chunk_months at a time. Large single
    requests over many years were unreliable under concurrent account load
    (intermittent 400s); monthly chunks are smaller, independently retryable,
    and naturally pace requests instead of firing one giant call."""
    fy, fm = (int(x) for x in from_ym.split("-"))
    ty, tm = (int(x) for x in to_ym.split("-"))
    start = fy * 12 + (fm - 1)
    end = ty * 12 + (tm - 1)
    all_files = []
    m = start
    while m <= end:
        chunk_end = min(m + chunk_months - 1, end)
        cy1, cm1 = divmod(m, 12)
        cy2, cm2 = divmod(chunk_end, 12)
        f_ym, t_ym = f"{cy1}-{cm1+1:02d}", f"{cy2}-{cm2+1:02d}"
        chunk = list_files(ssoid, sport, f_ym, t_ym, market_types, countries, plan)
        print(f"  {f_ym}..{t_ym}: {len(chunk)} files", flush=True)
        all_files.extend(chunk)
        m = chunk_end + 1
        time.sleep(1)   # brief pacing between chunk requests
    return all_files


def download_file(ssoid: str, file_path: str, dest_root: str,
                  max_retries: int = 4) -> tuple[str, bool]:
    """Download one file, preserving the server's directory layout.
    Returns (local_path, downloaded_now). Retries with backoff on transient
    errors (DNS blips, Cloudflare rate-limit challenges)."""
    rel = file_path.lstrip("/")
    # server paths look like: /xds_nfs/edp_processed/BASIC/2019/Aug/1/.../1.160968237.bz2
    # keep everything from the year onward so it matches our BASIC/{yyyy}/{Mon}/... layout
    parts = rel.split("/")
    for i, p in enumerate(parts):
        if p.isdigit() and len(p) == 4:      # the year component
            rel = "/".join(parts[i:])
            break
    local = os.path.join(dest_root, rel)
    if os.path.exists(local) and os.path.getsize(local) > 0:
        return local, False
    os.makedirs(os.path.dirname(local), exist_ok=True)

    last_err = None
    for attempt in range(max_retries):
        try:
            r = requests.get(f"{BASE}/DownloadFile", headers=_headers(ssoid),
                             params={"filePath": file_path}, timeout=120, stream=True)
            r.raise_for_status()
            tmp = local + ".part"
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
            os.replace(tmp, local)
            return local, True
        except Exception as e:
            last_err = e
            time.sleep(min(2 ** attempt, 20))   # 1s, 2s, 4s, 8s backoff
    raise last_err


def download_all(ssoid: str, files: list[str], dest_root: str, workers: int = 4):
    """workers=4 (not 8): the API's Cloudflare front-end rate-limits aggressive
    parallel GETs — 4 concurrent + per-file retry/backoff is stable, 8 was not."""
    done = fresh = failed = 0
    t0 = time.time()
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = [ex.submit(download_file, ssoid, fp, dest_root) for fp in files]
        for fut in cf.as_completed(futs):
            try:
                _, was_new = fut.result()
                done += 1
                fresh += was_new
            except Exception as e:
                failed += 1
                print(f"  download FAILED (after retries): {e}")
            if (done + failed) % 500 == 0:
                rate = (done + failed) / max(time.time() - t0, 1)
                print(f"  {done+failed}/{len(files)} ({fresh} new, {failed} failed) "
                     f"— {rate:.0f} files/s", flush=True)
    print(f"Done: {done}/{len(files)} ok ({fresh} newly downloaded), "
         f"{failed} failed after retries → {dest_root}")
    if failed:
        print(f"  Re-run the same command to retry failed files (skip-existing "
             f"means completed ones won't re-download).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="list collections on the account")
    ap.add_argument("--files", action="store_true", help="count files matching filter")
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--sport", default="Soccer")
    ap.add_argument("--from", dest="from_ym", default="2019-08")
    ap.add_argument("--to", dest="to_ym", default="2025-06")
    ap.add_argument("--market-types", nargs="*", default=None,
                    help="e.g. OVER_UNDER_25 MATCH_ODDS (server-side filter)")
    ap.add_argument("--countries", nargs="*", default=None)
    ap.add_argument("--dest", default=None, help="destination folder name under project root")
    args = ap.parse_args()

    ssoid = get_ssoid()
    print("login OK (session token obtained)")

    if args.list:
        items = get_my_data(ssoid)
        print(f"\nCollections on account: {len(items)}")
        for it in items:
            print(f"  {it.get('sport'):<10} {it.get('plan'):<14} "
                  f"{it.get('fromDate','?')[:10]} → {it.get('toDate','?')[:10]}  "
                  f"purchaseItemId={it.get('purchaseItemId')}")
        sys.exit(0)

    files = list_files_chunked(ssoid, args.sport, args.from_ym, args.to_ym,
                               market_types=args.market_types, countries=args.countries)
    print(f"Files matching filter: {len(files)}")
    if files[:3]:
        print("sample paths:", *files[:3], sep="\n  ")

    if args.download:
        dest = os.path.join(PROJ, args.dest or f"{args.sport}_api_download")
        download_all(ssoid, files, dest)
