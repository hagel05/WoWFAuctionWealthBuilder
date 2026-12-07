"""Auction House scans made in game, added to the scanner's price history.

The addon's Scan button reads every listing with C_AuctionHouse.ReplicateItems
and keeps the result in WoWFlipDB.scans, which the game writes to its
SavedVariables file on /reload or logout. Each scan is stored per item as
"unit:stack:count,unit:stack:count" (copper per unit, auction size, number of
such auctions).

The sync helper reads those scans and either imports them here (scanner on
the same PC) or posts them to the server's POST /api/v1/addon-scan. An import
adds a price snapshot tagged source='addon' alongside the hourly API ones and,
if it is the newest data, rescores the flips from its listings so the next
sync brings fresh flips into the game.

In-game scans carry no auction ids, so sales are never inferred from them; the
hourly API scans keep doing that between themselves.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

from wowflip.config import Config
from wowflip.store import DB_LOCK, Listing, Store

log = logging.getLogger("wowflip")
DAY = 86_400
SOURCE = "addon"
MAX_SCAN_BODY = 64 * 1024 * 1024  # one scan is roughly 0.5-2 MB as JSON
_ROW = re.compile(r"(\d+):(\d+):(\d+)")


class AddonScanError(ValueError):
    pass


@dataclass
class AddonScan:
    taken_at: int
    faction: str | None
    character: str | None
    listings: list[Listing]

    @property
    def key(self) -> str:
        return f"{self.character or '?'}@{self.taken_at}"


def parse_scan(raw: dict) -> AddonScan:
    """Turn one WoWFlipDB.scans entry (from SavedVariables or JSON) into listings."""
    if not isinstance(raw, dict):
        raise AddonScanError("not a scan")
    try:
        taken_at = int(raw["taken_at"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AddonScanError("scan has no time") from exc
    items = raw.get("items")
    if not isinstance(items, dict) or not items:
        raise AddonScanError("scan has no listings")
    listings: list[Listing] = []
    fake_id = 0
    for item_id, packed in items.items():
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            continue
        if not isinstance(packed, str):
            continue
        for unit, stack, count in _ROW.findall(packed):
            unit, stack, count = int(unit), int(stack), int(count)
            if unit <= 0 or stack <= 0:
                continue
            for _ in range(min(count, 10_000)):
                fake_id -= 1  # no auction ids from the game; negative so they never clash
                listings.append(Listing(fake_id, item_id, stack, unit, ""))
    if not listings:
        raise AddonScanError("scan has no listings")
    faction = raw.get("faction") if isinstance(raw.get("faction"), str) else None
    character = raw.get("character") if isinstance(raw.get("character"), str) else None
    return AddonScan(taken_at, faction, character, listings)


def import_scans(cfg: Config, raw_scans: list, now: int | None = None) -> dict:
    """Add in-game scans to the price history; rescore if one is the newest data.

    Returns {"imported", "duplicates", "rejected": [reasons], "rescored", "keys"}
    where keys are the scans that need no resending (imported or duplicates).
    """
    from wowflip.stats import summarize

    now = int(time.time() if now is None else now)
    parsed, rejected = [], []
    for raw in raw_scans:
        try:
            scan = parse_scan(raw)
        except AddonScanError as exc:
            rejected.append(str(exc))
            continue
        want = cfg.addon.scan_faction
        if want and scan.faction and scan.faction.lower() != want.lower():
            rejected.append(f"scan from the {scan.faction} AH; this scanner tracks {want} (house {cfg.house_id})")
            continue
        if scan.taken_at > now + 600:
            rejected.append("scan time is in the future (is the PC clock right?)")
            continue
        if scan.taken_at < now - int(cfg.market.keep_days * DAY):
            rejected.append("scan is older than the history kept")
            continue
        parsed.append(scan)

    imported, duplicates, keys = 0, 0, []
    newest: AddonScan | None = None
    with DB_LOCK:
        store = Store(cfg.db_path)
        try:
            for scan in sorted(parsed, key=lambda s: s.taken_at):
                keys.append(scan.key)
                if store.has_snapshot(scan.taken_at, SOURCE):
                    duplicates += 1
                    continue
                snap_id = store.add_snapshot(scan.taken_at, SOURCE, len(scan.listings), 0, source=SOURCE)
                store.add_item_hourly(snap_id, summarize(scan.listings))
                imported += 1
                newest = scan
            store.commit()
            last_api = store.last_snapshot("api")
        finally:
            store.close()

        rescored = False
        if newest and (last_api is None or newest.taken_at > last_api[1]):
            rescore(cfg, newest)
            rescored = True
    if imported:
        log.info("Added %d in-game scan(s) to the price history%s.", imported,
                 "; flips rescored from the newest" if rescored else "")
    return {"imported": imported, "duplicates": duplicates, "rejected": rejected,
            "rescored": rescored, "keys": keys}


def rescore(cfg: Config, scan: AddonScan) -> None:
    """Score the in-game scan's listings and write the feed and report from it."""
    from wowflip.feed import build_feed, feed_path, write_json_atomic
    from wowflip.report import write_reports
    from wowflip.scan import score

    store = Store(cfg.db_path)
    try:
        result = score(store, cfg, scan.taken_at, scan.listings)
    finally:
        store.close()
    feed = build_feed(result, cfg)
    feed["source"] = SOURCE  # the panel can say the list came from a scan in game
    write_json_atomic(feed_path(cfg), feed)
    write_reports(result, cfg)


# -- sync helper side ------------------------------------------------------------

def saved_scans(wow) -> list[dict]:
    """Every in-game scan in the SavedVariables files of a WoW install, newest first."""
    from wowflip.lua import LuaParseError, as_list, parse_saved_variables

    out = []
    for path in wow.saved_variable_files():
        try:
            data = parse_saved_variables(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, LuaParseError) as exc:
            log.warning("Could not read %s: %s", path, exc)
            continue
        db = data.get("WoWFlipDB")
        if isinstance(db, dict):
            out.extend(s for s in as_list(db.get("scans")) if isinstance(s, dict))
    out.sort(key=lambda s: s.get("taken_at", 0) if isinstance(s.get("taken_at"), int) else 0, reverse=True)
    return out


def scan_key(raw: dict) -> str:
    return f"{raw.get('character') or '?'}@{raw.get('taken_at')}"


def sent_file(cfg: Config) -> Path:
    return cfg.data_dir / "addon_scans_sent.json"


def load_sent(cfg: Config) -> set[str]:
    try:
        return set(json.loads(sent_file(cfg).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return set()


def save_sent(cfg: Config, keys: set[str]) -> None:
    path = sent_file(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The addon keeps 4 scans per account folder; remembering 200 is plenty.
    keep = sorted(keys, key=lambda k: k.rsplit("@", 1)[-1], reverse=True)[:200]
    path.write_text(json.dumps(keep), encoding="utf-8")
