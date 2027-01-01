"""Live loop behaviour: duplicates, lost replies, limits, restart, approval mode."""
import asyncio
import time

import pytest

from conftest import FakeFeed, random_bars
from haitham_bot import config
from haitham_bot.brokers.base import Broker, Rejected, Unknown
from haitham_bot.brokers.paper import PaperBroker
from haitham_bot.engine import Engine
from haitham_bot.models import Account, BrokerPosition, ClosedInfo, Fill, Signal
from haitham_bot.security import Vault

SYM = "XAUUSD"


def make(db, tmp_path, **risk):
    feed = FakeFeed({SYM: random_bars(1500, start=2000)})
    db.set("settings", config.merge(config.load({}), {"style": "candles", "timeframe": "H1", "symbols": {"binance": [SYM]}, "risk": {"news_filter": False, **risk}}))
    e = Engine(db, Vault(db, tmp_path), feed)
    e.paper.balance = 10000
    return e, feed


def sig(px, side="buy", bar=1, dist=10, strategy="trend"):
    s = 1 if side == "buy" else -1
    return Signal(SYM, "H1", strategy, side, 90, px, px - s * dist, px + 2 * s * dist, 5, bar, [{"ar": "سبب", "en": "why"}], "range")


def signal_row(e, s):
    return e.db.insert("signals", ts=time.time(), venue=e.venue_id, symbol=s.symbol, tf=s.tf, strategy=s.strategy, side=s.side, strength=s.strength,
                       price=s.price, sl=s.sl, tp=s.tp, atr=s.atr, bar_ts=s.bar_ts, regime="", reasons="[]", status="pending", expires=time.time() + 60)


async def go(e, v, s):
    return await e.execute(v, s, signal_row(e, s))


class FakeLive(Broker):
    name, account_id, is_demo = "fake", "1", None

    def __init__(self, feed, mode="ok"):
        super().__init__()
        self.feed, self.mode, self.pos, self.sent, self.connected, self.closed = feed, mode, {}, 0, True, {}

    def tick(self, s): return self.feed.tick(s)
    async def instruments(self): return await self.feed.instruments()
    async def spec(self, s): return await self.feed.spec(s)
    async def bars(self, *a): return await self.feed.bars(*a)
    async def subscribe(self, s): ...
    async def account(self): return Account(10000, 10000)
    async def positions(self): return list(self.pos.values())
    async def modify(self, i, sl, tp): self.pos[i].sl = sl

    async def open(self, symbol, side, volume, sl, tp, cid):
        self.sent += 1
        if self.mode == "reject":
            raise Rejected("no money", "الهامش غير كافٍ")
        p = BrokerPosition("77", symbol, side, volume, self.tick(symbol).ask, sl, tp, client_id=cid, open_ts=time.time())
        if self.mode != "lost":
            self.pos["77"] = p
        if self.mode in ("timeout", "lost"):
            raise Unknown("timeout")
        return Fill("77", p.open_price, volume)

    async def close(self, i, v, cid):
        self.closed[i] = ClosedInfo(1990, -50, reason="", ts=time.time())
        del self.pos[i]

    async def closed_info(self, i): return self.closed.get(i)


def go_live(e, feed, mode):
    b = FakeLive(feed, mode)
    e.broker, e.settings["mode"] = b, "auto"
    e.settings["symbols"]["broker"] = [SYM]
    return b


@pytest.mark.asyncio
async def test_paper_trade_full_cycle(db, tmp_path):
    e, feed = make(db, tmp_path)
    feed.quote(SYM, 2000)
    await e._limits()
    assert (await go(e, e.paper, sig(2000)))["ok"]
    t = db.one("SELECT * FROM trades")
    assert t["status"] == "open" and t["risk_money"] <= 10000 * .005 * 1.01
    feed.quote(SYM, 2025)
    e.paper.check_exits()
    await e._reconcile(e.paper)
    t = db.one("SELECT * FROM trades")
    assert t["status"] == "closed" and t["exit_reason"] == "tp" and 1.8 < t["r"] < 2.05
    assert e.paper.balance == pytest.approx(10000 + t["pnl"])


