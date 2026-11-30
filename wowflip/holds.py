"""Reagents to hold: buy crafting and spell reagents while they trade well under
their usual price and show signs of climbing back, then sell when they recover.

Unlike a flip, the relist price is not today's market but the item's usual
price over hold_baseline_days (4 weeks by default). An item qualifies when:

- it is a reagent (item class in hold_classes) that is not soulbound,
- it has hold_min_history_days of history and sells hold_min_daily_sales a day,
- the listings to buy are at least hold_min_discount under the usual price,
- it is not still dropping fast (last 2 days vs days 3-7: hold_falling_knife),
- at least hold_min_signals of these hold:
    supply drying up: units listed over the last 3 days are hold_supply_drop
        under the usual amount,
    sales rising: sales per day over the last 7 days are hold_demand_rise over
        the weeks before,
    price bouncing: the last 24h price is hold_bounce over the lowest day this
        week,
    watch list: the item id is in hold_watch_items (for example a reagent you
        know upcoming content needs; the API cannot tell us that).

Per unit, with B = buy price, U = usual price:
    target = (1 - undercut) * U
    net    = target * (1 - cut) - B - deposit * (1 - p) / p,  p = hold_sell_chance
    score  = net profit * signals / 3 / (1 + volatility)

Money is capped per pick (hold_pick_share of bankroll) and across all picks
(hold_budget_share), so most gold stays free for quick flips.
"""

from __future__ import annotations

from wowflip.config import Market, Profile
from wowflip.scoring import Buy, Flip, net_profit_per_unit
from wowflip.stats import median, percentile
from wowflip.store import ItemInfo, Listing

DAY = 86_400


def is_reagent(info: ItemInfo | None, market: Market) -> bool:
    return bool(
        info is not None
        and info.status == "ok"
        and info.class_name in market.hold_classes
        and info.binding != "ON_ACQUIRE"
    )


def _between(history, now: int, newest_days: float, oldest_days: float, col: int):
    """Values of column col from snapshots taken newest_days..oldest_days ago."""
    lo, hi = now - oldest_days * DAY, now - newest_days * DAY
    return [h[col] for h in history if lo < h[0] <= hi]


def _coverage(windows, start: float, end: float) -> float:
    """Days of sales inference that snapshots taken in (start, end] speak for."""
    return sum(w for t, w in windows if start < t <= end) / DAY


