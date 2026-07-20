"""
Paper-trading dashboard generator → results/dashboard.html
==========================================================
Self-contained HTML (inline CSS + SVG, no dependencies, no server) regenerated
by the scheduler after every cycle. Auto-refreshes in the browser every 2 min.

Open it:  open results/dashboard.html
"""

from __future__ import annotations
import csv
import html
import json
import os
from collections import defaultdict
from datetime import datetime, timezone

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.path.join(PROJ, "live", "paper_state.json")
CYCLE_LOG = os.path.join(PROJ, "results", "scheduler_cycles.log")
LOGS = {"tennis": os.path.join(PROJ, "results", "tennis_paper_log.csv"),
        "football": os.path.join(PROJ, "results", "football_paper_log.csv"),
        "drawfade": os.path.join(PROJ, "results", "drawfade_paper_log.csv")}
PINNACLE_SPORTS = ("tennis", "football")   # share one bank — one portfolio
DRAWFADE_SPORTS = ("drawfade",)            # separate strategy, own bank
SETTLE_CSV = os.path.join(PROJ, "results", "settlements.csv")
OUT = os.path.join(PROJ, "results", "dashboard.html")

BACKTEST_REF = [
    ("Tennis dog 2.0–3.0 (ATP cut)", "+11.8%", "6/6 yrs, WF holds", "≈320/yr"),
    ("E3 League 2 · Lay Away", "+22.3%", "both halves ✓", "≈25/yr"),
    ("N1 Eredivisie · Lay Draw", "+21.2%", "both halves ✓", "≈9/yr"),
    ("P1 Primeira · Lay Away", "+14.0%", "both halves ✓", "≈24/yr"),
    ("T1 Süper Lig · Lay Away", "+6.0%", "both halves ✓", "≈22/yr"),
    ("I2 Serie B · Lay Home", "+5.3%", "both halves ✓", "≈29/yr"),
    ("PINNACLE PORTFOLIO (flat)", "+9.8%", "Sharpe 1.68", "≈510/yr"),
]
DRAWFADE_BACKTEST_REF = [
    # Real timestamped Betfair prices, walk-forward (fit <2023-07, test after),
    # best checkpoint T-2h. See results/2026-07-15_drawfade_honest_backtest.txt
    ("DrawFade E1 Championship @6h", "+6.8%", "walk-forward", "≈120/yr"),
    ("DrawFade E2 League 1 @6h", "+8.0%", "walk-forward", "≈280/yr"),
    ("DrawFade E3 League 2 @6h", "−3.0%", "unconfirmed, n=95", "≈35/yr"),
    ("DRAWFADE COMBINED @2h (real BF)", "+9.4%", "Sharpe 1.31 (ann.)", "≈430/yr"),
]


# ── data loading ──────────────────────────────────────────────────────────────
def _load_rows() -> list[dict]:
    rows = []
    for sport, path in LOGS.items():
        if not os.path.exists(path):
            continue
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                r["sport"] = sport
                r["fires_b"] = str(r.get("fires", "")).lower() == "true"
                try:
                    r["stake_f"] = float(r.get("topup_stake") or 0)
                    r["liab_f"] = float(r.get("topup_liability") or 0)
                except ValueError:
                    r["stake_f"] = r["liab_f"] = 0.0
                rows.append(r)
    rows.sort(key=lambda r: r.get("ts", ""))
    return rows


def _load_state() -> dict:
    try:
        return json.load(open(STATE_PATH))
    except Exception:
        return {}


def _load_settlements() -> list[dict]:
    rows = []
    if os.path.exists(SETTLE_CSV):
        with open(SETTLE_CSV, newline="") as f:
            for r in csv.DictReader(f):
                try:
                    r["pnl_f"] = float(r.get("pnl") or 0)
                except ValueError:
                    r["pnl_f"] = 0.0
                r["won_b"] = str(r.get("won", "")).lower() == "true"
                r["void_b"] = str(r.get("void", "")).lower() == "true"
                rows.append(r)
    return rows


def _last_cycle_lines() -> dict:
    out = {}
    if os.path.exists(CYCLE_LOG):
        for line in open(CYCLE_LOG):
            for sport in ("tennis", "football", "drawfade"):
                if f"  {sport}:" in line:
                    out[sport] = line.strip()
    return out


