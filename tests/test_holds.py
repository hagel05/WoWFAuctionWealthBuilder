"""Reagents to hold: buy well under the usual price when signs point to a climb."""

from dataclasses import replace

import pytest

from wowflip.config import CAREFUL, GOLD, Config, Market
from wowflip.holds import evaluate_hold, within_budget
from wowflip.scan import score
from wowflip.store import ItemInfo, Listing, Store

HOUR, DAY = 3600, 86_400
NOW = 1_800_000_000
DUST = ItemInfo(item_id=7, name="Strange Dust", class_name="Trade Goods", sell_price=500)


def market_history(dip_days=6, dip=7_000, bounce=7_600, usual=10_000, units=100, dip_units=60):
    """20 days hourly: usual price, then a dip with thinner supply, then a bounce in the last day."""
    history, sales, windows = [], [], []
    for h in range(20 * 24, -1, -1):
        t = NOW - h * HOUR
        if h <= 24:
            price, u, sold = bounce, dip_units - 5, 2
        elif h <= dip_days * 24:
            price, u, sold = dip, dip_units, 2
        else:
            price, u, sold = usual, units, 1
        history.append((t, price, price, u, 12))
        sales.append((t, price, sold))
        windows.append((t, HOUR))
    return history, sales, windows


def listings(prices=(7_000, 7_100, 7_600, 9_800), qty=2):
    return [Listing(i, 7, qty, p, "LONG") for i, p in enumerate(prices)] + [
        Listing(100 + i, 7, 1, 10_000, "LONG") for i in range(10)
    ]


def judge(history=None, ls=None, info=DUST, market=Market(), bankroll=30 * GOLD):
    h, s, w = history or market_history()
    return evaluate_hold(7, h, s, w, ls or listings(), info, market, CAREFUL, bankroll, NOW)


def test_dip_with_thin_supply_and_bounce_is_a_hold():
    pick, reason = judge()
    assert pick is not None, reason
    assert pick.kind == "hold"
    assert pick.reference == pytest.approx(10_000)
    assert pick.target == pytest.approx(9_700)
    # 10% of 30g = 3g per pick: two listings fit; at 7.6s the ROI after fees is too thin.
    assert [b.unit_price for b in pick.buys] == [7_000, 7_100]
    assert pick.cost <= 0.10 * 30 * GOLD
    assert any("supply down" in w for w in pick.why)
    assert any("sales up" in w for w in pick.why)
    assert any("off this week's low" in w for w in pick.why)
    assert pick.why[0].endswith("under its usual price")
    # Deposit charged as if half the relists expire.
    assert pick.buys[0].net_per_unit == pytest.approx(9_700 * 0.95 - 7_000 - 300)


def test_not_a_reagent():
    pick, reason = judge(info=replace(DUST, class_name="Consumable"))
    assert pick is None and reason == "not a reagent"


def test_soulbound_reagent_is_skipped():
    pick, _ = judge(info=replace(DUST, binding="ON_ACQUIRE"))
    assert pick is None


def test_needs_enough_history():
    h, s, w = market_history()
    cut = NOW - 5 * DAY
    pick, reason = judge(history=([x for x in h if x[0] >= cut], [x for x in s if x[0] >= cut],
                                  [x for x in w if x[0] >= cut]))
    assert pick is None and "history" in reason


def test_still_falling_is_skipped():
    # The dip started under two days ago and keeps going down.
    pick, reason = judge(history=market_history(dip_days=1.5, bounce=6_000, dip=6_500))
    assert pick is None and reason == "price still falling"


def test_one_signal_is_not_enough():
    # Supply unchanged and no bounce; only the sales signal remains.
    pick, reason = judge(history=market_history(bounce=7_000, dip_units=100))
    assert pick is None and "one sign" in reason


def test_watch_list_counts_as_a_signal():
    m = replace(Market(), hold_watch_items=(7,))
    pick, reason = judge(history=market_history(bounce=7_000, dip_units=100), market=m)
    assert pick is not None, reason
    assert "on your watch list" in pick.why


def test_small_discount_is_not_a_hold():
    pick, reason = judge(ls=listings(prices=(8_500, 9_000)))
    assert pick is None and "usual price" in reason


def test_budget_keeps_most_gold_free():
    pick, _ = judge()
    picks = [replace(pick, item_id=i, score=pick.score - i) for i in range(5)]
    kept = within_budget(picks, Market(), 30 * GOLD)
    assert sum(p.cost for p in kept) <= 0.30 * 30 * GOLD
    assert [p.item_id for p in kept] == [0, 1, 2]  # a fourth would pass 30%


def test_scan_reports_holds(tmp_path):
    store = Store(":memory:")
    h, s, w = market_history()
    for (t, price, _, units, auctions), (_, sp, sq), (_, win) in zip(h, s, w):
        sid = store.add_snapshot(t, str(t), 1, win)
        store.add_item_hourly(sid, [(7, price, price, units, auctions)])
        store.add_sales(sid, [(7, sp, sq)])
    store.save_item(DUST, NOW)
    store.commit()
    cfg = Config(data_dir=tmp_path, report_dir=tmp_path, item_override_csv=tmp_path / "none.csv")
    result = score(store, cfg, NOW, listings())
    assert [f.item_id for f in result.holds] == [7]

    from wowflip.feed import build_feed
    from wowflip.report import render_html

    feed = build_feed(result, cfg)
    row = feed["hold"][0]
    assert row["kind"] == "hold" and row["reference"] == 10_000 and row["why"]
    assert row["max_cost"] == int(0.10 * 30 * GOLD)
    assert "Reagents to hold" in render_html(result, cfg, "now")