def evaluate_hold(
    item_id: int,
    history,  # [(taken_at, min_unit, p25_unit, units, auctions)] over the baseline window
    sales,  # [(taken_at, unit_price, quantity)] over the baseline window
    windows,  # [(taken_at, sales_window_secs)] for every snapshot in the window
    listings: list[Listing],
    info: ItemInfo | None,
    market: Market,
    profile: Profile,
    bankroll: int,
    now: int,
) -> tuple[Flip | None, str]:
    """Judge one reagent as a buy-and-hold. Returns (pick or None, reason)."""
    if not is_reagent(info, market):
        return None, "not a reagent"
    if not history or not listings:
        return None, "no data"
    history_days = (now - history[0][0]) / DAY
    if history_days < market.hold_min_history_days:
        return None, f"only {history_days:.1f} days of history"
    snaps_in_window = sum(1 for t, _ in windows if t >= history[0][0])
    if snaps_in_window and len(history) / snaps_in_window < market.hold_min_seen_share:
        return None, "not listed often enough"

    mins = [h[1] for h in history]
    usual = median(mins)
    if usual <= 0:
        return None, "no price"

    # Liquidity: sales near the usual price, per day of inference coverage.
    start = history[0][0]
    covered = _coverage(windows, start - 1, now)
    floor = market.hold_sales_floor * usual
    sold = sum(q for _, price, q in sales if price >= floor)
    daily_sales = sold / covered if covered > 0 else 0.0
    if daily_sales < market.hold_min_daily_sales:
        return None, f"sells ~{daily_sales:.1f}/day"

    # Still dropping fast: wait for it to settle before buying.
    last2 = _between(history, now, 0, 2, 1)
    days3to7 = _between(history, now, 2, 7, 1)
    if last2 and days3to7 and median(last2) < (1 - market.hold_falling_knife) * median(days3to7):
        return None, "price still falling"

    why: list[str] = []
    # Supply drying up.
    units_recent = _between(history, now, 0, 3, 3)
    units_before = _between(history, now, 3, market.hold_baseline_days, 3)
    if units_recent and units_before:
        before = median(units_before)
        if before > 0:
            drop = 1 - median(units_recent) / before
            if drop >= market.hold_supply_drop:
                why.append(f"supply down {drop:.0%}")
    # Sales picking up.
    cut7 = now - 7 * DAY
    cov_recent, cov_before = _coverage(windows, cut7, now), _coverage(windows, start - 1, cut7)
    if cov_recent >= 1 and cov_before >= 1:
        rate_recent = sum(q for t, p, q in sales if t > cut7 and p >= floor) / cov_recent
        rate_before = sum(q for t, p, q in sales if t <= cut7 and p >= floor) / cov_before
        if rate_before > 0 and rate_recent >= (1 + market.hold_demand_rise) * rate_before:
            why.append(f"sales up {rate_recent / rate_before - 1:.0%}")
    # Price bouncing off its low.
    day_medians = [median(v) for d in range(7) if (v := _between(history, now, d, d + 1, 1))]
    if len(day_medians) >= 3:
        low = min(day_medians)
        if low > 0 and day_medians[0] >= (1 + market.hold_bounce) * low:
            why.append(f"price up {day_medians[0] / low - 1:.0%} off this week's low")
    if item_id in market.hold_watch_items:
        why.append("on your watch list")
    if len(why) < market.hold_min_signals:
        return None, "no sign of a climb yet" if not why else f"only one sign ({why[0]})"

    target = (1 - market.undercut) * usual
    deposit = market.deposit_rate * (info.sell_price or 0)
    p = market.hold_sell_chance
    max_units = market.hold_max_days_of_sales * daily_sales
    max_cost = market.hold_pick_share * bankroll
    chosen: list[Buy] = []
    qty = cost = 0
    reason = "nothing listed cheap enough"
    for l in sorted(listings, key=lambda l: l.unit_price):
        if 1 - l.unit_price / usual < market.hold_min_discount:
            reason = f"cheapest is only {1 - l.unit_price / usual:.0%} under its usual price"
            break
        net = net_profit_per_unit(l.unit_price, target, market.ah_cut, deposit, p)
        if net < profile.min_profit_per_unit or net / l.unit_price < market.hold_min_roi:
            reason = "profit after fees too thin"
            break
        if qty + l.quantity > max_units:
            reason = "more than the market absorbs"
            break
        if cost + l.quantity * l.unit_price > max_cost:
            reason = "over the per-pick bankroll cap"
            break
        chosen.append(Buy(l.unit_price, l.quantity, net))
        qty += l.quantity
        cost += l.quantity * l.unit_price
    if not chosen:
        return None, reason
    total = sum(b.net_per_unit * b.quantity for b in chosen)
    if total < profile.min_profit_per_flip:
        return None, "whole pick under the profit floor"

    discount = 1 - max(b.unit_price for b in chosen) / usual
    volatility = (percentile(mins, 0.8) - percentile(mins, 0.2)) / usual
    return (
        Flip(
            item_id=item_id,
            name=info.name or f"item {item_id}",
            target=target,
            mv=usual,
            buys=chosen,
            net_profit=total,
            cost=cost,
            roi=total / cost,
            days_to_sell=float("nan"),
            daily_sales=daily_sales,
            sell_chance=p,
            volatility=volatility,
            score=total * min(1.0, len(why) / 3) / (1 + volatility),
            kind="hold",
            reference=usual,
            why=[f"{discount:.0%} under its usual price"] + why,
        ),
        "",
    )


def within_budget(picks: list[Flip], market: Market, bankroll: int) -> list[Flip]:
    """Best picks first, skipping any that would push the total over the hold budget."""
    budget = market.hold_budget_share * bankroll
    out, spent = [], 0
    for f in sorted(picks, key=lambda f: f.score, reverse=True):
        if spent + f.cost <= budget:
            out.append(f)
            spent += f.cost
    return out