def _credits_left(cycle_lines: dict) -> str:
    for line in cycle_lines.values():
        if "credits_left=" in line:
            v = line.rsplit("credits_left=", 1)[1].split()[0]
            if v not in ("None", ""):
                return v
    return "–"


# ── SVG charts ────────────────────────────────────────────────────────────────
def _empty_panel(msg: str) -> str:
    return (f'<div class="empty">{html.escape(msg)}</div>')


def daily_activity_svg(rows: list[dict]) -> str:
    """Grouped bars per day: evaluations (blue) vs fired signals (aqua)."""
    by_day = defaultdict(lambda: [0, 0])
    for r in rows:
        d = (r.get("ts") or "")[:10]
        if not d:
            continue
        by_day[d][0] += 1
        if r["fires_b"]:
            by_day[d][1] += 1
    days = sorted(by_day)[-14:]
    if not days:
        return _empty_panel("No evaluations logged yet — the chart populates once "
                            "fixtures enter their entry windows.")
    W, H, pad_l, pad_b, pad_t = 640, 200, 30, 26, 8
    plot_w, plot_h = W - pad_l - 8, H - pad_b - pad_t
    peak = max(max(v) for v in by_day.values()) or 1
    group_w = plot_w / len(days)
    bar_w = min(14, group_w * 0.32)
    parts = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Evaluations and signals per day">']
    # gridlines (quarters)
    for i in range(1, 4):
        y = pad_t + plot_h * i / 4
        parts.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{W-8}" y2="{y:.1f}" class="grid"/>')
        parts.append(f'<text x="{pad_l-4}" y="{y+3:.1f}" class="axis" text-anchor="end">{round(peak*(4-i)/4)}</text>')
    for i, d in enumerate(days):
        ev, sig = by_day[d]
        cx = pad_l + group_w * (i + 0.5)
        for j, (val, cls) in enumerate([(ev, "s1"), (sig, "s2")]):
            if val == 0 and j == 1:
                continue
            bh = plot_h * val / peak
            x = cx - bar_w - 1 + j * (bar_w + 2)
            y = pad_t + plot_h - bh
            parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{max(bh,1):.1f}" '
                         f'rx="2" class="{cls}"><title>{d}: {val} {"signals" if j else "evaluations"}</title></rect>')
            if j == 1 and val:   # direct label on aqua (contrast relief)
                parts.append(f'<text x="{x+bar_w/2:.1f}" y="{y-3:.1f}" class="dlabel" text-anchor="middle">{val}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{H-8}" class="axis" text-anchor="middle">{d[5:]}</text>')
    parts.append(f'<line x1="{pad_l}" y1="{pad_t+plot_h:.1f}" x2="{W-8}" y2="{pad_t+plot_h:.1f}" class="baseline"/>')
    parts.append("</svg>")
    legend = ('<div class="legend"><span><i class="chip s1bg"></i>Evaluations</span>'
              '<span><i class="chip s2bg"></i>Signals fired</span></div>')
    return legend + "".join(parts)


def cumulative_liability_svg(rows: list[dict]) -> str:
    fills = [r for r in rows if r["fires_b"]]
    if len(fills) < 2:
        return _empty_panel("Populates after the first paper fills are logged.")
    W, H, pad_l, pad_b, pad_t = 640, 180, 44, 22, 8
    plot_w, plot_h = W - pad_l - 8, H - pad_b - pad_t
    cum, total = [], 0.0
    for r in fills:
        total += r["liab_f"]
        cum.append((r["ts"][:16].replace("T", " "), total))
    peak = cum[-1][1] or 1
    pts = []
    for i, (_, v) in enumerate(cum):
        x = pad_l + plot_w * (i / (len(cum) - 1))
        y = pad_t + plot_h * (1 - v / peak)
        pts.append(f"{x:.1f},{y:.1f}")
    svg = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Cumulative intended liability">']
    for i in range(1, 4):
        y = pad_t + plot_h * i / 4
        svg.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{W-8}" y2="{y:.1f}" class="grid"/>')
        svg.append(f'<text x="{pad_l-4}" y="{y+3:.1f}" class="axis" text-anchor="end">£{peak*(4-i)/4:,.0f}</text>')
    svg.append(f'<polyline points="{" ".join(pts)}" class="line1"/>')
    lx, ly = pts[-1].split(",")
    svg.append(f'<circle cx="{lx}" cy="{ly}" r="4" class="s1"><title>£{peak:,.0f} total intended liability</title></circle>')
    svg.append(f'<text x="{float(lx)-6}" y="{float(ly)-8}" class="dlabel" text-anchor="end">£{peak:,.0f}</text>')
    svg.append(f'<line x1="{pad_l}" y1="{pad_t+plot_h:.1f}" x2="{W-8}" y2="{pad_t+plot_h:.1f}" class="baseline"/>')
    svg.append("</svg>")
    return "".join(svg)


