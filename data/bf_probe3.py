"""Probe GetCollectionOptions (correct body) and DownloadListOfFiles (POST variants)."""
import os
import argparse, requests

APP_KEY = os.environ["BETFAIR_APP_KEY"]
HDR = lambda s: {"ssoid": s, "appkey": APP_KEY, "Content-Type": "application/json"}
BASE = "https://historicdata.betfair.com"

def post(ssoid, path, body):
    r = requests.post(BASE + path, headers=HDR(ssoid), json=body, timeout=15)
    print(f"  POST {path}")
    print(f"  body: {body}")
    print(f"  [{r.status_code}] {r.text[:600]}\n")
    return r

p = argparse.ArgumentParser()
p.add_argument("--ssoid", required=True)
args = p.parse_args()
s = args.ssoid

print("=== GetCollectionOptions (correct required fields) ===\n")

# Validation said: toYear, fromYear, plan, sport must not be null/blank
post(s, "/api/GetCollectionOptions", {
    "sport": "Soccer", "plan": "Basic Plan", "fromYear": 2019, "toYear": 2025
})

post(s, "/api/GetCollectionOptions", {
    "sport": "Soccer", "plan": "Basic Plan", "fromYear": 2019, "toYear": 2025,
    "marketTypesToInclude": ["MATCH_ODDS"]
})

print("=== DownloadListOfFiles (POST variants) ===\n")

# Try original format with filePathList
post(s, "/api/DownloadListOfFiles", {"filePathList": ["/Soccer/2019/Aug/27/1.123456789.bz2"]})
post(s, "/api/DownloadListOfFiles", {"filePath": "/Soccer/2019/Aug/27/1.123456789.bz2"})

# Try with purchaseItemId
post(s, "/api/DownloadListOfFiles", {
    "purchaseItemId": 227447,
    "forDate": "2019-08-01T00:00:00"
})
