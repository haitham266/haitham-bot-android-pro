"""Pairing, authorisation, settings and secrets handling through the real HTTP layer."""
import base64
import json
import time

import pytest
from fastapi.testclient import TestClient

from conftest import FakeFeed, random_bars
from haitham_bot import config
from haitham_bot.api import create_app
from haitham_bot.engine import Engine
from haitham_bot.security import Auth, Vault, ensure_cert, pairing_string


@pytest.fixture
def ctx(db, tmp_path):
    db.set("settings", config.merge(config.load({}), {"style": "candles", "timeframe": "H1", "symbols": {"binance": ["XAUUSD"]}, "risk": {"news_filter": False}}))
    e = Engine(db, Vault(db, tmp_path), FakeFeed({"XAUUSD": random_bars(3000, start=2000)}))
    with TestClient(create_app(e, db)) as c:
        tok = c.post("/api/pair", json={"code": Auth(db).new_code(), "device": "phone"}).json()["token"]
        c.headers["authorization"] = f"Bearer {tok}"
        yield c, e, db


def test_everything_needs_a_token(ctx):
    c, e, db = ctx
    n = 0
    for r in c.app.routes:
        for m in getattr(r, "methods", None) or []:
            if r.path.startswith("/api") and r.path != "/api/pair" and m not in ("HEAD", "OPTIONS"):
                n += 1
                db_ = c.request(m, r.path.replace("{tid}", "1").replace("{sid}", "1").replace("{pid}", "1").replace("{action}", "approve").replace("{did}", "1").replace("{bid}", "1"),
                                headers={"authorization": "Bearer wrong"})
                assert db_.status_code in (401, 429), r.path
    assert n > 25


def test_pair_code_is_single_use_and_guessing_is_blocked(ctx):
    c, e, db = ctx
    code = Auth(db).new_code()
    assert c.post("/api/pair", json={"code": code}).status_code == 200
    assert c.post("/api/pair", json={"code": code}).status_code == 403
    assert [c.post("/api/pair", json={"code": "x"}).status_code for _ in range(12)][-1] == 429


def test_start_stop_state_and_ws(ctx):
    c, e, db = ctx
    assert c.post("/api/start").json()["ok"] and c.get("/api/state").json()["running"]
    with c.websocket_connect("/ws", headers={"authorization": c.headers["authorization"]}) as ws:
        kinds = {json.loads(ws.receive_text())["type"] for _ in range(1)}
        assert kinds <= {"state", "event"}
    assert c.post("/api/stop", json={}).json()["ok"] and not c.get("/api/state").json()["running"]
    assert c.post("/api/emergency", json={"close": "bot"}).json()["ok"]
    assert c.post("/api/start").status_code == 409
    c.post("/api/emergency/reset")
    assert c.post("/api/start").status_code == 200


def test_real_trading_is_locked_by_default(ctx):
    c, e, db = ctx
    r = c.post("/api/mode", json={"mode": "auto", "confirm": "CONFIRM"})
    assert r.status_code == 409 and e.settings["mode"] == "paper"
    assert c.put("/api/settings", json={"mode": "auto"}).status_code == 422


def test_bad_settings_are_refused(ctx):
    c, e, db = ctx
    for bad in ({"risk": {"risk_pct": 50}}, {"risk": {"risk_pct": "abc"}}, {"x": 1}, {"risk": 5}, {"symbols": {"binance": "XAU"}}, {"timeframe": "M7"}):
        r = c.put("/api/settings", json=bad)
        assert r.status_code == 422 and r.json()["detail"]["ar"], bad
    assert c.put("/api/settings", json={"risk": {"risk_pct": 1}}).json()["risk"]["risk_pct"] == 1


def test_secrets_are_encrypted_and_never_returned(ctx, tmp_path):
    c, e, db = ctx
    e.vault.put("broker", {"type": "exness", "private_key": "TOPSECRET", "label": "x"})
    assert b"TOPSECRET" not in (tmp_path / "t.db").read_bytes() + (tmp_path / "t.db-wal").read_bytes()
    assert e.vault.get("broker")["private_key"] == "TOPSECRET"
    for p in ("/api/state", "/api/settings", "/api/schema", "/api/events", "/api/devices"):
        assert "TOPSECRET" not in c.get(p).text and "token_hash" not in c.get(p).text
    assert (tmp_path / "secret.key").stat().st_mode & 0o77 == 0
    e.vault.drop("broker")


def test_backtest_job_runs_in_worker(ctx):
    c, e, db = ctx
    bid = c.post("/api/backtests", json={"symbol": "XAUUSD", "timeframe": "H1", "strategy": "trend", "bars": 3000}).json()["id"]
    for _ in range(100):
        r = c.get("/api/backtests").json()[0]
        if r["status"] != "running":
            break
        time.sleep(.2)
    assert r["status"] == "done", r
    full = c.get(f"/api/backtests/{bid}").json()
    assert full["walk_forward"]["folds"] and len(full["verdict"]["checks"]) == 6 and full["full"]["equity"]


def test_fast_test_job(ctx):
    c, e, db = ctx
    bid = c.post("/api/backtests", json={"symbol": "XAUUSD", "timeframe": "M5", "strategy": "fast"}).json()["id"]
    for _ in range(100):
        r = c.get("/api/backtests").json()[0]
        if r["status"] != "running":
            break
        time.sleep(.1)
    full = c.get(f"/api/backtests/{bid}").json()
    assert full["kind"] == "fast" and full["all"]["trades"] > 5 and len(full["verdict"]["checks"]) == 5


def test_revoked_device_loses_access(ctx):
    c, e, db = ctx
    me = next(d for d in c.get("/api/devices").json() if d["me"])
    c.delete(f"/api/devices/{me['id']}")
    assert c.get("/api/state").status_code == 401


def test_cert_is_stable_and_pairing_text(tmp_path):
    a, b = ensure_cert(tmp_path)[2], ensure_cert(tmp_path)[2]
    assert a == b and len(a) == 64
    s = pairing_string("1.2.3.4", 9555, a, "c")[4:]
    assert json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)))["p"] == 9555
