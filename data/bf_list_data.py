"""Dump full GetMyData response to see all purchased items."""
import os
import argparse, json, requests

APP_KEY = os.environ["BETFAIR_APP_KEY"]

p = argparse.ArgumentParser()
p.add_argument("--ssoid", required=True)
args = p.parse_args()

resp = requests.get(
    "https://historicdata.betfair.com/api/GetMyData",
    headers={"ssoid": args.ssoid, "appkey": APP_KEY},
    timeout=30,
)
print(f"Status: {resp.status_code}")
data = resp.json()
print(f"Total items: {len(data)}\n")
for item in data:
    print(json.dumps(item))
