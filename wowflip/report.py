"""Write the buy list as HTML (to open in a browser) and CSV, and log flags."""

from __future__ import annotations

import csv
import html
import time
from pathlib import Path

from wowflip.config import Config, money
from wowflip.scan import ScanResult

CSS = """
:root { color-scheme: light dark; --bg:#fff; --fg:#1d1d1f; --muted:#6b6b70; --line:#e3e3e6; --accent:#9a6b00; }
@media (prefers-color-scheme: dark) { :root { --bg:#17171a; --fg:#ececef; --muted:#a0a0a8; --line:#2e2e33; --accent:#f0b429; } }
body { background:var(--bg); color:var(--fg); font:15px/1.45 system-ui, sans-serif; margin:0 auto; max-width:1100px; padding:24px 16px; }
h1 { font-size:22px; margin:0 0 4px; } h2 { font-size:17px; margin:28px 0 8px; }
.meta { color:var(--muted); margin-bottom:16px; }
.note { border-left:3px solid var(--accent); padding:6px 12px; margin:12px 0; }
table { border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; }
th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
th { color:var(--muted); font-weight:600; font-size:13px; }
td.num, th.num { text-align:right; white-space:nowrap; }
.wrap { overflow-x:auto; }
"""


def _buys_text(flip) -> str:
    return ", ".join(f"{b.quantity} @ {money(b.unit_price)}" for b in flip.buys)


def _kind(flip) -> str:
    return {"market": "flip"}.get(flip.kind, flip.kind)


def _days(flip, digits: int = 1):
    d = flip.days_to_sell
    return "" if d != d else round(d, digits)  # NaN: unknown (snapshot flips)


def write_reports(result: ScanResult, cfg: Config) -> Path:
    out = cfg.report_dir
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(result.taken_at))

    # CSV of this run
    with (out / "latest.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["kind", "item_id", "item", "buy_listings", "quantity", "cost_copper",
                    "relist_at_copper", "net_profit_copper", "roi", "days_to_sell", "score"])
        for f in result.flips + result.snapshots + result.holds:
            w.writerow([_kind(f), f.item_id, f.name, _buys_text(f), f.quantity, f.cost,
                        round(f.target), round(f.net_profit), round(f.roi, 3),
                        _days(f, 2), round(f.score)])
        for v in result.vendor:
            w.writerow(["vendor", v.item_id, v.name, f"{v.listings} listings up to {money(v.unit_price)}", v.quantity,
                        v.cost, v.sell_price, v.profit, round(v.profit / v.cost, 3) if v.cost else "", "", ""])

    # Running log of every flag, to tune the rules later.
    log_path = out / "flag_log.csv"
    new = not log_path.exists()
    with log_path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["scanned_at", "kind", "item_id", "item", "quantity", "max_buy_copper",
                        "relist_at_copper", "net_profit_copper", "profile"])
        for f in result.flips + result.snapshots + result.holds:
            w.writerow([stamp, _kind(f), f.item_id, f.name, f.quantity, f.max_price,
                        round(f.target), round(f.net_profit), result.profile])
        for v in result.vendor:
            w.writerow([stamp, "vendor", v.item_id, v.name, v.quantity, v.unit_price,
                        v.sell_price, v.profit, result.profile])

    (out / "latest.html").write_text(render_html(result, cfg, stamp), encoding="utf-8")
    return out / "latest.html"


