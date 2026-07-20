"""
import os
Quick diagnostic — tries every realistic combination of method/headers/endpoint
for the Betfair Historical Data API and prints the HTTP status + first 200 chars.
Run once to figure out what works, then update betfair_download.py accordingly.

Usage: python data/bf_api_probe.py --ssoid YOUR_SSOID
"""

import argparse
import requests

APP_KEY = os.environ["BETFAIR_APP_KEY"]
BASE    = "https://historicdata.betfair.com"

def probe(label, method, url, **kwargs):
    try:
        fn = requests.get if method == "GET" else requests.post
        r = fn(url, timeout=15, **kwargs)
        snippet = r.text[:300].replace("\n", " ")
        print(f"  [{r.status_code}] {label}")
        print(f"         → {snippet}\n")
        return r.status_code, r.text
    except Exception as e:
        print(f"  [ERR] {label}: {e}\n")
        return None, None

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ssoid", required=True)
    args = p.parse_args()
    ssoid = args.ssoid

    print("=== Betfair Historical Data API probe ===\n")

    # Header variants
    h1 = {"ssoid": ssoid, "appkey": APP_KEY}
    h2 = {"X-Authentication": ssoid, "X-Application": APP_KEY}
    h3 = {"ssoid": ssoid, "appkey": APP_KEY, "Content-Type": "application/json"}
    h4 = {"X-Authentication": ssoid, "X-Application": APP_KEY, "Content-Type": "application/json"}

    # Endpoint variants
    endpoints = [
        "/api/GetMyData",
        "/api/listFiles",
        "/api/ListAvailableData",
        "/api/list",
    ]

    for ep in endpoints:
        url = BASE + ep
        print(f"── {url} ──")
        probe("GET  + ssoid/appkey headers",    "GET",  url, headers=h1)
        probe("GET  + X-Auth/X-App headers",    "GET",  url, headers=h2)
        probe("POST + ssoid/appkey headers",    "POST", url, headers=h3, json={})
        probe("POST + X-Auth/X-App headers",    "POST", url, headers=h4, json={})

    # Also try with SSOID as cookie (browser-style)
    print("── Cookie auth (GET /api/GetMyData) ──")
    probe("GET + ssoid cookie", "GET", BASE + "/api/GetMyData",
          cookies={"ssoid": ssoid},
          headers={"appkey": APP_KEY})

    # Check if there's a Swagger/docs page
    print("── Info pages ──")
    probe("GET /api",           "GET", BASE + "/api")
    probe("GET /api/swagger",   "GET", BASE + "/api/swagger")
    probe("GET /docs",          "GET", BASE + "/docs")

if __name__ == "__main__":
    main()
