"""
DrawFade — ALL leagues we have real timestamped Betfair data for.
==================================================================
DrawFade needs no Pinnacle data (pure Betfair-implied-prob vs historical draw
frequency), so unlike the Pinnacle strategies it can be tested on every
division we've matched Betfair markets for — all 14, not just E1/E2/E3.

Same walk-forward discipline as drawfade_honest_backtest.py: draw frequency
fit on matches before TRAIN_END, evaluated only on matches after TEST_START.
Checkpoint fixed at T-2h (validated best checkpoint from the E1/E2/E3 run —
edge is strongest close to kickoff for this strategy).
"""
import os
import glob
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
THRESHOLD = 1.06
CP = "2h"
TRAIN_END = pd.Timestamp("2023-07-01")
TEST_START = pd.Timestamp("2023-07-01")

ALL_LEAGUES = ["E0", "E1", "E2", "E3", "SP1", "SP2", "I1", "I2",
              "T1", "N1", "P1", "D1", "F1", "B1"]
NAMES = {
    "E0": "Premier League", "E1": "Championship", "E2": "League 1", "E3": "League 2",
    "SP1": "La Liga", "SP2": "La Liga 2", "I1": "Serie A", "I2": "Serie B",
    "T1": "Süper Lig", "N1": "Eredivisie", "P1": "Primeira Liga",
    "D1": "Bundesliga", "F1": "Ligue 1", "B1": "Jupiler Pro League",
}


def load_fd(div):
    frames = []
    for f in glob.glob(os.path.join(BASE, f"data/cache/*_{div}.csv")):
        df = pd.read_csv(f, low_memory=False)
        df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
        frames.append(df)
    return pd.concat(frames, ignore_index=True).dropna(subset=["Date"]) if frames else pd.DataFrame()


def build_dataset():
    matches = pd.read_csv(os.path.join(BASE, "data/matching/football_to_betfair_matches.csv"),
                          low_memory=False)
    matches["betfair_market_id"] = matches["betfair_market_id"].astype(str)
    matches["date"] = pd.to_datetime(matches["date"], errors="coerce")
    tl = pd.read_csv(os.path.join(BASE, "data/basic_ltp_timeline.csv"), low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)
    tl_idx = tl.set_index("market_id").to_dict("index")

    rows = []
    for div in ALL_LEAGUES:
        fd = load_fd(div)
        if fd.empty:
            continue
        m = matches[matches["division"] == div]
        merged = m.merge(fd, left_on=["date", "home_team", "away_team"],
                         right_on=["Date", "HomeTeam", "AwayTeam"], how="inner")
        for _, r in merged.iterrows():
            tlr = tl_idx.get(str(r["betfair_market_id"]))
            if tlr is None:
                continue
            ftr = r.get("FTR")
            if not isinstance(ftr, str):
                continue
            draw_sel = r.get("betfair_draw_selection_id")
            draw_price = None
            for j in range(3):
                if tlr.get(f"rid{j}") == draw_sel:
                    draw_price = tlr.get(f"p{j}_{CP}")
                    break
            if draw_price is None:
                continue
            rows.append({"date": r["date"], "division": div, "ftr": ftr,
                        "draw_price": draw_price})
    return pd.DataFrame(rows)


def fit_draw_freq(df, before_date):
    hist = df[df["date"] < before_date]
    out = {}
    for div, g in hist.groupby("division"):
        if len(g) >= 50:
            out[div] = (g["ftr"] == "D").mean()
    return out


def backtest(df, freq_by_league, threshold, date_from=None):
    sub = df.dropna(subset=["draw_price"])
    if date_from is not None:
        sub = sub[sub["date"] >= date_from]
    rets = []
    for _, r in sub.iterrows():
        freq = freq_by_league.get(r["division"])
        if freq is None:
            continue
        price = r["draw_price"]
        if pd.isna(price) or price <= 1.0:
            continue
        bf_implied = 1.0 / price
        if bf_implied / freq <= threshold:
            continue
        won = (r["ftr"] != "D")
        pnl = (1 - COMMISSION) if won else -(price - 1)
        rets.append({"pnl": pnl, "division": r["division"], "year": r["date"].year})
    return pd.DataFrame(rets)


def stats(b):
    if len(b) < 15:
        return None
    ret = b["pnl"].values
    sh = ret.mean() / ret.std() if ret.std() > 0 else 0
    return {"n": len(b), "yield": ret.mean() * 100, "win": (b["pnl"] > 0).mean() * 100, "sh": sh}


if __name__ == "__main__":
    print(f"Building dataset for all {len(ALL_LEAGUES)} leagues @ checkpoint {CP}...")
    df = build_dataset()
    print(f"Total matched fixtures with a draw price: {len(df)}")
    print(f"By league: {df['division'].value_counts().to_dict()}\n")

    freq_wf = fit_draw_freq(df, TRAIN_END)
    print(f"Draw frequency (fit on matches before {TRAIN_END.date()}):")
    for div in ALL_LEAGUES:
        if div in freq_wf:
            print(f"  {div} {NAMES[div]:<20} {freq_wf[div]*100:.1f}%")
    print()

    test_span_yrs = (df["date"].max() - TEST_START).days / 365.25
    print(f"Walk-forward test span: {test_span_yrs:.2f} years\n")

    print("="*100)
    print(f"DRAWFADE — ALL LEAGUES — walk-forward, checkpoint {CP}, threshold {THRESHOLD}")
    print("="*100)
    print(f"  {'League':<22}{'Bets':>6}{'Yield':>8}{'Win%':>6}{'Sharpe':>8}{'AnnSharpe':>10}   Verdict")
    print("  " + "-"*94)

    results = []
    for div in ALL_LEAGUES:
        if div not in freq_wf:
            continue
        sub = df[df["division"] == div]
        b = backtest(sub, freq_wf, THRESHOLD, date_from=TEST_START)
        s = stats(b)
        if s is None:
            print(f"  {NAMES[div]:<22}  insufficient data (n<15)")
            continue
        ann = s["sh"] * np.sqrt(s["n"] / test_span_yrs)
        verdict = "KEEP" if (s["yield"] > 0 and ann > 0.5) else ("watch" if s["yield"] > 0 else "CUT")
        results.append((div, s, ann, verdict))
        print(f"  {NAMES[div]:<22}{s['n']:>6}{s['yield']:>+7.2f}%{s['win']:>5.1f}%"
              f"{s['sh']:>8.4f}{ann:>10.2f}   {verdict}")

    print("\n" + "="*100)
    print("SUMMARY — leagues worth deploying live (yield>0, annualized Sharpe>0.5)")
    print("="*100)
    keep = [r for r in results if r[3] == "KEEP"]
    for div, s, ann, v in sorted(keep, key=lambda x: -x[2]):
        print(f"  {div} {NAMES[div]:<20} yield {s['yield']:>+6.2f}%  n={s['n']:<5}  ann Sharpe {ann:.2f}")

    print(f"\nCombined across KEEP leagues:")
    keep_divs = [r[0] for r in keep]
    b_all = backtest(df[df["division"].isin(keep_divs)], freq_wf, THRESHOLD, date_from=TEST_START)
    s = stats(b_all)
    if s:
        ann = s["sh"] * np.sqrt(s["n"] / test_span_yrs)
        print(f"  n={s['n']}  yield {s['yield']:+.2f}%  win {s['win']:.1f}%  ann Sharpe {ann:.2f}")