def render_html(result: ScanResult, cfg: Config, stamp: str) -> str:
    e = html.escape
    notes = []
    if result.history_days < cfg.market.min_history_days:
        notes.append(
            f"Collecting price history: {result.history_days:.1f} of {cfg.market.min_history_days:.0f} days so far. "
            f"Market flips start after {cfg.market.ramp_start_days:g} days with stricter rules (marked early) "
            "and use the normal rules after a week. Until then, snapshot flips judge items from the current "
            "listings alone."
        )
    if not result.changed:
        notes.append("The auction data had not changed since the last scan, so this report reuses it.")
    if result.items_missing:
        notes.append(
            f"{result.items_missing} item ids have no details from the API, so they are skipped. "
            "Add them to items_override.csv to include them."
        )

    rows = []
    for i, f in enumerate(result.flips, 1):
        rows.append(
            "<tr>"
            f"<td class=num>{i}</td><td>{e(f.name)}{' <small>(early)</small>' if f.kind == 'early' else ''}</td>"
            f"<td>{e(_buys_text(f))}</td>"
            f"<td class=num>{money(f.cost)}</td><td class=num>{money(f.target)}</td>"
            f"<td class=num>{money(f.net_profit)}</td><td class=num>{f.roi:.0%}</td>"
            f"<td class=num>{_days(f)}</td><td class=num>{money(f.score)}</td>"
            "</tr>"
        )
    flips_html = (
        "<div class=wrap><table><tr><th class=num>#</th><th>Item</th><th>Buy these listings (qty @ unit price)</th>"
        "<th class=num>Cost</th><th class=num>Relist at (each)</th><th class=num>Net profit</th>"
        "<th class=num>ROI</th><th class=num>Days to sell</th><th class=num>Score</th></tr>"
        + "".join(rows) + "</table></div>"
        if rows else "<p>No market flips pass the rules this hour.</p>"
    )

    srows = [
        "<tr>"
        f"<td class=num>{i}</td><td>{e(f.name)}</td><td>{e(_buys_text(f))}</td>"
        f"<td class=num>{money(f.reference)}</td><td class=num>{money(f.cost)}</td>"
        f"<td class=num>{money(f.target)}</td><td class=num>{money(f.net_profit)}</td>"
        f"<td class=num>{f.roi:.0%}</td></tr>"
        for i, f in enumerate(result.snapshots[:50], 1)
    ]
    snap_html = (
        "<p>Riskier: priced against the other listings right now, with no sales history, so how fast "
        "these sell is unknown. Limits are tighter (10% of bankroll per flip, 30% ROI floor).</p>"
        "<div class=wrap><table><tr><th class=num>#</th><th>Item</th><th>Buy these listings (qty @ unit price)</th>"
        "<th class=num>Others listed at</th><th class=num>Cost</th><th class=num>Relist at (each)</th>"
        "<th class=num>Net profit</th><th class=num>ROI</th></tr>" + "".join(srows) + "</table></div>"
        if srows else "<p>None this hour.</p>"
    )

    vrows = [
        f"<tr><td>{e(v.name)}</td><td class=num>{v.quantity} ({v.listings} listings)</td><td class=num>{money(v.unit_price)}</td>"
        f"<td class=num>{money(v.sell_price)}</td><td class=num>{money(v.profit)}</td></tr>"
        for v in result.vendor[:50]
    ]
    vendor_html = (
        "<div class=wrap><table><tr><th>Item</th><th class=num>Qty</th><th class=num>Pay up to (each)</th>"
        "<th class=num>Vendor pays</th><th class=num>Profit</th></tr>" + "".join(vrows) + "</table></div>"
        if vrows else "<p>None this hour.</p>"
    )

    m = cfg.market
    hrows = [
        "<tr>"
        f"<td class=num>{i}</td><td>{e(f.name)}<br><small>{e('; '.join(f.why))}</small></td>"
        f"<td>{e(_buys_text(f))}</td><td class=num>{money(f.cost)}</td>"
        f"<td class=num>{money(f.reference)}</td><td class=num>{money(f.target)}</td>"
        f"<td class=num>{money(f.net_profit)}</td><td class=num>{f.roi:.0%}</td></tr>"
        for i, f in enumerate(result.holds, 1)
    ]
    hold_html = (
        f"<p>Crafting and spell reagents trading at least {m.hold_min_discount:.0%} under their usual "
        f"{m.hold_baseline_days:g}-day price, with signs of climbing back. Buy, keep them in the bank, and list "
        "once the price is back near its usual level; that can take days. Capped at "
        f"{m.hold_pick_share:.0%} of bankroll per pick and {m.hold_budget_share:.0%} in total. "
        "Profit assumes half of the relists expire.</p>"
        "<div class=wrap><table><tr><th class=num>#</th><th>Item (why)</th>"
        "<th>Buy these listings (qty @ unit price)</th><th class=num>Cost</th><th class=num>Usual price</th>"
        "<th class=num>Sell at (each)</th><th class=num>Expected profit</th><th class=num>ROI</th></tr>"
        + "".join(hrows) + "</table></div>"
        if hrows else
        (f"<p>Needs {m.hold_min_history_days:g} days of price history first.</p>"
         if result.history_days < m.hold_min_history_days else "<p>None this hour.</p>")
    )

    mrows = [f"<tr><td>{e(n)}</td><td>{e(r)}</td></tr>" for n, r in result.near_misses]
    miss_html = (
        "<details><summary>Cheap listings that were skipped, and why</summary><div class=wrap><table>"
        "<tr><th>Item</th><th>Reason</th></tr>" + "".join(mrows) + "</table></div></details>"
        if mrows else ""
    )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Flip list</title><style>{CSS}</style></head><body>
<h1>Flip list</h1>
<div class=meta>Scanned {e(stamp)} · house {cfg.house_id} · {result.listings:,} listings ·
bankroll {money(result.bankroll)} ({e(result.profile)} profile)</div>
{''.join(f'<div class=note>{e(n)}</div>' for n in notes)}
<h2>Vendor flips (buy, then sell to any vendor)</h2>
{vendor_html}
<h2>Market flips (buy, then relist on the AH for 24 hours)</h2>
{flips_html}
{miss_html}
<h2>Snapshot flips (riskier, no price history yet)</h2>
{snap_html}
<h2>Reagents to hold (buy low, sell when the price recovers)</h2>
{hold_html}
</body></html>
"""


def print_summary(result: ScanResult, report_path: Path) -> None:
    print(
        f"Scan done: {result.listings:,} listings, {len(result.flips)} market flips, "
        f"{len(result.snapshots)} snapshot flips, "
        f"{len(result.vendor)} vendor flips, {len(result.holds)} reagents to hold, "
        f"{result.history_days:.1f} days of history, "
        f"bankroll {money(result.bankroll)} ({result.profile})."
    )
    for f in result.flips[:10]:
        print(f"  {f.name}{' (early)' if f.kind == 'early' else ''}: buy {_buys_text(f)}, relist at {money(f.target)}, profit {money(f.net_profit)}")
    for f in result.snapshots[:5]:
        print(f"  [snapshot] {f.name}: buy {_buys_text(f)}, relist at {money(f.target)}, "
              f"profit {money(f.net_profit)} (riskier)")
    for f in result.holds[:5]:
        print(f"  [hold] {f.name}: buy {_buys_text(f)}, sell near {money(f.target)} when it recovers, "
              f"profit {money(f.net_profit)} ({'; '.join(f.why)})")
    for v in result.vendor[:5]:
        print(f"  [vendor] {v.name}: {v.quantity} up to {money(v.unit_price)} each, profit {money(v.profit)}")
    print(f"Report: {report_path.resolve()}")
