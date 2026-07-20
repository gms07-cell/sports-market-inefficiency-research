"""
Terminal dashboard using the `rich` library.
Renders live P&L, open bets, bank balance, and strategy performance.
"""

import logging
from datetime import datetime, timezone

from rich.console import Console
from rich.table import Table
from rich.live import Live
from rich.panel import Panel
from rich.columns import Columns
from rich.text import Text
from rich import box

from monitoring.logger import get_open_bets, get_pnl_summary

log = logging.getLogger(__name__)
console = Console()


def render_dashboard(
    bank_gbp: float,
    signals_today: list,
    paper_trade: bool = True,
) -> None:
    """Print a one-shot dashboard snapshot to the terminal."""
    mode_label = "[yellow]PAPER[/yellow]" if paper_trade else "[bold red]LIVE[/bold red]"

    # Header
    console.rule(f"[bold cyan]Quant Betting Dashboard  {mode_label}  "
                 f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")

    # Bank + P&L summary
    summary = get_pnl_summary()
    pnl_colour = "green" if (summary.get("total") or 0) >= 0 else "red"
    info_text = (
        f"Bank: £{bank_gbp:.2f}  |  "
        f"Total P&L: [{pnl_colour}]£{summary.get('total', 0):.2f}[/{pnl_colour}]  |  "
        f"Bets: {summary.get('n', 0)}  |  "
        f"Wins: {summary.get('wins', 0)}"
    )
    console.print(Panel(info_text, title="Account", border_style="cyan"))

    # Signals table
    if signals_today:
        sig_table = Table(
            "Strategy", "Match", "Mkt", "Sel", "Side",
            "Model%", "BF%", "Edge", "Odds", "Stake",
            box=box.SIMPLE_HEAVY, show_header=True, header_style="bold magenta",
        )
        for sig in signals_today[:20]:
            edge_colour = "green" if sig.edge > 0.05 else "yellow"
            sig_table.add_row(
                sig.strategy,
                f"{sig.home_team[:12]} v {sig.away_team[:12]}",
                sig.market_type.replace("_", " ")[:12],
                sig.selection,
                sig.side,
                f"{sig.model_prob:.1%}",
                f"{sig.betfair_prob:.1%}",
                f"[{edge_colour}]{sig.edge:.1%}[/{edge_colour}]",
                f"{sig.betfair_odds:.2f}",
                f"£{sig.kelly_stake:.2f}",
            )
        console.print(Panel(sig_table, title=f"Today's Signals ({len(signals_today)})",
                            border_style="magenta"))
    else:
        console.print(Panel("[dim]No signals today[/dim]", title="Today's Signals",
                            border_style="dim"))

    # Open bets table
    open_bets = get_open_bets()
    if open_bets:
        bet_table = Table(
            "ID", "Strategy", "Market", "Sel", "Side", "Odds", "Stake", "Status",
            box=box.SIMPLE_HEAVY, show_header=True, header_style="bold blue",
        )
        for b in open_bets[:15]:
            status_colour = "yellow" if b["status"] == "PENDING" else "green"
            bet_table.add_row(
                str(b["id"]),
                b["strategy"],
                b["market_id"][-8:],
                b["selection_id"][-6:] if b["selection_id"] else "",
                b["side"],
                f"{b['requested_odds']:.2f}",
                f"£{b['stake_gbp']:.2f}",
                f"[{status_colour}]{b['status']}[/{status_colour}]",
            )
        console.print(Panel(bet_table, title=f"Open Bets ({len(open_bets)})",
                            border_style="blue"))

    console.rule()


def print_signal(sig) -> None:
    """Quick one-liner for a new signal."""
    colour = "green" if sig.edge > 0.05 else "yellow"
    console.print(
        f"  [{colour}]SIGNAL[/{colour}] {sig.strategy:10s} "
        f"{sig.home_team} v {sig.away_team} | "
        f"{sig.market_type}/{sig.selection} {sig.side} "
        f"@ {sig.betfair_odds:.2f} | edge={sig.edge:.1%} | £{sig.kelly_stake:.2f}"
    )


def print_bet_placed(bet_id: str, sig, price: float) -> None:
    console.print(
        f"  [bold green]BET PLACED[/bold green] id={bet_id} "
        f"{sig.strategy} {sig.selection} @ {price:.2f} stake=£{sig.kelly_stake:.2f}"
    )


def print_settlement(bet_id: str, outcome: str, pnl: float) -> None:
    colour = "green" if pnl >= 0 else "red"
    console.print(
        f"  [bold {colour}]SETTLED[/bold {colour}] id={bet_id} "
        f"outcome={outcome} P&L=[{colour}]£{pnl:+.2f}[/{colour}]"
    )
