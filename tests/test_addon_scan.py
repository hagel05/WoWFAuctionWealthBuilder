"""In-game AH scans: SavedVariables -> sync helper -> price history (local and via the API)."""

import json
import shutil
import subprocess
import sqlite3
import threading
import urllib.request
from dataclasses import replace
from pathlib import Path

import pytest

from wowflip.addon_scan import import_scans, parse_scan, saved_scans
from wowflip.addon_sync import WowInstall
from wowflip.config import Addon, Config
from wowflip.feed import feed_path, load_feed
from wowflip.scan import run_scan
from wowflip.store import Store
from wowflip.sync import sync_once

from test_scan import HERB, ORE, FakeClient

HOUR = 3600
T0 = 1_800_000_000


def make_cfg(tmp_path, **addon):
    wow = tmp_path / "World of Warcraft"
    (wow / "_forever_" / "Interface" / "AddOns").mkdir(parents=True)
    return Config(data_dir=tmp_path / "data", report_dir=tmp_path / "reports", addon=Addon(wow_dir=wow, **addon))


def scan_lua(taken_at, faction="Alliance", items=None):
    items = items or {HERB: "15000:1:3,20000:1:9", ORE: "480:5:12"}
    rows = "".join(f'[{i}] = "{s}",\n' for i, s in items.items())
    return (
        "{\n"
        f'["taken_at"] = {taken_at},\n["listings"] = 24,\n["faction"] = "{faction}",\n'
        f'["character"] = "Matt - Dreamscythe",\n["items"] = {{\n{rows}}},\n'
        "}"
    )


def write_saved_vars(cfg, scans_lua, account="ACCT1"):
    sv = Path(cfg.addon.wow_dir) / "_forever_" / "WTF" / "Account" / account / "SavedVariables"
    sv.mkdir(parents=True, exist_ok=True)
    body = ",\n".join(scans_lua)
    (sv / "WoWFlip.lua").write_text(
        "\nWoWFlipDB = {\n[\"chars\"] = {\n},\n[\"scans\"] = {\n" + body + ",\n},\n}\n", encoding="utf-8"
    )


def api_history(cfg, hours=3, start=T0):
    """A few hourly API scans so items have names, vendor prices and history."""
    client = FakeClient()
    store = Store(cfg.db_path)
    try:
        for h in range(hours):
            if h:
                client.tick()
            run_scan(client, store, cfg, now=start + h * HOUR)
    finally:
        store.close()
    return client


def test_parse_scan_expands_rows():
    scan = parse_scan({"taken_at": T0, "faction": "Alliance", "items": {HERB: "15000:1:3,20000:2:1"}})
    assert [(l.unit_price, l.quantity) for l in scan.listings] == [(15000, 1)] * 3 + [(20000, 2)]
    assert len({l.auction_id for l in scan.listings}) == 4 and all(l.auction_id < 0 for l in scan.listings)


def test_saved_scans_read_from_saved_variables(tmp_path):
    cfg = make_cfg(tmp_path)
    write_saved_vars(cfg, [scan_lua(T0 + 100), scan_lua(T0)])
    scans = saved_scans(WowInstall(cfg.addon.wow_dir))
    assert [s["taken_at"] for s in scans] == [T0 + 100, T0]
    assert parse_scan(scans[0]).listings[0].unit_price == 15000


def test_import_adds_tagged_snapshot_and_rescores(tmp_path):
    cfg = make_cfg(tmp_path)
    client = api_history(cfg)
    last_api = T0 + 2 * HOUR
    scan = parse_scan(saved_scan_dict(last_api + 1200))
    raw = [saved_scan_dict(last_api + 1200)]

    reply = import_scans(cfg, raw, now=last_api + 1300)
    assert (reply["imported"], reply["duplicates"], reply["rescored"]) == (1, 0, True)
    db = sqlite3.connect(cfg.db_path)
    rows = db.execute("SELECT source, taken_at, listings, sales_window_secs FROM snapshots ORDER BY taken_at").fetchall()
    assert [r[0] for r in rows] == ["api", "api", "api", "addon"]
    assert rows[-1][1:] == (last_api + 1200, len(scan.listings), 0)
    herb = db.execute(
        "SELECT min_unit, units FROM item_hourly h JOIN snapshots s ON s.id = h.snapshot_id "
        "WHERE s.source = 'addon' AND item_id = ?", (HERB,)).fetchone()
    assert herb == (15000, 12)
    db.close()
    feed = load_feed(feed_path(cfg))
    assert feed["source"] == "addon" and feed["generated_at"] == last_api + 1200

    # Sent twice (e.g. two PCs): stored once.
    again = import_scans(cfg, raw, now=last_api + 1300)
    assert (again["imported"], again["duplicates"]) == (0, 1)

    # The next hourly API scan still infers sales against the previous API scan,
    # not the in-game one (which has no auction ids).
    client.tick()
    store = Store(cfg.db_path)
    try:
        assert store.last_snapshot()[1] == last_api
        result = run_scan(client, store, cfg, now=last_api + HOUR)
    finally:
        store.close()
    assert result.changed and result.sales_found > 0