# ── HTML assembly ─────────────────────────────────────────────────────────────
def _tile(label: str, value: str, note: str = "") -> str:
    return (f'<div class="tile"><div class="tlabel">{html.escape(label)}</div>'
            f'<div class="tvalue">{html.escape(value)}</div>'
            f'<div class="tnote">{html.escape(note)}</div></div>')


def _table(headers: list[str], rows: list[list[str]], empty_msg: str) -> str:
    if not rows:
        return _empty_panel(empty_msg)
    h = "".join(f"<th>{html.escape(c)}</th>" for c in headers)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>"
                   for r in rows)
    return f'<div class="tscroll"><table><thead><tr>{h}</tr></thead><tbody>{body}</tbody></table></div>'


def generate(out_path: str = OUT) -> str:
    rows = _load_rows()
    state = _load_state()
    cyc = _last_cycle_lines()
    settlements = _load_settlements()
    now = datetime.now(timezone.utc)

    fills = [r for r in rows if r["fires_b"]]

    def _portfolio_stats(sports):
        sub_rows = [r for r in rows if r["sport"] in sports]
        sub_fills = [r for r in sub_rows if r["fires_b"]]
        open_liab = sum(v for sp in sports for v in state.get(sp, {}).values()
                        if isinstance(v, (int, float)))
        sub_settle = [s for s in settlements if s.get("sport") in sports]
        pnl = sum(s["pnl_f"] for s in sub_settle)
        decided = [s for s in sub_settle if not s["void_b"]]
        wl = f"{sum(1 for s in decided if s['won_b'])}–{sum(1 for s in decided if not s['won_b'])}"
        stakes = sum(float(s.get("stake") or 0) for s in decided)
        yld = f"{pnl/stakes*100:+.1f}%" if stakes > 0 else "–"
        return dict(rows=sub_rows, fills=sub_fills, open_liab=open_liab, pnl=pnl,
                   wl=wl, yld=yld, n_settled=len(decided))

    pin = _portfolio_stats(PINNACLE_SPORTS)
    dfd = _portfolio_stats(DRAWFADE_SPORTS)
    bank = state.get("bank", 2000.0)
    drawfade_bank = state.get("drawfade_bank", 2000.0)

    def _lay_label(r):
        if r.get("lay_player"):
            return r["lay_player"]
        outcome_word = {"D": "Draw", "H": "Home", "A": "Away"}.get(r.get("outcome"), r.get("outcome", ""))
        return f'{r.get("division","")} {outcome_word}'

    sig_rows = [[r["ts"][5:16].replace("T", " "), r["sport"],
                 r.get("event", ""), _lay_label(r),
                 r.get("pinnacle_dog") or r.get("pinnacle_price", ""),
                 r.get("bf_lay_price", ""), r.get("ratio", ""),
                 f'£{r["stake_f"]:.2f}'] for r in reversed(fills[-20:])]
    ev_rows = [[r["ts"][5:16].replace("T", " "), r["sport"],
                r.get("event", "")[:34], r.get("ratio", ""),
                "✓" if r["fires_b"] else "·", r.get("reason", "")[:44]]
               for r in reversed(rows[-15:])]
    ref_rows = [list(t) for t in BACKTEST_REF]
    dfd_ref_rows = [list(t) for t in DRAWFADE_BACKTEST_REF]

    status_bits = []
    for sport in ("tennis", "football", "drawfade"):
        line = cyc.get(sport, "no cycle yet")
        seg = line.split(f"{sport}:", 1)[-1].strip() if f"{sport}:" in line else line
        last = (state.get("last_run", {}) or {}).get(sport, "–")
        label = "no live feed used (Betfair only)" if sport == "drawfade" else "last odds fetch"
        status_bits.append(f'<div class="srow"><b>{sport.title()}</b>'
                           f'<span class="mono">{html.escape(seg)}</span>'
                           f'<span class="muted">{label}: {html.escape(str(last)[:16])}</span></div>')

    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="120">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Quant Betting — Paper Trading</title>