@pytest.mark.asyncio
async def test_same_signal_never_executes_twice(db, tmp_path):
    e, feed = make(db, tmp_path, max_open=5, max_per_symbol=3)
    feed.quote(SYM, 2000)
    b = go_live(e, feed, "ok")
    s = sig(2000)
    sid = signal_row(e, s)
    res = await asyncio.gather(*(e.execute(b, s, sid) for _ in range(5)))
    assert sum(r["ok"] for r in res) == 1 and b.sent == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,final", [("timeout", "open"), ("lost", "rejected")])
async def test_lost_reply_is_reconciled_not_resent(db, tmp_path, mode, final):
    e, feed = make(db, tmp_path)
    feed.quote(SYM, 2000)
    b = go_live(e, feed, mode)
    assert not (await go(e, b, sig(2000)))["ok"]
    assert db.one("SELECT status FROM trades")["status"] == "sending"
    db.run("UPDATE trades SET created=created-100")
    await e._reconcile(b)
    assert db.one("SELECT status FROM trades")["status"] == final and b.sent == 1


@pytest.mark.asyncio
async def test_rejected_order_is_reported(db, tmp_path):
    e, feed = make(db, tmp_path)
    feed.quote(SYM, 2000)
    r = await go(e, go_live(e, feed, "reject"), sig(2000))
    assert r["ar"] == "الهامش غير كافٍ" and db.one("SELECT status FROM trades")["status"] == "rejected"


@pytest.mark.asyncio
async def test_missing_stop_is_restored_and_external_close_recorded(db, tmp_path):
    e, feed = make(db, tmp_path)
    feed.quote(SYM, 2000)
    b = go_live(e, feed, "ok")
    await go(e, b, sig(2000))
    db.run("UPDATE trades SET open_ts=open_ts-60")
    want, b.pos["77"].sl = b.pos["77"].sl, None
    await e._reconcile(b)
    assert b.pos["77"].sl == want
    await b.close("77", None, "x")
    await e._reconcile(b)
    assert db.one("SELECT status FROM trades")["status"] == "open"        # one miss is not enough
    await e._reconcile(b)
    t = db.one("SELECT * FROM trades")
    assert t["status"] == "closed" and t["pnl"] == -50


@pytest.mark.asyncio
async def test_daily_loss_limit_closes_and_halts(db, tmp_path):
    e, feed = make(db, tmp_path, max_daily_loss_pct=.5, max_total_risk_pct=6, risk_pct=3, max_leverage=50, max_lot=100)
    feed.quote(SYM, 2000)
    await e._limits()
    assert (await go(e, e.paper, sig(2000, dist=20)))["ok"]
    feed.quote(SYM, 1990)
    e._acc.clear()
    await e._limits()
    await e._reconcile(e.paper)
    assert db.one("SELECT exit_reason x FROM trades")["x"] == "limit"
    r = await go(e, e.paper, sig(1990, bar=2))
    assert not r["ok"] and r["code"] == "day"


@pytest.mark.asyncio
async def test_gates(db, tmp_path):
    e, feed = make(db, tmp_path)
    feed.quote(SYM, 2000, spread=5)
    assert "السبريد" in (await e.gate(e.paper, sig(2000)))["ar"]
    feed.quote(SYM, 2000)
    assert await e.gate(e.paper, sig(2000)) is None
    feed.ticks[SYM].ts -= 120
    assert "سعر" in (await e.gate(e.paper, sig(2000)))["ar"]
    feed.quote(SYM, 2000)
    e.settings["risk"]["news_filter"] = True
    e.news.events = [dict(ts=time.time() + 600, cur="USD", title="NFP")]
    assert "NFP" in (await e.gate(e.paper, sig(2000)))["ar"]
    await e.emergency("none")
    assert e.halt(e.paper)["code"] == "emergency" and not e.running


