"""Probe Betfair historical data API for file listing endpoints."""
import os
import argparse, requests

APP_KEY = os.environ["BETFAIR_APP_KEY"]
SSOID_HDR = lambda s: {"ssoid": s, "appkey": APP_KEY}
BASE = "https://historicdata.betfair.com"

def get(ssoid, path, params=None):
    r = requests.get(BASE + path, headers=SSOID_HDR(ssoid), params=params, timeout=15)
    print(f"  GET {path} {params or ''} → [{r.status_code}] {r.text[:400]}\n")
    return r

def post(ssoid, path, body):
    r = requests.post(BASE + path, headers={**SSOID_HDR(ssoid), "Content-Type":"application/json"},
                      json=body, timeout=15)
    print(f"  POST {path} {body} → [{r.status_code}] {r.text[:400]}\n")
    return r

p = argparse.ArgumentParser()
p.add_argument("--ssoid", required=True)
args = p.parse_args()
s = args.ssoid

print("=== File listing endpoints ===\n")
get(s, "/api/GetCollectionOptions")
get(s, "/api/GetCollectionOptions", {"purchaseItemId": 227447})
get(s, "/api/GetCollectionOptions", {"purchaseItemId": 227447, "year": 2019, "month": 8})
post(s, "/api/GetCollectionOptions", {"purchaseItemId": 227447})

get(s, "/api/ListAvailableFiles")
get(s, "/api/ListAvailableFiles", {"purchaseItemId": 227447, "forDate": "2019-08-01"})

get(s, "/api/GetFiles", {"purchaseItemId": 227447, "forDate": "2019-08-01"})
get(s, "/api/Browse", {"purchaseItemId": 227447})

# Try downloading directly with known soccer path patterns
print("=== Direct path download probes ===\n")
get(s, "/api/DownloadListOfFiles", {"filePath": "/Soccer/2019/Aug/"})
get(s, "/api/DownloadListOfFiles", {"filePath": "Soccer/2019/Aug/"})
get(s, "/api/DownloadListOfFiles", {"purchaseItemId": 227447, "forDate": "2019-08-01"})