<style>
:root {{
  --surface:#fcfcfb; --page:#f9f9f7; --ink:#0b0b0b; --ink2:#52514e; --muted:#898781;
  --grid:#e1e0d9; --base:#c3c2b7; --border:rgba(11,11,11,.10);
  --s1:#2a78d6; --s2:#1baf7a; --good:#0ca30c;
}}
@media (prefers-color-scheme: dark) {{ :root {{
  --surface:#1a1a19; --page:#0d0d0d; --ink:#fff; --ink2:#c3c2b7; --muted:#898781;
  --grid:#2c2c2a; --base:#383835; --border:rgba(255,255,255,.10);
  --s1:#3987e5; --s2:#199e70; --good:#0ca30c;
}} }}
* {{ box-sizing:border-box; margin:0 }}
body {{ background:var(--page); color:var(--ink);
  font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif; padding:20px; }}
h1 {{ font-size:17px; }} h2 {{ font-size:13px; color:var(--ink2); margin:0 0 8px;
  text-transform:uppercase; letter-spacing:.04em; }}
.sub {{ color:var(--muted); font-size:12px; margin:2px 0 16px }}
.grid2 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:14px }}
.card {{ background:var(--surface); border:1px solid var(--border); border-radius:10px;
  padding:14px 16px; margin-bottom:14px; }}
.tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(130px,1fr)); gap:10px;
  margin-bottom:14px }}
.tile {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:12px 14px }}
.tlabel {{ font-size:11px; color:var(--muted); text-transform:uppercase; letter-spacing:.05em }}
.tvalue {{ font-size:26px; font-weight:650; margin-top:2px }}
.tnote {{ font-size:11px; color:var(--ink2) }}
.empty {{ border:1.5px dashed var(--base); border-radius:8px; padding:22px; text-align:center;
  color:var(--muted); font-size:12.5px }}
table {{ border-collapse:collapse; width:100%; font-size:12.5px }}
th {{ text-align:left; color:var(--muted); font-weight:500; padding:4px 10px 6px 0;
  border-bottom:1px solid var(--grid); white-space:nowrap }}
td {{ padding:5px 10px 5px 0; border-bottom:1px solid var(--grid);
  font-variant-numeric:tabular-nums; white-space:nowrap }}
.tscroll {{ overflow-x:auto }}
svg {{ width:100%; height:auto; display:block }}
.grid {{ stroke:var(--grid); stroke-width:1 }}
.baseline {{ stroke:var(--base); stroke-width:1 }}
.axis {{ fill:var(--muted); font-size:10px }}
.dlabel {{ fill:var(--ink2); font-size:10px; font-weight:600 }}
.s1 {{ fill:var(--s1) }} .s2 {{ fill:var(--s2) }}
.s1bg {{ background:var(--s1) }} .s2bg {{ background:var(--s2) }}
.line1 {{ fill:none; stroke:var(--s1); stroke-width:2; stroke-linejoin:round }}
.legend {{ display:flex; gap:16px; font-size:12px; color:var(--ink2); margin-bottom:6px }}
.chip {{ display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:5px }}
.srow {{ display:flex; gap:12px; align-items:baseline; padding:5px 0;
  border-bottom:1px solid var(--grid); flex-wrap:wrap }}
.srow b {{ min-width:70px }}
.mono {{ font-family:ui-monospace,Menlo,monospace; font-size:11.5px; color:var(--ink2) }}
.muted {{ color:var(--muted); font-size:11.5px }}
.banner {{ background:var(--surface); border:1px solid var(--border); border-left:3px solid var(--s1);
  border-radius:8px; padding:10px 14px; font-size:12.5px; color:var(--ink2); margin-bottom:14px }}
</style></head><body>
<h1>Quant Betting — Paper Trading</h1>
<div class="sub">Two independent strategies, separately banked, both on real Betfair prices ·
generated {now.strftime('%Y-%m-%d %H:%M UTC')} · auto-refreshes every 2 min</div>

