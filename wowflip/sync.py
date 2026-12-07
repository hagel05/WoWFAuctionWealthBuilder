"""Sync helper: keep the WoWFlipData addon on this PC up to date.

It gets the latest flip feed, either from the scanner's API on another machine
([addon] sync_url, e.g. your TrueNAS box) or from this PC's own scanner output,
writes it into the game's AddOns folder, and passes the gold the addon saw back
as the bankroll.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path

from wowflip.addon_sync import WowInstall
from wowflip.bankroll import apply_game_bankroll
from wowflip.config import Config
from wowflip.feed import feed_path, load_feed

log = logging.getLogger("wowflip")


class SyncError(RuntimeError):
    pass


def _request(cfg: Config, path: str, body: dict | None = None, timeout: float = 30):
    url = cfg.addon.sync_url.rstrip("/") + path
    headers = {"Accept": "application/json", "User-Agent": "wowflip-sync"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if cfg.api_token:
        headers["Authorization"] = f"Bearer {cfg.api_token}"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SyncError(f"{url} answered {exc.code} {exc.reason}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SyncError(f"could not reach {url}: {exc}") from exc


def fetch_feed(cfg: Config) -> dict:
    if cfg.addon.sync_url:
        feed = _request(cfg, "/api/v1/feed")
        if not isinstance(feed, dict) or "flips" not in feed:
            raise SyncError("the server sent something that is not a flip feed")
        return feed
    path = feed_path(cfg)
    if not path.is_file():
        raise SyncError(f"no scan output at {path} yet; run `wowflip scan` first")
    return load_feed(path)


def push_bankroll(cfg: Config, chars: dict) -> None:
    """Send the gold seen in game to wherever the scanner runs."""
    if not chars or not cfg.addon.bankroll_from_game:
        return
    if cfg.addon.sync_url:
        reply = _request(cfg, "/api/v1/bankroll", {"characters": chars})
        if reply.get("updated"):
            log.info("Sent bankroll %sg to the server.", reply.get("bankroll_gold"))
    else:
        apply_game_bankroll(cfg, chars)


def push_scans(cfg: Config, wow: WowInstall) -> bool:
    """Send Auction House scans made in game (Scan button) to the scanner's history.

    Returns True when the scanner rescored from one, so a new feed is waiting.
    """
    from wowflip.addon_scan import import_scans, load_sent, save_sent, saved_scans, scan_key

    sent = load_sent(cfg)
    todo = [s for s in saved_scans(wow) if scan_key(s) not in sent]
    if not todo:
        return False
    if cfg.addon.sync_url:
        reply = _request(cfg, "/api/v1/addon-scan", {"scans": todo}, timeout=300)
    elif cfg.db_path.is_file():
        reply = import_scans(cfg, todo)
    else:
        log.info("In-game scans found, but no scanner history here (%s) to add them to.", cfg.db_path)
        return False
    for why in reply.get("rejected") or []:
        log.warning("In-game scan not used: %s", why)
    if reply.get("imported"):
        log.info("Sent %d in-game scan(s) to the scanner%s.", reply["imported"],
                 "; flips rescored" if reply.get("rescored") else "")
    save_sent(cfg, sent | {scan_key(s) for s in todo})
    return bool(reply.get("rescored"))


MAX_PRICES_PER_PUSH = 5000


def save_vendor_prices(cfg: Config, prices: dict) -> int:
    """Store in-game vendor prices in this machine's scan history. Returns rows changed."""
    from wowflip.store import DB_LOCK, Store

    with DB_LOCK:
        store = Store(cfg.db_path)
        try:
            changed = store.save_game_prices(prices)
            store.commit()
        finally:
            store.close()
    return changed


