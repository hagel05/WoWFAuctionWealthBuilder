"""Copy scan history from one machine to another (PC -> TrueNAS server).

`wowflip push-history` makes a consistent copy of this PC's wowflip.sqlite and
uploads it to the server's POST /api/v1/history. The server checks it is a
real scan database, swaps it in between scans and rebuilds its flip list.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from wowflip.config import Config
from wowflip.store import DB_LOCK

log = logging.getLogger("wowflip")
DAY = 86400
MAX_UPLOAD = 4 * 1024**3  # 4 GB; a month of hourly history is far smaller


class HistoryError(RuntimeError):
    pass


def describe(path: Path) -> dict:
    """Scans and days of history in a scan database; raises HistoryError if it isn't one."""
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise HistoryError("the database file is damaged")
            count, first, last = db.execute(
                "SELECT COUNT(*), MIN(taken_at), MAX(taken_at) FROM snapshots"
            ).fetchone()
        finally:
            db.close()
    except sqlite3.DatabaseError as exc:
        raise HistoryError(f"not a wowflip scan database ({exc})") from exc
    days = (last - first) / DAY if count else 0.0
    return {"snapshots": count, "first": first, "last": last, "history_days": round(days, 2)}


def install_history(cfg: Config, upload: Path, replace_newer: bool = False) -> dict:
    """Swap an uploaded database in as this machine's history. Returns describe()."""
    new = describe(upload)
    if not new["snapshots"]:
        raise HistoryError("the uploaded history has no scans in it")
    with DB_LOCK:  # waits for a running scan to finish
        if cfg.db_path.is_file() and not replace_newer:
            current = describe(cfg.db_path)
            if current["snapshots"] > new["snapshots"]:
                raise HistoryError(
                    f"the server already has more scans ({current['snapshots']}) than the upload "
                    f"({new['snapshots']}); use --replace to overwrite them"
                )
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        if cfg.db_path.is_file():
            backup = cfg.db_path.with_name(f"wowflip.before-import-{int(time.time())}.sqlite")
            os.replace(cfg.db_path, backup)
            log.info("Kept the previous history as %s.", backup.name)
        os.replace(upload, cfg.db_path)
        for leftover in ("-journal", "-wal", "-shm"):
            Path(str(cfg.db_path) + leftover).unlink(missing_ok=True)
        rebuild_report(cfg)
    log.info("Imported %d scans (%.1f days of history).", new["snapshots"], new["history_days"])
    return new


def rebuild_report(cfg: Config) -> None:
    """Rescore stored history so the feed and report reflect it right away."""
    from wowflip.feed import build_feed, feed_path, write_json_atomic
    from wowflip.report import write_reports
    from wowflip.scan import score
    from wowflip.store import Store

    store = Store(cfg.db_path)
    try:
        result = score(store, cfg, int(time.time()))
        result.changed = True
    finally:
        store.close()
    write_json_atomic(feed_path(cfg), build_feed(result, cfg))
    write_reports(result, cfg)


def receive_upload(cfg: Config, stream, length: int) -> Path:
    """Write an incoming upload to a temp file in the data folder."""
    if length <= 0 or length > MAX_UPLOAD:
        raise HistoryError("upload is empty or too large")
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="import-", suffix=".sqlite", dir=cfg.data_dir)
    left = length
    with os.fdopen(fd, "wb") as out:
        while left:
            chunk = stream.read(min(left, 1024 * 1024))
            if not chunk:
                break
            out.write(chunk)
            left -= len(chunk)
    if left:
        Path(name).unlink(missing_ok=True)
        raise HistoryError("the upload was cut off")
    return Path(name)


def push_history(cfg: Config, url: str, replace_newer: bool = False) -> dict:
    """Upload this machine's history to the server at url."""
    import json

    if not cfg.db_path.is_file():
        raise HistoryError(f"no history here: {cfg.db_path} does not exist")
    if not cfg.api_token:
        raise HistoryError("set WOWFLIP_API_TOKEN to the same value as on the server first")
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "wowflip.sqlite"
        src = sqlite3.connect(str(cfg.db_path))
        dst = sqlite3.connect(str(copy))
        try:
            src.backup(dst)  # consistent even if a scan is writing
        finally:
            dst.close()
            src.close()
        info = describe(copy)
        log.info("Sending %d scans (%.1f days, %.1f MB) to %s ...",
                 info["snapshots"], info["history_days"], copy.stat().st_size / 1e6, url)
        target = url.rstrip("/") + "/api/v1/history" + ("?replace=1" if replace_newer else "")
        with copy.open("rb") as fh:
            req = urllib.request.Request(target, data=fh, method="POST", headers={
                "Content-Type": "application/vnd.sqlite3",
                "Content-Length": str(copy.stat().st_size),
                "Authorization": f"Bearer {cfg.api_token}",
                "User-Agent": "wowflip-push-history",
            })
            try:
                with urllib.request.urlopen(req, timeout=900) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                try:
                    detail = json.loads(exc.read().decode("utf-8")).get("error", exc.reason)
                except ValueError:
                    detail = exc.reason
                raise HistoryError(f"the server answered {exc.code}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise HistoryError(f"could not reach {url}: {exc}") from exc