def saved_scan_dict(taken_at, faction="Alliance"):
    return {"taken_at": taken_at, "faction": faction, "character": "Matt - Dreamscythe",
            "items": {HERB: "15000:1:3,20000:1:9", ORE: "480:5:12"}}


def test_import_rejects_other_faction_and_old_scans(tmp_path):
    cfg = make_cfg(tmp_path)
    api_history(cfg, hours=1)
    reply = import_scans(cfg, [saved_scan_dict(T0 + 60, "Horde"), saved_scan_dict(T0 - 40 * 86400)], now=T0 + 120)
    assert reply["imported"] == 0 and len(reply["rejected"]) == 2
    assert "Horde" in reply["rejected"][0]


def test_older_scan_is_stored_but_does_not_replace_newer_feed(tmp_path):
    cfg = make_cfg(tmp_path)
    api_history(cfg, hours=2)
    before = load_feed(feed_path(cfg)) if feed_path(cfg).is_file() else None
    reply = import_scans(cfg, [saved_scan_dict(T0 + 600)], now=T0 + 2 * HOUR)
    assert reply["imported"] == 1 and reply["rescored"] is False
    after = load_feed(feed_path(cfg)) if feed_path(cfg).is_file() else None
    assert after == before


def test_old_database_gets_source_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE snapshots (id INTEGER PRIMARY KEY, taken_at INTEGER NOT NULL, fingerprint TEXT NOT NULL,"
               " listings INTEGER NOT NULL, sales_window_secs INTEGER NOT NULL)")
    db.execute("INSERT INTO snapshots(taken_at, fingerprint, listings, sales_window_secs) VALUES (1, 'x', 1, 0)")
    db.commit()
    db.close()
    store = Store(path)
    try:
        assert store.last_snapshot()[1] == 1  # old rows count as API scans
    finally:
        store.close()


def test_local_sync_imports_scans_once(tmp_path):
    cfg = make_cfg(tmp_path)
    api_history(cfg)
    when = T0 + 2 * HOUR + 600
    write_saved_vars(cfg, [scan_lua(when)])
    import time as _time

    real = _time.time
    _time.time = lambda: when + 60
    try:
        assert sync_once(cfg) is True
        assert load_feed(feed_path(cfg))["generated_at"] == when
        assert sync_once(cfg) is False  # already sent; nothing new
    finally:
        _time.time = real
    db = sqlite3.connect(cfg.db_path)
    assert db.execute("SELECT COUNT(*) FROM snapshots WHERE source = 'addon'").fetchone()[0] == 1
    db.close()


def test_remote_sync_posts_scans_to_server(tmp_path):
    from http.server import ThreadingHTTPServer

    from wowflip.server import make_handler

    server_cfg = replace(make_cfg(tmp_path / "server"), api_token="s3cret")
    api_history(server_cfg)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(server_cfg))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    import time as _time

    when = T0 + 2 * HOUR + 900
    real = _time.time
    _time.time = lambda: when + 60
    try:
        req = urllib.request.Request(url + "/api/v1/addon-scan", data=b'{"scans": []}', method="POST")
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req)
        assert err.value.code == 401

        pc = replace(make_cfg(tmp_path / "pc", sync_url=url), api_token="s3cret")
        write_saved_vars(pc, [scan_lua(when), scan_lua(when - 3000, faction="Horde")])
        assert sync_once(pc) is True
        data = (Path(pc.addon.wow_dir) / "_forever_" / "Interface" / "AddOns" / "WoWFlipData" / "Data.lua")
        assert f"-- generated_at={when}" in data.read_text(encoding="utf-8")
        sent = json.loads((pc.data_dir / "addon_scans_sent.json").read_text())
        assert len(sent) == 2  # the Horde scan was answered too, so it isn't resent
        assert sync_once(pc) is False
    finally:
        _time.time = real
        httpd.shutdown()
        httpd.server_close()
    db = sqlite3.connect(server_cfg.db_path)
    assert db.execute("SELECT COUNT(*) FROM snapshots WHERE source = 'addon'").fetchone()[0] == 1
    db.close()


@pytest.mark.skipif(not (shutil.which("lua5.1") or shutil.which("lua")), reason="Lua not installed")
def test_in_game_scan_runs_in_lua(tmp_path):
    from test_addon import sample_result

    from wowflip.addon_sync import render_data_lua
    from wowflip.feed import build_feed

    root = Path(__file__).resolve().parent.parent
    lua = shutil.which("lua5.1") or shutil.which("lua")
    data = tmp_path / "Data.lua"
    data.write_text(render_data_lua(build_feed(sample_result(), Config())), encoding="utf-8")
    out = subprocess.run([lua, str(root / "tests" / "addon" / "scan_harness.lua"), str(root / "addon" / "WoWFlip"),
                          str(data)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip().endswith("OK"), out.stdout + out.stderr