<h2 style="margin-top:4px">Pinnacle Portfolio (tennis + football, shared bank)</h2>
<div class="tiles">
{_tile("Paper bank", f"£{bank:,.0f}", "start £2,000")}
{_tile("Settled P&L", f"£{pin['pnl']:+,.0f}", f"record {pin['wl']}")}
{_tile("Live yield", pin['yld'], "vs backtest +9.8%")}
{_tile("Signals fired", str(len(pin['fills'])), f"{len(pin['rows'])} evaluations")}
{_tile("Open paper liability", f"£{pin['open_liab']:,.0f}", "¹⁄₃-Kelly, £200 cap")}
{_tile("Odds credits left", _credits_left(cyc), "free tier: 500/mo")}
</div>

<div class="banner"><b>Calendar:</b> next live windows — tennis: Canadian Open (~late&nbsp;July);
football: EFL from early&nbsp;August, T1/I2/P1/N1 mid-August. The scheduler idles cheaply until then.</div>

<h2 style="margin-top:22px">DrawFade (Championship/L1/L2 draws, Betfair-only, separate bank)</h2>
<div class="tiles">
{_tile("Paper bank", f"£{drawfade_bank:,.0f}", "start £2,000")}
{_tile("Settled P&L", f"£{dfd['pnl']:+,.0f}", f"record {dfd['wl']}")}
{_tile("Live yield", dfd['yld'], "vs backtest +9.4%")}
{_tile("Signals fired", str(len(dfd['fills'])), f"{len(dfd['rows'])} evaluations")}
{_tile("Open paper liability", f"£{dfd['open_liab']:,.0f}", "single-shot, £200 cap")}
</div>
<div class="banner">Re-validated on real timestamped Betfair prices (not the B365 proxy the original
backtest used) — yield held (+9.4%) but Sharpe roughly halved (2.33→1.31), and edge is
STRONGEST close to kickoff (~T-2h), unlike the Pinnacle strategies. E3 League 2 is unconfirmed
(negative in this cut, thin sample) — watch closely before trusting it.</div>

<div class="card"><h2>Scheduler status</h2>{''.join(status_bits)}
<div class="muted" style="margin-top:6px">Cycles run: {state.get("cycles", 0)}</div></div>

<div class="grid2">
<div class="card"><h2>Daily activity (last 14 days)</h2>{daily_activity_svg(rows)}</div>
<div class="card"><h2>Cumulative intended liability</h2>{cumulative_liability_svg(rows)}</div>
</div>

<div class="card"><h2>Settled bets (latest 20)</h2>
{_table(["Settled","Sport","Event","Lay","Price","Stake","Result","P&L"],
        [[s.get("ts_settled","")[5:16].replace("T"," "), s.get("sport",""),
          s.get("event","")[:34], s.get("lay",""), s.get("price",""),
          f'£{float(s.get("stake") or 0):.2f}',
          "VOID" if s["void_b"] else ("WON" if s["won_b"] else "LOST"),
          f'£{s["pnl_f"]:+.2f}'] for s in reversed(settlements[-20:])],
        "No settled bets yet — fills settle automatically ~3h after each match ends.")}</div>

<div class="card"><h2>Signals fired (latest 20)</h2>
{_table(["Time (UTC)","Sport","Event","Lay","Pinnacle","BF lay","Ratio","Stake"], sig_rows,
        "No signals yet — they appear here the moment a live divergence clears the threshold.")}</div>

<div class="card"><h2>Recent evaluations (latest 15)</h2>
{_table(["Time (UTC)","Sport","Event","Ratio","Fires","Reason"], ev_rows,
        "No fixtures inside their entry windows yet.")}</div>

<div class="card"><h2>Pinnacle backtest reference — what live should converge to</h2>
{_table(["Strategy","Yield","Robustness","Volume"], ref_rows, "")}
<div class="muted" style="margin-top:6px">Honest walk-forward numbers (flat stakes, 2% commission,
real timestamped prices). Compare the live log against these as fills accumulate.</div></div>

<div class="card"><h2>DrawFade backtest reference</h2>
{_table(["Strategy","Yield","Robustness","Volume"], dfd_ref_rows, "")}
<div class="muted" style="margin-top:6px">Walk-forward on B365 entry (proxy, not real Betfair prices)
— see the caveat banner above. This is the number the live log needs to beat expectations of.</div></div>

</body></html>"""

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        f.write(page)
    return out_path


if __name__ == "__main__":
    print("wrote", generate())
