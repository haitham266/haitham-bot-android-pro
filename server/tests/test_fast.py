"""Fast style: rule, simulator and live behaviour."""
import asyncio
import json
import time

import numpy as np
import pytest

from conftest import FakeFeed, random_bars
from haitham_bot import config, fast
from haitham_bot.engine import Engine
from haitham_bot.security import Vault
from test_engine import go_live

SYM = "XAUUSD"


def walk(n=40000, seed=1, sd=.5):
    return 5000 + np.cumsum(np.random.default_rng(seed).normal(0, sd, n))


@pytest.mark.parametrize("follow", [True, False])
def test_live_tail_equals_full_history(follow):
    """The live engine only keeps the last minutes; it must decide exactly like the tester."""
    c = walk()
    full = fast.signals(c, 10, 2.5, follow)
    hits = np.flatnonzero(full)
    assert len(hits) > 50
    for i in [*hits[:10], *hits[-10:], 5000, 7777]:
        assert fast.signals(c[max(0, i - 480):i + 1], 10, 2.5, follow)[-1] == full[i]


def test_simulator_is_fair_and_charges_the_spread():
    res = []
    for s in range(15):
        c = walk(seed=s)
        o = np.concatenate([[c[0]], c[:-1]])
        args = (o, np.maximum(o, c), np.minimum(o, c), c, fast.signals(c, 10, 2.0))
        res.append([fast.summary(fast.simulate(*args, sp, 4, 4, 300, 5, 4))["average"] for sp in (0, 1)])
    free, paid = np.mean(res, axis=0)
    assert abs(free) < .25 and paid < free - .5


def test_simulator_position_rules():
    c = walk()
    o = np.concatenate([[c[0]], c[:-1]])
    r = fast.simulate(o, np.maximum(o, c), np.minimum(o, c), c, fast.signals(c, 10, 1.5), .1, 3, 3, 120, 5, 2)
    for a, b, s, _ in r:
        same = r[(r[:, 0] <= a) & (r[:, 1] > a)]
        assert len(same) <= 2 and len(set(same[:, 2])) == 1


def make(db, tmp_path, **f):
    feed = FakeFeed({SYM: random_bars(1500, start=2000)})
    db.set("settings", config.merge(config.load({}), {"symbols": {"binance": [SYM]}, "risk": {"news_filter": False},
                                                      "fast": {"lot": 1, "gap_s": 1, "window_s": 10, "target_pct": .05, "stop_pct": .05, **f}}))
    e = Engine(db, Vault(db, tmp_path), feed)
    feed.quote(SYM, 2000)
    return e, feed


def charge(e, feed, move=1.0):
    """Five quiet minutes, then a jump in the last seconds."""
    now = int(time.time())
    p = [2000 + .01 * (i % 2) for i in range(400)] + [2000 + move * k / 5 for k in range(1, 6)]
    e._sec[SYM] = [now - 1, p]
    feed.quote(SYM, 2000 + move)


@pytest.mark.asyncio
@pytest.mark.parametrize("move,side", [(1.0, "buy"), (-1.0, "sell")])
async def test_fast_trade_opens_with_users_lot_and_closes(db, tmp_path, move, side):
    e, feed = make(db, tmp_path)
    await e._limits()
    e.set_running(True)
    charge(e, feed, move)
    await e._fast()
    t = db.one("SELECT * FROM trades")
    assert (t["side"], t["volume"], t["status"], t["strategy"]) == (side, 1, "open", "fast")
    feed.quote(SYM, 2000 + move * 3)
    await e._fast(); await e._reconcile(e.paper)
    t = db.one("SELECT * FROM trades ORDER BY id LIMIT 1")
    assert t["status"] == "closed" and t["exit_reason"] == "tp" and t["pnl"] > 0


@pytest.mark.asyncio
async def test_no_trade_when_stopped_or_warming_up(db, tmp_path):
    e, feed = make(db, tmp_path)
    charge(e, feed)
    await e._fast()
    assert not db.all("SELECT * FROM trades")
    e.set_running(True)
    e._sec.clear()
    await e._fast()
    e._sec[SYM][0] -= 1
    await e._fast()
    assert e.fast_note[SYM]["wait"] > 290 and not db.all("SELECT * FROM trades")


@pytest.mark.asyncio
async def test_data_hole_restarts_warmup(db, tmp_path):
    e, feed = make(db, tmp_path)
    charge(e, feed)
    e._sec[SYM][0] -= 60
    await e._fast()
    assert len(e._sec[SYM][1]) == 1


@pytest.mark.asyncio
async def test_time_exit_and_session_loss_stop_the_bot(db, tmp_path):
    e, feed = make(db, tmp_path, session_loss=5, stop_pct=.2, hold_s=10)
    e.settings["risk"]["max_daily_loss_pct"] = 10
    await e._limits()
    e.set_running(True)
    charge(e, feed)
    await e._fast()
    assert db.one("SELECT COUNT(*) n FROM trades")["n"] == 1
    db.run("UPDATE trades SET open_ts=open_ts-60")
    feed.quote(SYM, 2000.9)
    await e._fast()
    assert db.one("SELECT exit_reason x FROM trades")["x"] == "time"
    e.paper.balance -= 6
    e._acc.clear()
    await e._limits()
    assert not e.running


@pytest.mark.asyncio
async def test_lot_bigger_than_session_limit_is_refused(db, tmp_path):
    e, feed = make(db, tmp_path, lot=50, session_loss=20)
    await e._limits()
    e.set_running(True)
    charge(e, feed)
    await e._fast()
    assert not db.all("SELECT * FROM trades") and "صغّر اللوت" in e.fast_note[SYM]["ar"]


@pytest.mark.asyncio
async def test_real_money_refuses_wide_spread_and_untested_rule(db, tmp_path):
    e, feed = make(db, tmp_path)
    b = go_live(e, feed, "ok")
    e.settings["style"] = "fast"
    assert [c["id"] for c in e.live_gate()["checks"] if not c["ok"]][0] == "backtest"
    e.running = True
    charge(e, feed)
    feed.quote(SYM, 2001, spread=.8)
    await e._fast()
    assert b.sent == 0 and "السبريد" in e.fast_note[SYM]["ar"]
    db.insert("backtests", ts=time.time(), status="done", symbol=SYM, tf="S1", strategy="fast", params=json.dumps(e.fast_rule()), passed=1)
    assert e._has_passed("fast", "XAUUSDm")


def test_embedded_engine_over_local_https(tmp_path):
    """The exact code path used inside the Android app."""
    import os
    import httpx
    from haitham_bot import mobile
    cwd = os.getcwd()
    try:
        for _ in range(2):                                             # stop + start again must work
            d = json.loads(mobile.start(str(tmp_path), 3))
            c = httpx.Client(base_url=f"https://127.0.0.1:{d['p']}", verify=False, trust_env=False, headers={"authorization": "Bearer " + d["t"]})
            s = c.get("/api/state").json()
            assert s["style"] == "fast" and mobile.alive()
            assert httpx.get(f"https://127.0.0.1:{d['p']}/api/state", verify=False, trust_env=False).status_code == 401
    finally:
        mobile.stop()
        os.chdir(cwd)
        os.environ.pop("HB_EMBEDDED", None)
    assert not mobile.alive()