def push_vendor_prices(cfg: Config, prices: dict) -> None:
    """Send the vendor prices the addon read in game to wherever the scanner runs."""
    if not prices:
        return
    newest = sorted(prices.items(), key=lambda kv: kv[1][1], reverse=True)[:MAX_PRICES_PER_PUSH]
    if cfg.addon.sync_url:
        body = {"prices": {str(i): [p, seen] for i, (p, seen) in newest}}
        reply = _request(cfg, "/api/v1/vendor-prices", body)
        changed = reply.get("changed", 0)
    else:
        changed = save_vendor_prices(cfg, dict(newest))
    if changed:
        log.info("Saved %d vendor prices read in game; the next scan uses them.", changed)


# Where Battle.net installs WoW by default; used when [addon] wow_dir isn't set.
DEFAULT_WOW_DIRS = (
    r"C:\Program Files (x86)\World of Warcraft",
    r"C:\Program Files\World of Warcraft",
)


def default_wow_install(cfg: Config) -> WowInstall | None:
    """WoW in its default install folder, if it is there."""
    for candidate in DEFAULT_WOW_DIRS:
        if (Path(candidate) / cfg.addon.game_folder).is_dir():
            log.info("Using the WoW folder at %s ([addon] wow_dir is not set).", candidate)
            return WowInstall(candidate, cfg.addon.game_folder)
    return None


def wow_install(cfg: Config) -> WowInstall:
    if not cfg.addon.wow_dir:
        found = default_wow_install(cfg)
        if found:
            return found
        raise SyncError("set [addon] wow_dir in config.toml to your World of Warcraft folder")
    return WowInstall(cfg.addon.wow_dir, cfg.addon.game_folder)


def sync_once(cfg: Config, force: bool = False) -> bool:
    """One pass. Returns True if new data was written for the game."""
    wow = wow_install(cfg)
    try:
        push_bankroll(cfg, wow.read_characters())
    except SyncError as exc:
        log.warning("Bankroll not sent: %s", exc)
    try:
        push_vendor_prices(cfg, wow.read_vendor_prices())
    except SyncError as exc:
        log.warning("Vendor prices not sent: %s", exc)
    try:
        if push_scans(cfg, wow):
            force = True
    except SyncError as exc:
        log.warning("In-game scans not sent (will retry): %s", exc)
    feed = fetch_feed(cfg)
    if not force and wow.written_generated_at() == int(feed.get("generated_at", 0)):
        return False
    path = wow.write_feed(feed)
    log.info(
        "Wrote %d flips and %d vendor flips to %s. /reload in game to see them.",
        len(feed.get("flips", [])), len(feed.get("vendor", [])), path,
    )
    if not wow.main_addon_installed():
        log.warning("The WoWFlip addon is not in %s yet; see the README to install it.", wow.addons_dir)
    return True


def _saved_vars_stamp(cfg: Config):
    """When the game last wrote the addon's SavedVariables (on /reload or logout)."""
    try:
        files = wow_install(cfg).saved_variable_files()
        return max((p.stat().st_mtime for p in files), default=None)
    except (SyncError, FileNotFoundError, OSError):
        return None


def _wait(cfg: Config, seconds: float, poll: float = 10) -> None:
    """Sleep until the next pass, waking early when the game saves (e.g. a /reload
    after an in-game scan), so the scan reaches the scanner within seconds."""
    start = _saved_vars_stamp(cfg)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(min(poll, max(0.0, deadline - time.monotonic())))
        stamp = _saved_vars_stamp(cfg)
        if stamp is not None and stamp != start:
            return


def sync_loop(cfg: Config) -> None:
    minutes = max(1.0, float(cfg.addon.sync_minutes))
    log.info("Sync helper running: checking every %g minutes. Ctrl+C to stop.", minutes)
    while True:
        try:
            sync_once(cfg)
        except (SyncError, FileNotFoundError, ValueError) as exc:
            log.error("Sync failed: %s", exc)
        except Exception:  # keep the helper alive through one bad pass
            log.exception("Sync failed")
        _wait(cfg, minutes * 60)
