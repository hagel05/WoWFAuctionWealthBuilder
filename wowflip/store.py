"""SQLite storage for hourly snapshots, inferred sales and item info."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

# Held by a scan and by a history import, so an import never swaps the
# database file out from under a scan running in the same process.
DB_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    taken_at INTEGER NOT NULL,          -- unix seconds
    fingerprint TEXT NOT NULL,
    listings INTEGER NOT NULL,
    sales_window_secs INTEGER NOT NULL, -- time covered by sales inference (0 if none)
    source TEXT NOT NULL DEFAULT 'api'  -- api (hourly scan) | addon (scan from the game)
);
CREATE INDEX IF NOT EXISTS snapshots_taken ON snapshots(taken_at);

CREATE TABLE IF NOT EXISTS item_hourly (
    snapshot_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    min_unit INTEGER NOT NULL,
    p25_unit INTEGER NOT NULL,
    units INTEGER NOT NULL,
    auctions INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, item_id)
);
CREATE INDEX IF NOT EXISTS item_hourly_item ON item_hourly(item_id, snapshot_id);

CREATE TABLE IF NOT EXISTS sales (
    snapshot_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    unit_price INTEGER NOT NULL,
    quantity INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sales_item ON sales(item_id, snapshot_id);

-- The most recent snapshot's listings, used to infer sales next hour and to
-- rebuild the report without calling the API.
CREATE TABLE IF NOT EXISTS last_listings (
    auction_id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price INTEGER NOT NULL,
    time_left TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    item_id INTEGER PRIMARY KEY,
    name TEXT,
    class_name TEXT,
    subclass_name TEXT,
    quality TEXT,
    sell_price INTEGER,
    binding TEXT,
    status TEXT NOT NULL,   -- ok | missing (API 404)
    fetched_at INTEGER NOT NULL
);

-- Vendor sell prices read in game by the addon (GetItemInfo). The item API's
-- sell_price is wrong for some WoW Forever items, so these win over it.
CREATE TABLE IF NOT EXISTS game_prices (
    item_id INTEGER PRIMARY KEY,
    sell_price INTEGER NOT NULL,
    seen_at INTEGER NOT NULL
);
"""


@dataclass
class Listing:
    auction_id: int
    item_id: int
    quantity: int
    unit_price: int  # copper per unit (buyout / quantity for item auctions)
    time_left: str


@dataclass
class ItemInfo:
    item_id: int
    name: str | None = None
    class_name: str | None = None
    subclass_name: str | None = None
    quality: str | None = None
    sell_price: int | None = None
    binding: str | None = None
    status: str = "ok"
    # Where sell_price came from: "game" (read in game by the addon),
    # "override" (items_override.csv) or "api" (Battle.net item endpoint, which
    # is wrong for some items). None when there is no price.
    price_source: str | None = None

    @property
    def price_confirmed(self) -> bool:
        return self.sell_price is not None and self.price_source in ("game", "override")


