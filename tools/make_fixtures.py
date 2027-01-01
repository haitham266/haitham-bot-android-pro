"""Builds the JSON used by the Android UI tests from the real engine code, so both sides stay in step.
Prices here are synthetic and exist only inside tests."""
import asyncio, json, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "server/tests")]
from conftest import FakeFeed, random_bars                     # noqa: E402
from haitham_bot import backtest, config                       # noqa: E402
from haitham_bot.brokers.metatrader import BROKERS             # noqa: E402
from haitham_bot.db import DB                                  # noqa: E402
from haitham_bot.engine import Engine                          # noqa: E402
from haitham_bot.models import Spec                            # noqa: E402
from haitham_bot.security import Vault                         # noqa: E402
from haitham_bot.strategies import params_for                  # noqa: E402
from test_engine import SYM, sig, signal_row                   # noqa: E402


async def main():
    with tempfile.TemporaryDirectory() as d:
        db = DB(Path(d) / "x.db")
        bars = random_bars(1500, seed=4, start=2000, vol=.0015)
        db.set("settings", config.merge(config.load({}), {"style": "candles", "timeframe": "H1", "symbols": {"binance": [SYM, "BTCUSD"]}, "risk": {"news_filter": False}}))
        feed = FakeFeed({SYM: bars, "BTCUSD": random_bars(1500, seed=9, start=50000)})
        e = Engine(db, Vault(db, Path(d)), feed)
        e.running = True
        px = float(bars.c[-1])
        await e._limits()
        for k, move in ((1, 21), (2, -11), (3, 21)):
            feed.quote(SYM, px)
            await e.execute(e.paper, sig(px, bar=k), signal_row(e, sig(px, bar=k)))
            feed.quote(SYM, px + move)
            e.paper.check_exits(); await e._reconcile(e.paper)
        feed.quote(SYM, px)
        await e.execute(e.paper, sig(px, bar=9), signal_row(e, sig(px, bar=9)))
        feed.quote(SYM, px + 4)
        signal_row(e, sig(px, "sell", bar=10, strategy="bounce"))
        db.run("UPDATE trades SET reasons=?", json.dumps([{"ar": "الاتجاه: EMA21 فوق EMA50", "en": "Trend: EMA21 above EMA50"}, {"ar": "قوة الاتجاه ADX = 31", "en": "Trend strength ADX = 31"}], ensure_ascii=False))
        db.run("UPDATE signals SET reasons=(SELECT reasons FROM trades LIMIT 1)")
        e.news.events, e.news.loaded = [dict(ts=time.time() + 9e4, cur="USD", title="Non-Farm Employment Change")], time.time()
        e.running = False; await e._scan(); e.running = True
        load = lambda q: [{**r, "reasons": json.loads(r["reasons"] or "[]")} for r in db.all(q)]
        b = random_bars(8000, seed=2, tf="H4", start=2000)
        rep = backtest.full_test(b, "H4", "breakout", params_for("breakout"), Spec(SYM, contract_size=100), .25, .002, e.settings["risk"], e.settings["manage"], 10000)
        rep["tests_on_symbol"] = 9
        e.settings["style"] = "fast"
        bid = db.insert("backtests", ts=time.time(), status="running", symbol=SYM, strategy="fast")
        e.settings["fast"].update(target_pct=.05, stop_pct=.05, window_s=10)
        await e._fast_test(bid, SYM)
        e.settings["fast"] = dict(config.DEFAULTS["fast"])
        e.set_running(True); await e._fast(); await e._limits()
        fr = json.loads(db.one("SELECT result FROM backtests WHERE id=?", bid)["result"])
        out = dict(fast_report=fr, state=await e.state(), settings=e.settings, schema={**config.schema(), "brokers": BROKERS},
                   trades=load("SELECT * FROM trades WHERE status='closed' ORDER BY id DESC"), signals=load("SELECT * FROM signals ORDER BY id DESC LIMIT 4"),
                   candles=[[int(bars.t[i]), *(float(x[i]) for x in (bars.o, bars.h, bars.l, bars.c))] for i in range(1410, 1500)], report=rep)
        p = ROOT / "android/app/src/test/resources/fixtures.json"
        p.write_text(json.dumps(out, ensure_ascii=False))
        print(p, p.stat().st_size, [t["exit_reason"] for t in out["trades"]], out["state"]["account"])
asyncio.run(main())
