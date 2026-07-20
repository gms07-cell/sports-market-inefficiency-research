"""Targeted probe with longer timeouts and narrower scope."""
import os
import argparse, requests

APP_KEY = os.environ["BETFAIR_APP_KEY"]
HDR = lambda s: {"ssoid": s, "appkey": APP_KEY, "Content-Type": "application/json"}
BASE = "https://historicdata.betfair.com"

def post(ssoid, path, body, timeout=90):
    print(f"  POST {path} {body}  (timeout={timeout}s) ...", flush=True)
    try:
        r = requests.post(BASE + path, headers=HDR(ssoid), json=body, timeout=timeout)
        print(f"  [{r.status_code}] {r.text[:800]}\n")
        return r
    except Exception as e:
        print(f"  ERROR: {e}\n")
        return None

p = argparse.ArgumentParser()
p.add_argument("--ssoid", required=True)
args = p.parse_args()
s = args.ssoid

print("=== GetCollectionOptions — single month, 90s timeout ===\n")
post(s, "/api/GetCollectionOptions", {
    "sport": "Soccer",
    "plan": "Basic Plan",
    "fromYear": 2019,
    "toYear": 2019,
    "fromMonth": 8,
    "toMonth": 8,
})

post(s, "/api/GetCollectionOptions", {
    "sport": "Soccer",
    "plan": "Basic Plan",
    "fromYear": 2019,
    "toYear": 2019,
})

print("=== DownloadListOfFiles — POST with filePathList ===\n")
# Known horse racing path structure from your local files: BASIC/{year}/{Month}/{eventId}/{marketId}.bz2
# Soccer equivalent is likely the same pattern under Soccer/
post(s, "/api/DownloadListOfFiles", {
    "filePathList": ["/Soccer/2019/Aug/"]
}, timeout=30)

post(s, "/api/DownloadListOfFiles", {
    "filePathList": ["Soccer/2019/Aug/"]
}, timeout=30)

# Maybe it wants purchaseItemId + date instead of a path
post(s, "/api/DownloadListOfFiles", {
    "purchaseItemId": 227447,
    "forDate": "2019-08-01T00:00:00"
}, timeout=30)