class Store:
    def __init__(self, path: Path | str):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)
        cols = {row[1] for row in self.db.execute("PRAGMA table_info(snapshots)")}
        if "source" not in cols:  # databases from before in-game scans
            self.db.execute("ALTER TABLE snapshots ADD COLUMN source TEXT NOT NULL DEFAULT 'api'")
            self.db.commit()

    def close(self) -> None:
        self.db.close()

    # -- snapshots ----------------------------------------------------------
    def last_snapshot(self, source: str = "api"):
        """The newest snapshot from one source. Sales are inferred between API scans only."""
        return self.db.execute(
            "SELECT id, taken_at, fingerprint FROM snapshots WHERE source = ? ORDER BY taken_at DESC LIMIT 1",
            (source,),
        ).fetchone()

    def add_snapshot(
        self, taken_at: int, fingerprint: str, listings: int, sales_window_secs: int, source: str = "api"
    ) -> int:
        cur = self.db.execute(
            "INSERT INTO snapshots(taken_at, fingerprint, listings, sales_window_secs, source) VALUES (?,?,?,?,?)",
            (taken_at, fingerprint, listings, sales_window_secs, source),
        )
        return int(cur.lastrowid)

    def has_snapshot(self, taken_at: int, source: str) -> bool:
        return self.db.execute(
            "SELECT 1 FROM snapshots WHERE taken_at = ? AND source = ?", (taken_at, source)
        ).fetchone() is not None

    def snapshot_count(self, since: int) -> int:
        return self.db.execute("SELECT COUNT(*) FROM snapshots WHERE taken_at >= ?", (since,)).fetchone()[0]

    def sales_coverage_secs(self, since: int) -> int:
        return self.db.execute(
            "SELECT COALESCE(SUM(sales_window_secs),0) FROM snapshots WHERE taken_at >= ?", (since,)
        ).fetchone()[0]

    def first_snapshot_time(self) -> int | None:
        row = self.db.execute("SELECT MIN(taken_at) FROM snapshots").fetchone()
        return row[0]

    def add_item_hourly(self, snapshot_id: int, rows) -> None:
        self.db.executemany(
            "INSERT INTO item_hourly(snapshot_id,item_id,min_unit,p25_unit,units,auctions) VALUES (?,?,?,?,?,?)",
            [(snapshot_id, *r) for r in rows],
        )

    def add_sales(self, snapshot_id: int, rows) -> None:
        self.db.executemany(
            "INSERT INTO sales(snapshot_id,item_id,unit_price,quantity) VALUES (?,?,?,?)",
            [(snapshot_id, *r) for r in rows],
        )

    def item_history(self, item_id: int, since: int):
        """[(taken_at, min_unit, p25_unit, units, auctions)] oldest first."""
        return self.db.execute(
            """SELECT s.taken_at, h.min_unit, h.p25_unit, h.units, h.auctions
               FROM item_hourly h JOIN snapshots s ON s.id = h.snapshot_id
               WHERE h.item_id = ? AND s.taken_at >= ? ORDER BY s.taken_at""",
            (item_id, since),
        ).fetchall()

    def item_sales(self, item_id: int, since: int):
        """[(unit_price, quantity)]"""
        return self.db.execute(
            """SELECT x.unit_price, x.quantity FROM sales x JOIN snapshots s ON s.id = x.snapshot_id
               WHERE x.item_id = ? AND s.taken_at >= ?""",
            (item_id, since),
        ).fetchall()

    def prune(self, before: int) -> None:
        old = "SELECT id FROM snapshots WHERE taken_at < ?"
        self.db.execute(f"DELETE FROM item_hourly WHERE snapshot_id IN ({old})", (before,))
        self.db.execute(f"DELETE FROM sales WHERE snapshot_id IN ({old})", (before,))
        self.db.execute("DELETE FROM snapshots WHERE taken_at < ?", (before,))

    # -- listings -----------------------------------------------------------
    def last_listings(self) -> list[Listing]:
        return [
            Listing(*row)
            for row in self.db.execute(
                "SELECT auction_id,item_id,quantity,unit_price,time_left FROM last_listings"
            )
        ]

    def replace_last_listings(self, listings: list[Listing]) -> None:
        self.db.execute("DELETE FROM last_listings")
        self.db.executemany(
            "INSERT OR REPLACE INTO last_listings VALUES (?,?,?,?,?)",
            [(l.auction_id, l.item_id, l.quantity, l.unit_price, l.time_left) for l in listings],
        )

    # -- items --------------------------------------------------------------
    def known_item_ids(self) -> set[int]:
        return {r[0] for r in self.db.execute("SELECT item_id FROM items")}

    def stale_item_ids(self, fetched_before: int) -> list[int]:
        """Items whose details were fetched before this time, oldest first."""
        return [r[0] for r in self.db.execute(
            "SELECT item_id FROM items WHERE fetched_at < ? ORDER BY fetched_at", (fetched_before,)
        )]

    def save_game_prices(self, prices: dict[int, tuple[int, int]]) -> int:
        """Save {item_id: (sell_price, seen_at)}, keeping the newest. Returns rows changed."""
        changed = 0
        for item_id, (price, seen) in prices.items():
            cur = self.db.execute(
                "INSERT INTO game_prices VALUES (?,?,?) ON CONFLICT(item_id) DO UPDATE SET "
                "sell_price=excluded.sell_price, seen_at=excluded.seen_at "
                "WHERE excluded.seen_at >= game_prices.seen_at AND excluded.sell_price != game_prices.sell_price",
                (int(item_id), int(price), int(seen)),
            )
            changed += cur.rowcount
        return changed

    def game_prices(self) -> dict[int, int]:
        return {r[0]: r[1] for r in self.db.execute("SELECT item_id, sell_price FROM game_prices")}

    def save_item(self, info: ItemInfo, fetched_at: int) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?,?,?)",
            (
                info.item_id, info.name, info.class_name, info.subclass_name, info.quality,
                info.sell_price, info.binding, info.status, fetched_at,
            ),
        )

    def items(self) -> dict[int, ItemInfo]:
        out = {}
        for row in self.db.execute(
            "SELECT item_id,name,class_name,subclass_name,quality,sell_price,binding,status FROM items"
        ):
            info = ItemInfo(*row)
            if info.sell_price is not None:
                info.price_source = "api"
            out[row[0]] = info
        return out

    def commit(self) -> None:
        self.db.commit()