@pytest.mark.asyncio
async def test_tiny_balance_is_refused_with_explanation(db, tmp_path):
    e, feed = make(db, tmp_path)
    e.paper.balance = 10
    feed.quote(SYM, 2000)
    r = await go(e, e.paper, sig(2000))
    assert not r["ok"] and "رأس المال" in r["ar"]


@pytest.mark.asyncio
async def test_cooldown_after_losses(db, tmp_path):
    e, feed = make(db, tmp_path, max_daily_loss_pct=10, max_weekly_loss_pct=20)
    await e._limits()
    for i in range(3):
        feed.quote(SYM, 2000)
        assert (await go(e, e.paper, sig(2000, bar=i)))["ok"]
        feed.quote(SYM, 1980)
        e.paper.check_exits()
        await e._reconcile(e.paper)
    assert e.halt(e.paper)["code"] == "cooldown"


@pytest.mark.asyncio
async def test_restart_keeps_positions_and_honours_missed_stop(db, tmp_path):
    e, feed = make(db, tmp_path)
    feed.quote(SYM, 2000)
    await go(e, e.paper, sig(2000))
    pid = next(iter(e.paper.pos))
    e.paper.pos[pid]["seen"] -= 3600
    e.paper._save()
    p2 = PaperBroker(feed, db, lambda: e.settings)
    assert pid in p2.pos
    b = random_bars(200, tf="M1", start=2000, vol=1e-5)
    b.l[-20] = 1900
    feed.data[SYM] = b
    await p2.catch_up()
    assert p2.closed[pid]["reason"] == "sl" and p2.closed[pid]["pnl"] < 0


@pytest.mark.asyncio
async def test_semi_mode_waits_for_approval(db, tmp_path):
    e, feed = make(db, tmp_path)
    feed.quote(SYM, 2000)
    b = go_live(e, feed, "ok")
    sid = signal_row(e, sig(2000))
    assert b.sent == 0
    a = await asyncio.gather(e.approve(sid), e.approve(sid))
    assert sum(x["ok"] for x in a) == 1 and b.sent == 1
    old = signal_row(e, sig(2000, bar=9))
    db.update("signals", old, expires=time.time() - 1)
    assert not (await e.approve(old))["ok"]


@pytest.mark.asyncio
async def test_real_money_gate(db, tmp_path):
    e, feed = make(db, tmp_path)
    b = go_live(e, feed, "ok")
    g = e.live_gate()
    assert g["real"] and not g["ok"] and [c["id"] for c in g["checks"] if not c["ok"]] == ["backtest", "paper"]
    e.recheck_gate()
    assert e.settings["mode"] == "paper"
    b.is_demo = True
    assert e.live_gate()["ok"]


@pytest.mark.asyncio
async def test_full_scan_loop_runs(db, tmp_path):
    e, feed = make(db, tmp_path, min_strength=0)
    for s in e.settings["strategies"].values():
        s["enabled"] = True
    e.running = True
    base = random_bars(4000, seed=5, start=2000)
    for i in range(2500, 2800):                                            # replay history as if live
        b = base[: i + 1]
        b.t = random_bars(len(b)).t
        feed.data[SYM] = b
        feed.quote(SYM, float(b.c[-1]))
        e._last_bar.clear(); e._retry.clear()
        db.run("UPDATE signals SET bar_ts=-id"); db.run("UPDATE trades SET client_id='old'||id")
        e.paper.check_exits()
        await e._reconcile(e.paper)
        await e._limits()
        if time.time() % 3600 > 2:
            await e._scan()
    made = db.one("SELECT COUNT(*) n FROM signals")["n"]
    assert made > 3 and db.one("SELECT COUNT(*) n FROM trades")["n"] >= 1
    st = await e.state()
    assert st["account"]["equity"] > 0 and st["market"][0]["symbol"] == SYM
