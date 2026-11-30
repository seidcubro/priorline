"""Limits that stand between a mistake, or a stranger, and a cost.

Three of them: how much the public visit counter will read, how many games one
odds pull may pay for, and what the marketing routes do with their output.
None of these tests reaches a database or the network.
"""

import asyncio
import os
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

HOME = tempfile.mkdtemp()
os.environ["PRIORLINE_MARKETING"] = HOME
os.environ["MARKETING_TOKEN"] = "test-key"
os.environ["MARKETING_SCRIPTS"] = str(Path(__file__).resolve().parents[3] / "scripts")

from app.routes import marketing, odds, visits  # noqa: E402


class Asked:
    """A request that says how long it is, or does not, and counts what is read."""

    def __init__(self, pieces, stated=None):
        self.headers = {} if stated is None else {"content-length": str(stated)}
        self.pieces, self.read = pieces, 0

    async def stream(self):
        for p in self.pieces:
            self.read += len(p)
            yield p


def test_a_body_that_says_it_is_too_long_is_not_read():
    r = Asked([b"x" * 10], stated=500_000_000)
    assert asyncio.run(visits.small_body(r)) is None and r.read == 0


def test_a_body_with_no_stated_length_is_dropped_as_it_passes_the_limit():
    # A hundred megabytes on offer. It stops after the piece that crosses.
    r = Asked([b"x" * 1500] * 70_000)
    assert asyncio.run(visits.small_body(r)) is None
    assert r.read <= visits.MOST + 1500


def test_a_small_body_is_read_whole():
    r = Asked([b'{"kind": "view", ', b'"path": "/"}'])
    assert asyncio.run(visits.small_body(r)) == b'{"kind": "view", "path": "/"}'
    assert asyncio.run(visits.small_body(Asked([b"x"], stated="not a number"))) is None


def test_one_odds_pull_cannot_pay_for_a_season():
    odds.refuse_if_too_many(16)                       # a full week is fine
    odds.refuse_if_too_many(odds.MAX_EVENTS)
    with pytest.raises(HTTPException) as err:
        odds.refuse_if_too_many(272)                  # days_ahead typed too large
    assert err.value.status_code == 400 and "272 games" in err.value.detail
    odds.refuse_if_too_many(272, force=True)          # and can still be meant


def client():
    app = FastAPI()
    app.include_router(marketing.router, prefix="/api/v1")
    intel, _, _ = marketing.code()
    intel.OFFLINE[0] = True
    intel.OUTBOX[0] = False
    return TestClient(app), {"X-Marketing-Token": "test-key"}


def test_marketing_routes_need_the_key():
    c, key = client()
    assert c.get("/api/v1/marketing/state").status_code == 401
    assert c.get("/api/v1/marketing/state", headers={"X-Marketing-Token": "no"}).status_code == 401
    assert c.post("/api/v1/marketing/queue/take").status_code == 401
    assert c.get("/api/v1/marketing/state", headers=key).status_code == 200


def test_marketing_routes_leave_the_process_output_alone():
    # They used to point the whole process's output at a buffer for the
    # length of a request. Many at once, and it must still be where it was.
    c, key = client()
    before = sys.stdout
    errors = []

    def call(path):
        try:
            for _ in range(5):
                assert c.get(f"/api/v1/marketing/{path}", headers=key).status_code == 200
        except Exception as err:   # noqa: BLE001
            errors.append(err)
    threads = [threading.Thread(target=call, args=(p,))
               for p in ("state", "dashboard", "report", "state", "config", "queue")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors, errors
    assert sys.stdout is before


def test_a_bad_setting_is_refused_and_a_good_one_kept():
    c, key = client()
    post = lambda k, v: c.post("/api/v1/marketing/config", headers=key,          # noqa: E731
                               json={"key": k, "value": v})
    assert post("production.render_hours", "8").status_code == 400
    assert post("production.nope", 1).status_code == 400
    assert post("production.max_videos_per_day", "-3").status_code == 400
    assert post("stop", True).status_code == 200
    assert c.get("/api/v1/marketing/config", headers=key).json()["stop"] is True
    # Stopped: nothing is handed out to render.
    assert c.post("/api/v1/marketing/queue/take", headers=key).json()["job"] is None
    assert post("stop", False).status_code == 200


def test_a_video_sent_twice_or_older_does_not_change_the_record():
    c, key = client()
    intel, _, _ = marketing.code()
    row = {col: None for col in intel.ASSET_COLS}
    row.update(id="t1", made_at="2026-11-29T15:00:00+00:00", path="C:\\\\x\\\\2026-11-29-a\\\\video-1.mp4",
               format="pick", script="s", caption="the newer words", arms="{}")
    send = lambda r: c.post("/api/v1/marketing/assets", headers=key, json={"assets": [r]})   # noqa: E731
    assert send(row).json()["stored"] == 1 and send(row).json()["stored"] == 1
    assert send(dict(row, made_at="2026-11-01T00:00:00+00:00", caption="older")).status_code == 200
    con = intel.db()
    got = con.execute("SELECT COUNT(*) n, MAX(caption) c FROM assets WHERE id = 't1'").fetchone()
    con.close()
    assert got["n"] == 1 and got["c"] == "the newer words"
