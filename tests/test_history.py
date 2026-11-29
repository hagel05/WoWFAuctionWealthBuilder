"""Moving scan history from a PC to the server (`wowflip push-history`)."""

import json
import sys
import threading
import urllib.request
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_scan import HOUR, FakeClient  # noqa: E402

from wowflip.config import Config
from wowflip.feed import feed_path, load_feed
from wowflip.history import HistoryError, describe, push_history
from wowflip.scan import run_scan
from wowflip.server import make_handler
from wowflip.store import Store


def make(tmp_path, name, token="s3cret", hours=0):
    cfg = Config(data_dir=tmp_path / name / "data", report_dir=tmp_path / name / "reports",
                 item_override_csv=tmp_path / "none.csv", api_token=token)
    if hours:
        store = Store(cfg.db_path)
        client = FakeClient()
        for h in range(hours):
            client.tick()
            run_scan(client, store, cfg, now=1_800_000_000 + h * HOUR)
        store.close()
    return cfg


@pytest.fixture
def server():
    started = []

    def start(cfg):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cfg))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        started.append(httpd)
        return f"http://127.0.0.1:{httpd.server_address[1]}"

    yield start
    for httpd in started:
        httpd.shutdown()
        httpd.server_close()


def test_push_history_replaces_a_fresh_server_and_rebuilds_its_feed(tmp_path, server):
    pc = make(tmp_path, "pc", hours=30)
    nas = make(tmp_path, "nas", hours=2)  # the container already did a scan or two
    url = server(nas)

    reply = push_history(pc, url)
    assert reply["snapshots"] == 30
    assert describe(nas.db_path)["snapshots"] == 30
    assert list(nas.data_dir.glob("wowflip.before-import-*.sqlite"))  # old one kept
    assert not list(nas.data_dir.glob("import-*"))  # temp upload cleaned up
    assert "flips" in load_feed(feed_path(nas))
    assert (nas.report_dir / "latest.html").is_file()


def test_push_history_will_not_overwrite_a_longer_history(tmp_path, server):
    pc = make(tmp_path, "pc", hours=3)
    nas = make(tmp_path, "nas", hours=5)
    url = server(nas)
    with pytest.raises(HistoryError, match="already has more"):
        push_history(pc, url)
    assert describe(nas.db_path)["snapshots"] == 5
    assert push_history(pc, url, replace_newer=True)["snapshots"] == 3


def test_import_needs_a_token_on_both_sides(tmp_path, server):
    pc = make(tmp_path, "pc", hours=2)
    open_nas = make(tmp_path, "open", token="")
    with pytest.raises(HistoryError, match="403"):
        push_history(pc, server(open_nas))
    nas = make(tmp_path, "nas")
    with pytest.raises(HistoryError, match="401"):
        push_history(replace(pc, api_token="wrong"), server(nas))
    assert not nas.db_path.exists()


def test_server_rejects_a_file_that_is_not_a_scan_database(tmp_path, server):
    nas = make(tmp_path, "nas")
    req = urllib.request.Request(server(nas) + "/api/v1/history", data=b"not sqlite" * 100, method="POST",
                                 headers={"Authorization": "Bearer s3cret"})
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req)
    assert err.value.code == 400
    assert "not a wowflip scan database" in json.loads(err.value.read())["error"]
    assert not nas.db_path.exists()


def test_report_page_needs_the_token_when_one_is_set(tmp_path, server):
    """The server may sit behind a reverse proxy on the internet."""
    nas = make(tmp_path, "nas", hours=2)
    from wowflip.history import rebuild_report

    rebuild_report(nas)
    url = server(nas)
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(url + "/")
    assert err.value.code == 401
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(url + "/?token=wrong")
    with urllib.request.urlopen(url + "/?token=s3cret") as r:
        cookie = r.headers["Set-Cookie"].split(";")[0]
        assert r.status == 200
    req = urllib.request.Request(url + "/", headers={"Cookie": cookie})
    with urllib.request.urlopen(req) as r:
        assert r.status == 200
    with urllib.request.urlopen(url + "/health") as r:  # Docker healthcheck stays open
        assert r.status == 200
    # Without a token (home network only) the report stays open.
    with urllib.request.urlopen(server(make(tmp_path, "open", token="")) + "/") as r:
        assert r.status == 200
