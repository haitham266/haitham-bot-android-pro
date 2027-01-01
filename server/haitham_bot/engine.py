"""The 24/7 trading loop: prices -> signals -> risk gates -> orders -> management -> reconciliation."""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from . import analyst, config, fast
from .backtest import full_test, luck_probability
from .brokers.base import Broker, BrokerError, Rejected, Unknown
from .brokers.binance import BinanceFeed
from .brokers.paper import PaperBroker
from .db import DB
from .indicators import compute
from .models import Signal, TF_SECONDS
from .news import News
from .risk import PosState, manage, position_size, sign
from .security import Vault
from .strategies import STRATEGIES, signal_at

log = logging.getLogger("engine")
HISTORY = 1500                 # candles loaded per instrument
TRADES_FOR_LIVE = 20           # closed paper trades required before real money
SIDE_AR = {"buy": "شراء", "sell": "بيع"}
EXIT_AR = {"sl": "وقف الخسارة", "tp": "تحقق الهدف", "trail": "وقف متحرك", "manual": "إغلاق يدوي", "limit": "حد الخسارة",
           "emergency": "زر الطوارئ", "time": "انتهى وقت الصفقة", "session": "نهاية الجلسة", "day_end": "نهاية اليوم", "stop_out": "نقص الهامش", "broker": "أغلقها الوسيط", "no_stop": "تعذر وضع الوقف"}


def day_key(ts: float) -> int:
    return int((ts + config.TZ_OFFSET) // 86400)


def week_key(ts: float) -> int:
    return (day_key(ts) + 3) // 7          # weeks start on Monday


class Engine:
    def __init__(self, db: DB, vault: Vault, feed=None):
        self.db, self.vault = db, vault
        self.settings = config.load(db.get("settings"))
        self.feed = feed or BinanceFeed()
        self.broker: Broker | None = None
        self.broker_state = "none"                       # none | connecting | connected | error
        self.broker_error = {"ar": "", "en": ""}
        self.paper = PaperBroker(self.feed, db, lambda: self.settings)
        self.news = News(db)
        self.running = bool(db.get("running", False))
        self.listeners: set[asyncio.Queue] = set()
        self.market: dict[str, dict] = {}                # latest analysis per instrument
        self._last_bar: dict[str, int] = {}
        self._retry: dict[str, float] = {}
        self._missing: dict[int, int] = {}
        self._tasks: list[asyncio.Task] = []
        self._order_lock = asyncio.Lock()
        self._acc: dict[str, tuple[float, object]] = {}
        self._was_connected: dict[str, bool] = {}
        self._broker_task: asyncio.Task | None = None
        self._said: dict[str, float] = {}
        self.started = time.time()
        self._sec: dict[str, list] = {}                  # fast style: [last second, [one mid price per second]]
        self._next_fast: dict[str, float] = {}
        self.fast_note: dict[str, dict] = {}
        self._apply_spreads()
        self.last_step = time.time()

    # ======================== lifecycle ========================
    async def start(self):
        # A trade left in 'sending' by a crash is reconciled against the broker, never resent.
        self.db.run("UPDATE backtests SET status='error', error='restart' WHERE status='running'")
        self._pick_paper_feed()
        try:
            await self.paper.catch_up()
        except BrokerError as e:
            log.warning("paper catch-up: %s", e)
        self._tasks = [asyncio.create_task(self._loop("step", self._step, 1)),
                       asyncio.create_task(self._loop("fast", self._fast, 0.5)), asyncio.create_task(self._loop("slow", self._slow, 60))]
        if self.vault.get("broker"):
            self.connect_broker()
        if self.running:
            self.event("info", "bot", "عاد السيرفر للعمل", "Server restarted", "استأنف البوت العمل تلقائيًا", "The bot resumed automatically")

    async def stop(self):
        for t in self._tasks + ([self._broker_task] if self._broker_task else []):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.feed.stop()
        if self.broker:
            await self.broker.stop()

    async def _loop(self, name, fn, period):
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except BrokerError as e:
                self.warn_once(f"{name}:{e.en[:40]}", "error", "خطأ في الاتصال", "Connection problem", e.ar, e.en)
            except Exception as e:  # noqa: BLE001 - one bad step must not stop trade management
                log.exception("%s failed", name)
                self.warn_once(f"{name}:{type(e).__name__}", "error", "خطأ داخلي", "Internal error", type(e).__name__, type(e).__name__)
            await asyncio.sleep(period)

    # ======================== events ========================
    def event(self, level, kind, ar, en, body_ar="", body_en="", **data):
        e = dict(ts=time.time(), level=level, kind=kind, ar=ar, en=en, body_ar=body_ar, body_en=body_en, data=data)
        e["id"] = self.db.insert("events", **{**e, "data": json.dumps(data, ensure_ascii=False)})
        for q in list(self.listeners):
            try:
                q.put_nowait({"type": "event", "event": e})
            except asyncio.QueueFull:
                pass
        return e

    def warn_once(self, key, kind, ar, en, body_ar="", body_en="", every=1800):
        if time.time() - self._said.get(key, 0) > every:
            self._said[key] = time.time()
            self.event("warn", kind, ar, en, body_ar, body_en)

    def audit(self, ar, en, **data):
        self.event("info", "audit", ar, en, **data)

    # ======================== venue ========================
    def _pick_paper_feed(self):
        use_broker = self.settings["paper_feed"] == "broker" and self.broker is not None
        self.paper.feed = self.broker if use_broker else self.feed

    @property
    def live(self) -> bool:
        return self.settings["mode"] != "paper"

    @property
    def venue(self) -> Broker | None:
        return self.broker if self.live else self.paper

    @property
    def venue_id(self) -> str:
        return f"{self.broker.name}:{self.broker.account_id}" if self.live and self.broker else ("live" if self.live else "paper")

    @property
    def symbols_key(self) -> str:
        return "broker" if self.live or self.settings["paper_feed"] == "broker" else "binance"

    @property
    def symbols(self) -> list[str]:
        return self.settings["symbols"][self.symbols_key]

    def make_broker(self, cred: dict) -> Broker:
        if cred["type"] == "exness":
            from .brokers.exness import ExnessBroker
            return ExnessBroker(cred["api_key"], cred["private_key"], cred["gateway"], cred["account_id"])
        from .brokers.metatrader import MetaTraderBroker
        return MetaTraderBroker(cred["token"], cred["account_id"])

    def connect_broker(self):
        if self._broker_task and not self._broker_task.done():
            self._broker_task.cancel()
        self._broker_task = asyncio.create_task(self._connect_broker())

    async def _connect_broker(self):
        delay = 15
        while True:
            cred = self.vault.get("broker")
            if not cred:
                return
            self.broker_state = "connecting"
            try:
                b = self.make_broker(cred)
                await b.start()
                old, self.broker = self.broker, b
                if old:
                    await old.stop()
                self.broker_state, self.broker_error = "connected", {"ar": "", "en": ""}
                self._pick_paper_feed()
                self._last_bar.clear()
                if not self.settings["symbols"]["broker"]:
                    self.settings["symbols"]["broker"] = self._default_symbols(await b.instruments())
                    self.save_settings()
                kind_ar = {True: "حساب تجريبي", False: "حساب حقيقي", None: "يُعامل كحساب حقيقي"}[b.is_demo]
                kind_en = {True: "demo account", False: "real account", None: "treated as real"}[b.is_demo]
                self.event("info", "connection", "تم ربط حساب التداول", "Trading account connected",
                           f"{cred.get('label', '')} {b.account_id} — {kind_ar}", f"{cred.get('label', '')} {b.account_id} - {kind_en}")
                return
            except BrokerError as e:
                self.broker_state, self.broker_error = "error", {"ar": e.ar, "en": e.en}
                self.warn_once("broker:" + e.en[:40], "connection", "تعذر الاتصال بالوسيط", "Broker connection failed", e.ar, e.en)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 600)

    @staticmethod
    def _default_symbols(items) -> list[str]:
        out = []
        for want in ("XAUUSD", "BTCUSD"):
            m = sorted((i["symbol"] for i in items if i["symbol"].upper().startswith(want) or (want == "XAUUSD" and i["symbol"].upper().startswith("GOLD"))), key=len)
            out += m[:1]
        return out

    async def disconnect_broker(self):
        if self._broker_task:
            self._broker_task.cancel()
        if self.live:
            self.set_mode_paper("فُصل حساب التداول", "Trading account removed")
        if self.broker:
            await self.broker.stop()
        self.broker, self.broker_state = None, "none"
        self.settings["paper_feed"] = "binance"
        self.save_settings()
        self._pick_paper_feed()

    def _apply_spreads(self):
        if isinstance(getattr(self.feed, "spreads", None), dict):
            p = self.settings["paper"]
            self.feed.spreads.update(BTCUSD=p["btc_spread"], XAUUSD=p["gold_spread"])

    @property
    def is_fast(self) -> bool:
        return self.settings["style"] == "fast"

    def fast_rule(self) -> dict:
        return {k: self.settings["fast"][k] for k in config.FAST_RULE}

    def save_settings(self):
        self.db.set("settings", self.settings)

    def set_mode_paper(self, why_ar, why_en):
        self.settings["mode"] = "paper"
        self.save_settings()
        self._last_bar.clear()
        self.event("warn", "risk", "تم الرجوع إلى التداول التجريبي", "Switched back to paper trading", why_ar, why_en)

    # ======================== live-money gate ========================
    def live_gate(self) -> dict:
        """What must be true before real money can be traded. Demo accounts skip the evidence checks."""
        b, checks = self.broker, []
        connected = bool(b and b.connected)
        checks.append(dict(id="broker", ok=connected, ar="حساب التداول متصل", en="Trading account connected"))
        real = not (b and b.is_demo is True)
        if real:
            on = ["fast"] if self.is_fast else [n for n, s in self.settings["strategies"].items() if s["enabled"]]
            title = lambda n, k: {"ar": "السكالبينج السريع", "en": "Fast scalping"}[k] if n == "fast" else STRATEGIES[n][k]  # noqa: E731
            missing = [(n, s) for n in on for s in self.settings["symbols"]["broker"] if not self._has_passed(n, s)]
            ex = f" ({title(missing[0][0], 'ar')} / {missing[0][1]})" if missing else ""
            ex_en = f" ({title(missing[0][0], 'en')} / {missing[0][1]})" if missing else ""
            checks.append(dict(id="backtest", ok=bool(on and self.settings["symbols"]["broker"] and not missing),
                               ar="كل استراتيجية مفعلة اجتازت الاختبار على كل أصل بإعداداتها الحالية" + ex,
                               en="Every enabled strategy passed the test on every instrument with its current settings" + ex_en))
            n = self.db.one("SELECT COUNT(*) n FROM trades WHERE venue='paper' AND status='closed'")["n"]
            checks.append(dict(id="paper", ok=n >= TRADES_FOR_LIVE, ar=f"إكمال {TRADES_FOR_LIVE} صفقة تجريبية ({n}/{TRADES_FOR_LIVE})",
                               en=f"{TRADES_FOR_LIVE} closed paper trades ({n}/{TRADES_FOR_LIVE})"))
        return {"real": real, "ok": all(c["ok"] for c in checks), "checks": checks}

    def _has_passed(self, strategy, symbol) -> bool:
        if strategy == "fast":                         # one-second history exists only on Binance: matched by instrument family
            fam = "BTCUSD" if "BTC" in symbol.upper() else "XAUUSD" if any(x in symbol.upper() for x in ("XAU", "GOLD")) else symbol
            return any(json.loads(r["params"]) == self.fast_rule() for r in self.db.all(
                "SELECT params FROM backtests WHERE passed=1 AND strategy='fast' AND symbol=? AND ts>?", fam, time.time() - 45 * 86400))
        p = self.settings["strategies"][strategy]["params"]
        return any(json.loads(r["params"]) == p for r in self.db.all(
            "SELECT params FROM backtests WHERE passed=1 AND feed='broker' AND strategy=? AND symbol=? AND tf=? AND ts>?",
            strategy, symbol, self.settings["timeframe"], time.time() - 45 * 86400))

    def recheck_gate(self):
        """After any settings change: real-money trading continues only if the new settings are also proven."""
        if self.live and not self.live_gate()["ok"]:
            bad = next(c for c in self.live_gate()["checks"] if not c["ok"])
            self.set_mode_paper(f"الإعدادات الجديدة لا تحقق الشرط: {bad['ar']}", f"New settings fail the check: {bad['en']}")

    # ======================== main step ========================
    async def _step(self):
        self.last_step = time.time()
        await self._subscribe()
        self.paper.check_exits()
        for v in self._venues():
            self._watch_connection(v)
            if v.connected:
                await self._reconcile(v)
        await self._limits()
        await self._scan()
        self.db.run("UPDATE signals SET status='expired' WHERE status='pending' AND expires<?", time.time())

    def _venues(self) -> list[Broker]:
        return [self.paper] + ([self.broker] if self.broker else [])

    def vid(self, v: Broker) -> str:
        return "paper" if v is self.paper else f"{v.name}:{v.account_id}"

    async def _subscribe(self):
        used = {t["symbol"] for t in self.db.all("SELECT symbol FROM trades WHERE venue='paper' AND status='open'")}
        if self.paper.feed is self.feed:
            await self.feed.subscribe(sorted(set(self.settings["symbols"]["binance"]) | used))
            used = set()
        if self.broker:
            own = {t["symbol"] for t in self.db.all("SELECT symbol FROM trades WHERE venue=? AND status='open'", self.vid(self.broker))}
            await self.broker.subscribe(sorted(set(self.settings["symbols"]["broker"]) | used | own))

    def _watch_connection(self, v):
        k, now = self.vid(v), v.connected
        was = self._was_connected.get(k)
        if was is not None and was != now and time.time() - self.started > 30:
            who = "الأسعار" if v is self.paper else "الوسيط"
            en = "Price feed" if v is self.paper else "Broker"
            if now:
                self.event("info", "connection", f"عاد الاتصال: {who}", f"{en} reconnected")
            else:
                self.event("warn", "connection", f"انقطع الاتصال: {who}", f"{en} disconnected", "يعيد البوت الاتصال تلقائيًا", "Reconnecting automatically")
        self._was_connected[k] = now

    # ======================== signals ========================
    async def _scan(self):
        v, tf = self.venue, self.settings["timeframe"]
        if not v or not v.connected:
            return
        sec, now = TF_SECONDS[tf], time.time()
        current = int(now // sec) * sec
        for sym in list(self.symbols):
            key = f"{self.venue_id}|{sym}|{tf}"
            if self._last_bar.get(key, 0) >= current - sec or now < self._retry.get(key, 0) or now - current < 2:
                continue
            try:
                bars = await v.bars(sym, tf, HISTORY)
            except BrokerError as e:
                self._retry[key] = now + 30
                self.warn_once(f"bars:{sym}", "error", f"تعذر تحميل بيانات {sym}", f"Cannot load {sym}", e.ar, e.en)
                continue
            if len(bars) < 300:
                self._retry[key] = now + 300
                self.warn_once(f"short:{sym}", "error", f"بيانات {sym} غير كافية", f"Not enough {sym} history", f"{len(bars)} شمعة فقط", f"only {len(bars)} candles")
                continue
            newest = int(bars.t[-1])
            fresh = newest >= current - sec
            if not fresh and now - current < 20:             # the closing candle is not published yet
                self._retry[key] = now + 3
                continue
            self._last_bar[key] = current - sec              # closed market: look again at the next candle
            f = await asyncio.to_thread(compute, bars, tf)
            info = analyst.describe(f)
            self.market[sym] = {**info, "symbol": sym, "tf": tf, "price": float(bars.c[-1]), "bar_ts": newest, "fresh": fresh}
            if not fresh:
                continue
            await self._manage(v, sym, f)
            if self.running and not self.is_fast:
                await self._signals(v, sym, tf, f, info["regime"])

    async def _signals(self, v, sym, tf, f, regime):
        found = []
        for name, cfg in self.settings["strategies"].items():
            if cfg["enabled"]:
                s = signal_at(name, f, cfg["params"], -1, sym, tf, regime)
                if s:
                    found.append(s)
        if not found:
            return
        odd = analyst.market_anomaly(f)
        conflict = len({s.side for s in found}) > 1
        for s in sorted(found, key=lambda x: -x.strength):
            row = dict(ts=time.time(), venue=self.venue_id, symbol=sym, tf=tf, strategy=s.strategy, side=s.side, strength=s.strength,
                       price=s.price, sl=s.sl, tp=s.tp, atr=s.atr, bar_ts=s.bar_ts, regime=s.regime,
                       reasons=json.dumps(s.reasons, ensure_ascii=False), status="skipped",
                       expires=time.time() + min(TF_SECONDS[tf], 900))
            if self.db.one("SELECT id FROM signals WHERE venue=? AND symbol=? AND tf=? AND strategy=? AND side=? AND bar_ts=?",
                           self.venue_id, sym, tf, s.strategy, s.side, s.bar_ts):
                continue                                                          # already handled before a restart
            sid = self.db.insert("signals", **row)
            no = ({"ar": "إشارتان متعاكستان في الوقت نفسه", "en": "Opposite signals at the same time"} if conflict else odd) or await self.gate(v, s)
            if no:
                self.db.update("signals", sid, note_ar=no["ar"], note_en=no["en"])
            elif self.settings["mode"] == "semi":
                self.db.update("signals", sid, status="pending")
                self.event("info", "signal", f"إشارة {SIDE_AR[s.side]} {sym} بانتظار موافقتك", f"{s.side.upper()} {sym} needs your approval",
                           f"{STRATEGIES[s.strategy]['ar']} · القوة {s.strength}%", f"{STRATEGIES[s.strategy]['en']} · strength {s.strength}%", signal=sid)
            else:
                await self.execute(v, s, sid)

    # ======================== risk gates ========================
    async def gate(self, v: Broker, s: Signal) -> dict | None:
        """Returns the reason an entry is refused, or None. Runs before every entry, approvals included."""
        r, sym = self.settings["risk"], s.symbol
        no = lambda ar, en: {"ar": ar, "en": en}  # noqa: E731
        halt = self.halt(v)
        if halt:
            return halt
        if s.strategy == "fast":
            return await self._fast_gate(v, s)
        if s.strength < r["min_strength"]:
            return no(f"قوة الإشارة {s.strength}% أقل من الحد {r['min_strength']}%", f"Strength {s.strength}% is below {r['min_strength']}%")
        if not r["allow_buy" if s.side == "buy" else "allow_sell"]:
            return no("هذا الاتجاه معطل في الإعدادات", "This direction is disabled")
        mine = self.db.all("SELECT * FROM trades WHERE venue=? AND status IN ('open','sending')", self.vid(v))
        if len(mine) >= r["max_open"]:
            return no("وصلت للحد الأقصى للصفقات المفتوحة", "Maximum open trades reached")
        if sum(t["symbol"] == sym for t in mine) >= r["max_per_symbol"]:
            return no("توجد صفقة مفتوحة على نفس الأصل", "A trade is already open on this instrument")
        spec = await v.spec(sym)
        if not spec.tradable:
            return no("الأصل مغلق للتداول حاليًا", "Instrument is not tradable now")
        t = v.tick(sym)
        if not t or time.time() - t.ts > 60:
            return no("لا يوجد سعر لحظي حديث", "No fresh live price")
        dist = abs(s.price - s.sl)
        if t.spread > dist * r["max_spread_pct_of_stop"] / 100:
            return no(f"السبريد مرتفع: {100 * t.spread / dist:.0f}% من مسافة الوقف", f"Spread too high: {100 * t.spread / dist:.0f}% of the stop distance")
        if dist <= spec.min_stop:
            return no("مسافة الوقف أقل من المسموح لدى الوسيط", "Stop is closer than the broker allows")
        if r["news_filter"]:
            ev = self.news.blocking(sym, r["news_before_min"], r["news_after_min"])
            if ev:
                return no(f"خبر اقتصادي قوي قريب: {ev['cur']} {ev['title']}", f"High-impact news nearby: {ev['cur']} {ev['title']}")
        return None

    # ======================== fast style ========================
    def _sample(self, sym: str, mid: float, now: int) -> bool:
        """Keeps one price per second. Returns True when a new second was added."""
        rec = self._sec.get(sym)
        if rec is None or now - rec[0] > 20:                       # a hole in the data: start over instead of guessing
            self._sec[sym] = [now, [mid]]
            return False
        if now == rec[0]:
            return False
        rec[1].extend([rec[1][-1]] * (now - rec[0] - 1) + [mid])
        rec[0] = now
        del rec[1][:-(fast.WARMUP + 200)]
        return True

    async def _fast(self):
        v = self.venue
        if not v or not self.is_fast:
            return
        self.paper.check_exits()
        now, cfg = time.time(), self.settings["fast"]
        for t in self.db.all("SELECT * FROM trades WHERE venue=? AND status='open' AND strategy='fast' AND open_ts<?", self.vid(v), now - cfg["hold_s"]):
            if not t["exit_reason"] and v.connected:
                await self.close_trade(v, t, "time")
        for sym in self.symbols:
            tick = v.tick(sym)
            if not tick or now - tick.ts > 15:
                self.fast_note[sym] = {"ar": "بانتظار السعر", "en": "Waiting for price"}
                continue
            if not self._sample(sym, tick.mid, int(now)):
                continue
            prices = self._sec[sym][1]
            left = fast.WARMUP + 1 - len(prices)
            if left > 0:
                self.fast_note[sym] = {"ar": f"يجمع الأسعار، بقي {left // 60}:{left % 60:02d}", "en": f"Collecting prices, {left // 60}:{left % 60:02d} left", "wait": left}
                continue
            if not self.running or not v.connected:
                self.fast_note[sym] = {"ar": "جاهز", "en": "Ready"}
                continue
            side = int(fast.signals(np.array(prices), cfg["window_s"], cfg["power"], cfg["follow"])[-1])
            if not side:
                self.fast_note[sym] = {"ar": "يراقب، لا توجد حركة كافية", "en": "Watching, no strong move"}
                continue
            if now < self._next_fast.get(sym, 0):
                continue
            px = tick.ask if side > 0 else tick.bid
            move = prices[-1] - prices[-1 - cfg["window_s"]]
            why = [{"ar": f"حركة سريعة {move:+.2f} خلال {cfg['window_s']} ثانية", "en": f"Fast move {move:+.2f} in {cfg['window_s']} s"},
                   {"ar": "مع اتجاه الحركة" if cfg["follow"] else "عكس الحركة", "en": "With the move" if cfg["follow"] else "Against the move"}]
            s = Signal(sym, "S1", "fast", "buy" if side > 0 else "sell", 100, px, px * (1 - side * cfg["stop_pct"] / 100),
                       px * (1 + side * cfg["target_pct"] / 100), 0.0, int(now), why)
            r = await self.execute(v, s, None, cfg["lot"])
            if r["ok"]:
                self._next_fast[sym] = now + cfg["gap_s"]
                self.fast_note[sym] = {"ar": "فتح صفقة", "en": "Opened a trade"}
            else:
                self._next_fast[sym] = now + 2
                self.fast_note[sym] = {"ar": r["ar"], "en": r["en"]}

    async def _fast_gate(self, v: Broker, s: Signal) -> dict | None:
        cfg, r, no = self.settings["fast"], self.settings["risk"], lambda ar, en: {"ar": ar, "en": en}
        if not r["allow_buy" if s.side == "buy" else "allow_sell"]:
            return no("هذا الاتجاه معطل في الإعدادات", "This direction is disabled")
        mine = [t for t in self.db.all("SELECT * FROM trades WHERE venue=? AND status IN ('open','sending')", self.vid(v)) if t["symbol"] == s.symbol]
        if len(mine) >= cfg["max_positions"]:
            return no("وصل إلى أقصى عدد صفقات معًا", "Maximum simultaneous trades reached")
        if any(t["side"] != s.side for t in mine):
            return no("ينتظر إغلاق صفقات الاتجاه الآخر", "Waiting for the other direction to close")
        spec, t = await v.spec(s.symbol), v.tick(s.symbol)
        if not spec.tradable or not t or time.time() - t.ts > 15:
            return no("لا يوجد سعر حديث", "No fresh price")
        if not spec.round_volume(cfg["lot"]):
            return no(f"أصغر لوت لهذا الأصل {spec.vol_min:g}", f"The smallest lot here is {spec.vol_min:g}")
        target = abs(s.tp - s.price)
        if min(target, abs(s.price - s.sl)) <= spec.min_stop:
            return no("الهدف أو الوقف أقرب مما يسمح به الوسيط", "Target or stop is closer than the broker allows")
        if v.is_demo is not True and t.spread > target / 2:
            return no("السبريد أكبر من نصف الهدف، لا ينفع بمال حقيقي", "Spread is over half the target; refused with real money")
        if r["news_filter"] and self.news.blocking(s.symbol, r["news_before_min"], r["news_after_min"]):
            return no("خبر اقتصادي قوي قريب", "High-impact news nearby")
        return None

    def halt(self, v: Broker) -> dict | None:
        """Account-wide stop conditions."""
        st = self._risk_state(v)
        if st.get("emergency"):
            return {"ar": "وضع الطوارئ مفعل", "en": "Emergency stop is active", "code": "emergency"}
        if st.get("day_halt") == day_key(time.time()):
            return {"ar": "توقف التداول حتى الغد: " + st.get("why_ar", ""), "en": "Trading stopped until tomorrow: " + st.get("why_en", ""), "code": "day"}
        if st.get("week_halt") == week_key(time.time()):
            return {"ar": "توقف التداول حتى الأسبوع القادم: حد الخسارة الأسبوعي", "en": "Trading stopped until next week: weekly loss limit", "code": "week"}
        if st.get("cool_until", 0) > time.time():
            return {"ar": f"استراحة بعد خسائر متتالية: {int((st['cool_until'] - time.time()) / 60) + 1} دقيقة",
                    "en": f"Cooling down after consecutive losses: {int((st['cool_until'] - time.time()) / 60) + 1} min", "code": "cooldown"}
        return None

    def _risk_state(self, v) -> dict:
        return self.db.get("risk:" + self.vid(v)) or {}

    def _set_risk(self, v, **kw):
        self.db.set("risk:" + self.vid(v), {**self._risk_state(v), **kw})

    async def account(self, v: Broker, max_age=2.0):
        k = self.vid(v)
        if k not in self._acc or time.time() - self._acc[k][0] > max_age:
            self._acc[k] = (time.time(), await v.account())
        return self._acc[k][1]

    async def _limits(self):
        """Daily/weekly loss limits, measured on equity (floating losses count)."""
        for v in self._venues():
            if not v.connected:
                continue
            a, st, now, r = await self.account(v), self._risk_state(v), time.time(), self.settings["risk"]
            upd = {}
            if st.get("day") != day_key(now):
                upd.update(day=day_key(now), day_equity=a.equity)
            if st.get("week") != week_key(now):
                upd.update(week=week_key(now), week_equity=a.equity)
            if upd:
                self._set_risk(v, **upd)
                st = self._risk_state(v)
            if v is not self.venue:
                continue
            day = (a.equity / st["day_equity"] - 1) * 100 if st["day_equity"] > 0 else 0
            week = (a.equity / st["week_equity"] - 1) * 100 if st["week_equity"] > 0 else 0
            gain, hit = a.equity - st["day_equity"], None
            if self.running and st.get("session_ts") and not st.get("session_equity"):
                self._set_risk(v, session_equity=a.equity)
                st = self._risk_state(v)
            if self.is_fast and self.running and st.get("session_equity"):
                run, f = a.equity - st["session_equity"], self.settings["fast"]
                end = ("تحقق هدف الجلسة", "session target reached") if f["session_target"] and run >= f["session_target"] else \
                    ("بلغت الجلسة أقصى خسارة", "session loss limit reached") if run <= -f["session_loss"] else None
                if end:
                    self.set_running(False)
                    self.event("risk", "risk", f"توقف البوت: {end[0]}", f"Bot stopped: {end[1]}", f"نتيجة الجلسة {run:+.2f}", f"Session result {run:+.2f}")
                    await self.close_all(v, "session")
                    continue
            if week <= -r["max_weekly_loss_pct"] and st.get("week_halt") != st["week"]:
                hit = dict(week_halt=st["week"], why_ar="حد الخسارة الأسبوعي", why_en="weekly loss limit")
                body = (f"الخسارة {week:.2f}%", f"Loss {week:.2f}%")
            elif day <= -r["max_daily_loss_pct"] and st.get("day_halt") != st["day"]:
                hit = dict(day_halt=st["day"], why_ar="حد الخسارة اليومي", why_en="daily loss limit")
                body = (f"الخسارة {day:.2f}%", f"Loss {day:.2f}%")
            elif r["session_target"] and gain >= r["session_target"] and st.get("day_halt") != st["day"]:
                hit = dict(day_halt=st["day"], why_ar="تحقق هدف اليوم", why_en="daily target reached")
                body = (f"الربح {gain:.2f}", f"Profit {gain:.2f}")
            if hit:
                self._set_risk(v, **hit)
                self.event("risk", "risk", f"توقف التداول: {hit['why_ar']}", f"Trading stopped: {hit['why_en']}", *body)
                if r["close_on_limit"]:
                    await self.close_all(v, "limit")

    # ======================== execution ========================
    async def execute(self, v: Broker, s: Signal, sid: int | None, lot: float | None = None) -> dict:
        """Sends exactly one order per signal. The intent is stored BEFORE sending, so a crash cannot duplicate it."""
        async with self._order_lock:
            no = await self.gate(v, s)                                            # state may have changed while waiting
            if no:
                self.db.update("signals", sid, status="skipped", note_ar=no["ar"], note_en=no["en"])
                return {"ok": False, **no}
            r, spec, t = self.settings["risk"], await v.spec(s.symbol), v.tick(s.symbol)
            sgn, dist = sign(s.side), abs(s.price - s.sl)
            px = t.ask if sgn > 0 else t.bid
            if sgn * (px - s.price) > 0.35 * dist:
                no = {"ar": "ابتعد السعر كثيرًا عن مستوى الإشارة", "en": "Price moved too far from the signal"}
                self.db.update("signals", sid, status="skipped", note_ar=no["ar"], note_en=no["en"])
                return {"ok": False, **no}
            sl, tp = spec.round_price(px - sgn * dist), spec.round_price(px + sgn * abs(s.tp - s.price))
            acc = await self.account(v, 0)
            uv = await v.unit_value(s.symbol, acc.currency)
            vid = self.vid(v)
            used = self.db.one("SELECT COALESCE(SUM(risk_money),0) x FROM trades WHERE venue=? AND status IN ('open','sending') AND be_done=0", vid)["x"]
            if lot is not None:                                                  # fast style: the user's own lot
                vol, cap = spec.round_volume(lot), self.settings["fast"]["session_loss"]
                lose = vol * (dist + t.spread) * uv
                if lose + used > cap:
                    return {"ok": False, "ar": f"خسارة الصفقات المحتملة ({lose + used:.2f}) تتجاوز أقصى خسارة للجلسة ({cap:g}). صغّر اللوت",
                            "en": f"Possible loss ({lose + used:.2f}) exceeds the session limit ({cap:g}). Use a smaller lot"}
                if vol * px * uv > acc.equity * 200:
                    return {"ok": False, "ar": "اللوت كبير جدًا على رصيد الحساب", "en": "The lot is too large for this balance"}
            room = max(0.0, r["max_total_risk_pct"] - 100 * used / acc.equity) if acc.equity > 0 else 0
            vol = vol if lot is not None else position_size(acc.equity, min(r["risk_pct"], room), px, sl, uv, spec, t.spread, r["max_leverage"],
                                r["max_lot"] if spec.vol_step >= 0.01 and spec.vol_step < 0.1 else 1e9)      # coin markets are not sized in lots
            if vol <= 0:
                need = spec.vol_min * (dist + t.spread) * uv
                no = {"ar": f"رأس المال لا يكفي لأصغر حجم بهذه المخاطرة (يلزم المخاطرة بـ {need:.2f} {acc.currency})",
                      "en": f"Balance too small for the minimum lot at this risk (it would risk {need:.2f} {acc.currency})"}
                self.db.update("signals", sid, status="skipped", note_ar=no["ar"], note_en=no["en"])
                return {"ok": False, **no}
            cid = "HB" + hashlib.sha256(f"{vid}|{s.symbol}|{s.tf}|{s.strategy}|{s.side}|{s.bar_ts}".encode()).hexdigest()[:20]
            if self.db.one("SELECT id FROM trades WHERE client_id=?", cid):
                return {"ok": False, "ar": "نُفذت هذه الإشارة من قبل", "en": "This signal was already executed"}
            tid = self.db.insert("trades", client_id=cid, venue=vid, symbol=s.symbol, tf=s.tf, strategy=s.strategy, side=s.side, status="sending",
                                 init_volume=vol, volume=vol, signal_price=s.price, entry=px, init_sl=sl, sl=sl, tp=tp,
                                 risk_money=round(vol * (dist + t.spread) * uv, 2), strength=s.strength, regime=s.regime,
                                 reasons=json.dumps(s.reasons, ensure_ascii=False), created=time.time())
            self.db.update("signals", sid, status="taken")
            try:
                fill = await v.open(s.symbol, s.side, vol, sl, tp, cid)
            except Unknown as e:
                self.event("warn", "error", f"حالة أمر {s.symbol} غير مؤكدة", f"{s.symbol} order status unknown", "لن يُعاد إرساله، ويجري التحقق من الوسيط", "It will not be resent; checking with the broker")
                return {"ok": False, "ar": e.ar, "en": e.en}
            except BrokerError as e:
                self.db.update("trades", tid, status="rejected", error=e.en)
                self.event("error", "error", f"لم تُفتح صفقة {s.symbol}", f"{s.symbol} order was not opened", e.ar, e.en, trade=tid)
                return {"ok": False, "ar": e.ar, "en": e.en}
            self._opened(tid, fill.position_id, fill.price, fill.volume)
            return {"ok": True, "trade": tid}

    def _opened(self, tid, pos_id, price, volume):
        self.db.update("trades", tid, status="open", broker_id=pos_id, entry=price, volume=volume, init_volume=volume, open_ts=time.time())
        t = self.db.one("SELECT * FROM trades WHERE id=?", tid)
        self._acc.clear()
        # Fast trades can come every few seconds: they are listed in the app but do not ring the phone.
        self.event("info", "order" if t["strategy"] == "fast" else "open", f"فُتحت صفقة {SIDE_AR[t['side']]} {t['symbol']}", f"Opened {t['side'].upper()} {t['symbol']}",
                   f"الحجم {volume:g} · السعر {price:g} · الوقف {t['sl']:g} · الهدف {t['tp']:g}",
                   f"Size {volume:g} · price {price:g} · SL {t['sl']:g} · TP {t['tp']:g}", trade=tid)

    async def _reconcile(self, v: Broker):
        """The broker is the source of truth: detects stop/target hits, lost replies and missing stops."""
        vid, now = self.vid(v), time.time()
        rows = self.db.all("SELECT * FROM trades WHERE venue=? AND status IN ('open','sending')", vid)
        if not rows:
            return
        pos = await v.positions()
        by_id = {p.id: p for p in pos}
        for t in rows:
            if t["status"] == "sending":
                if now - t["created"] < 20 or self._order_lock.locked():
                    continue
                known = {x["broker_id"] for x in rows}
                p = next((p for p in pos if p.client_id == t["client_id"]), None) or next(
                    (p for p in pos if not p.client_id and p.id not in known and p.symbol == t["symbol"] and p.side == t["side"]
                     and abs(p.volume - t["init_volume"]) < 1e-9 and p.open_ts >= t["created"] - 10), None)
                if p:
                    self._opened(t["id"], p.id, p.open_price, p.volume)
                elif now - t["created"] > 90:
                    self.db.update("trades", t["id"], status="rejected", error="not found at broker")
                    self.event("warn", "order", f"تأكد أن أمر {t['symbol']} لم يُنفذ", f"{t['symbol']} order was confirmed as not executed")
                continue
            p = by_id.get(t["broker_id"])
            if p is None:
                self._missing[t["id"]] = self._missing.get(t["id"], 0) + 1
                if v is self.paper or self._missing[t["id"]] >= 2:
                    await self._closed(v, t)
                continue
            self._missing.pop(t["id"], None)
            if abs(p.volume - t["volume"]) > 1e-9:
                self.db.update("trades", t["id"], volume=p.volume)
            if p.sl is None and now - (t["open_ts"] or now) > 5:                    # never leave a trade without a stop
                try:
                    await v.modify(p.id, t["sl"], t["tp"])
                except Unknown:
                    pass
                except BrokerError as e:
                    self.event("error", "error", f"صفقة {t['symbol']} بلا وقف خسارة، جارٍ إغلاقها", f"{t['symbol']} has no stop loss, closing it", e.ar, e.en)
                    await self.close_trade(v, t, "no_stop")

    async def _closed(self, v: Broker, t: dict):
        info = await v.closed_info(t["broker_id"])
        late = self._missing.get(t["id"], 0)
        if info is None and late < 120:                                           # broker history can lag
            return
        self._missing.pop(t["id"], None)
        pnl, px = (info.pnl, info.price) if info else (None, None)
        reason = t["exit_reason"] or (info.reason if info else "") or "broker"
        if px and not t["exit_reason"]:
            tol = abs(t["entry"] - t["init_sl"]) * 0.15
            if reason in ("sl", "broker") and abs(px - t["sl"]) <= tol:
                reason = "sl" if t["sl"] == t["init_sl"] else "trail"
            elif reason == "broker" and abs(px - t["tp"]) <= tol:
                reason = "tp"
        r = round(pnl / t["risk_money"], 2) if pnl is not None and t["risk_money"] else None
        self.db.update("trades", t["id"], status="closed", exit=px, pnl=pnl, r=r, commission=info.commission if info else 0,
                       swap=info.swap if info else 0, exit_reason=reason, close_ts=(info.ts if info and info.ts else time.time()), volume=0)
        self._acc.clear()
        money = "غير معروفة، راجع الوسيط" if pnl is None else f"{pnl:+.2f}"
        self.event("info" if (pnl or 0) >= 0 else "loss", "order" if t["strategy"] == "fast" else "close", f"أُغلقت صفقة {t['symbol']}: {money}", f"Closed {t['symbol']}: {'unknown, check broker' if pnl is None else money}",
                   EXIT_AR.get(reason, reason), reason, trade=t["id"], pnl=pnl)
        if t["strategy"] == "fast":
            return                                                                # bounded by the session and daily limits
        rk = self.settings["risk"]
        last = self.db.all("SELECT pnl FROM trades WHERE venue=? AND status='closed' ORDER BY close_ts DESC LIMIT ?", self.vid(v), rk["max_consecutive_losses"])
        if len(last) == rk["max_consecutive_losses"] and all((x["pnl"] or 0) < 0 for x in last) and rk["cooldown_minutes"]:
            self._set_risk(v, cool_until=time.time() + rk["cooldown_minutes"] * 60)
            self.event("risk", "risk", "استراحة بعد خسائر متتالية", "Cooling down after consecutive losses",
                       f"{rk['max_consecutive_losses']} خسائر، توقف {rk['cooldown_minutes']} دقيقة", f"{rk['max_consecutive_losses']} losses, paused {rk['cooldown_minutes']} min")

    async def _manage(self, v: Broker, sym: str, f):
        """Break-even, partial close and trailing stop, decided on candle close exactly like the backtest."""
        spec = await v.spec(sym)
        tf, sec = self.settings["timeframe"], TF_SECONDS[self.settings["timeframe"]]
        for t in self.db.all("SELECT * FROM trades WHERE venue=? AND symbol=? AND status='open' AND strategy!='fast'", self.vid(v), sym):
            tick = v.tick(sym)
            if not tick or time.time() - tick.ts > 60:
                continue
            px = tick.bid if t["side"] == "buy" else tick.ask
            last = day_key(time.time() + 5) != day_key(time.time() + sec)
            if self.settings["risk"]["intraday_close"] and last:
                await self.close_trade(v, t, "day_end")
                continue
            st = PosState(t["side"], t["entry"], t["sl"], t["tp"], t["init_sl"], t["volume"], t["init_volume"], bool(t["be_done"]), bool(t["partial_done"]))
            for kind, val in manage(st, px, float(f.atr[-1]), self.settings["manage"], spec):
                try:
                    if kind == "partial":
                        self.db.update("trades", t["id"], partial_done=1)          # marked first: never repeated
                        await v.close(t["broker_id"], val, f"{t['client_id'][:22]}-p")
                        self.event("info", "order", f"إغلاق جزئي {sym}", f"Partial close {sym}", f"الحجم {val:g}", f"Size {val:g}", trade=t["id"])
                    else:
                        await v.modify(t["broker_id"], val, t["tp"])
                        safe = sign(t["side"]) * (val - t["entry"]) >= 0
                        self.db.update("trades", t["id"], sl=val, be_done=int(safe))
                        self.event("info", "order", f"نقل وقف {sym} إلى {val:g}", f"{sym} stop moved to {val:g}", trade=t["id"])
                except BrokerError as e:
                    self.event("warn", "error", f"تعذر تعديل صفقة {sym}", f"Could not update {sym}", e.ar, e.en, trade=t["id"])

    async def close_trade(self, v: Broker, t: dict, reason: str) -> dict:
        self.db.update("trades", t["id"], exit_reason=reason)
        try:
            await v.close(t["broker_id"], None, f"{t['client_id'][:20]}-c{int(time.time()) % 1000}")
        except BrokerError as e:
            if not isinstance(e, Unknown):
                self.db.update("trades", t["id"], exit_reason=None)
            self.event("error", "error", f"تعذر إغلاق {t['symbol']}", f"Could not close {t['symbol']}", e.ar, e.en, trade=t["id"])
            return {"ok": False, "ar": e.ar, "en": e.en}
        if v is self.paper:
            await self._reconcile(v)
        return {"ok": True}

    async def close_all(self, v: Broker, reason: str, everything=False) -> dict:
        """Bot trades only, unless the user explicitly chose every position on the account."""
        failed = 0
        for t in self.db.all("SELECT * FROM trades WHERE venue=? AND status='open'", self.vid(v)):
            failed += not (await self.close_trade(v, t, reason))["ok"]
        if everything and v is not self.paper:
            mine = {t["broker_id"] for t in self.db.all("SELECT broker_id FROM trades WHERE venue=?", self.vid(v))}
            try:
                rest = await v.positions()
            except BrokerError as e:
                rest, failed = [], failed + 1
                self.event("error", "error", "تعذر قراءة صفقات الحساب", "Could not read account positions", e.ar, e.en)
            for p in rest:
                if p.id not in mine:
                    try:
                        await v.close(p.id, None, f"HBE{p.id[-12:]}{int(time.time()) % 1000}")
                    except BrokerError as e:
                        failed += 1
                        self.event("error", "error", f"تعذر إغلاق {p.symbol}", f"Could not close {p.symbol}", e.ar, e.en)
        return {"ok": failed == 0, "failed": failed}

    # ======================== user actions ========================
    def set_running(self, on: bool):
        self.running = on
        self.db.set("running", on)
        if on:
            self._last_bar.clear()
            k = self._acc.get(self.vid(self.venue)) if self.venue else None
            if self.venue:
                self._set_risk(self.venue, session_equity=k[1].equity if k else None, session_ts=time.time())
            self.event("info", "bot", "تم تشغيل البوت", "Bot started", "تداول تجريبي" if not self.live else "تداول على حسابك", "Paper trading" if not self.live else "Trading your account")
        else:
            self.event("warn", "bot", "تم إيقاف البوت", "Bot stopped", "لن تُفتح صفقات جديدة", "No new trades will be opened")

    async def emergency(self, close: str) -> dict:
        v = self.venue
        self.set_running(False)
        self.db.run("UPDATE signals SET status='expired' WHERE status='pending'")
        res = {"ok": True, "failed": 0}
        if v:
            self._set_risk(v, emergency=True)
            if close != "none":
                async with self._order_lock:
                    res = await self.close_all(v, "emergency", everything=close == "all")
        self.event("risk", "risk", "تم تفعيل زر الطوارئ", "Emergency stop activated",
                   "تعذر إغلاق بعض الصفقات، أغلقها من تطبيق الوسيط" if not res["ok"] else "", "Some trades could not be closed, use the broker app" if not res["ok"] else "")
        return res

    async def approve(self, sid: int) -> dict:
        s = self.db.one("SELECT * FROM signals WHERE id=?", sid)
        v = self.venue
        if not s or s["status"] != "pending" or s["expires"] < time.time() or s["venue"] != self.venue_id or not v:
            return {"ok": False, "ar": "انتهت صلاحية الإشارة", "en": "This signal has expired"}
        self.db.update("signals", sid, status="taken")                             # blocks a double tap
        sig = Signal(s["symbol"], s["tf"], s["strategy"], s["side"], s["strength"], s["price"], s["sl"], s["tp"], s["atr"], s["bar_ts"], json.loads(s["reasons"]), s["regime"])
        return await self.execute(v, sig, sid)

    # ======================== background jobs ========================
    async def _slow(self):
        if self.settings["risk"]["news_filter"]:
            await self.news.refresh()
            if not self.news.ok:
                self.warn_once("news", "error", "تقويم الأخبار غير متاح", "News calendar unavailable", "فلتر الأخبار لا يعمل حاليًا", "The news filter is not working right now", 12 * 3600)
        v = self.venue
        if v and v.connected:
            a = await self.account(v)
            self.db.insert("equity", ts=time.time(), venue=self.vid(v), balance=a.balance, equity=a.equity)
            self._propose(v)
        if int(time.time() // 60) % 360 == 0:
            self.db.prune()

    def _propose(self, v):
        ts = self.db.all("SELECT * FROM trades WHERE venue=? AND status='closed' ORDER BY close_ts DESC LIMIT 500", self.vid(v))
        for p in analyst.proposals(analyst.strategy_stats(ts), self.settings, ts):
            if not self.db.one("SELECT id FROM proposals WHERE key=? AND (status='open' OR ts>?)", p["key"], time.time() - 7 * 86400):
                self.db.insert("proposals", ts=time.time(), key=p["key"], strategy=p["strategy"], ar=p["ar"], en=p["en"], patch=json.dumps(p["patch"]))
                self.event("info", "proposal", "اقتراح جديد من وحدة التحليل", "New suggestion", p["ar"], p["en"])

    @staticmethod
    async def _worker(b, args) -> dict:
        with tempfile.TemporaryDirectory() as d:
            job, out = Path(d) / "job.npz", Path(d) / "out.json"
            np.savez(job, t=b.t, o=b.o, h=b.h, l=b.l, c=b.c, v=b.v, args=json.dumps(args))
            proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "haitham_bot.btworker", str(job), str(out))
            try:
                await asyncio.wait_for(proc.wait(), 900)
            except BaseException:
                if proc.returncode is None:
                    proc.kill()
                raise
            return json.loads(out.read_text()) if out.exists() else {"error": "worker failed"}

    async def _fast_test(self, bid: int, symbol: str, days: int = 3):
        """Fast style on the last days of REAL one-second prices, with the spread and lot from the settings."""
        cfg, rule, feed = self.settings["fast"], self.fast_rule(), self.feed
        fam = "BTCUSD" if "BTC" in symbol.upper() else "XAUUSD" if any(x in symbol.upper() for x in ("XAU", "GOLD", "PAXG")) else symbol
        b = await feed.seconds(fam, days * 86400)
        if len(b) < 20000:
            raise BrokerError("Not enough one-second data", "بيانات الثواني غير كافية")
        live = self.broker.tick(symbol) if self.broker else None
        spread = live.spread if live else feed.spread_of(fam)
        uv = (await feed.spec(fam)).contract_size
        px, lot = float(b.c[-1]), cfg["lot"]
        tgt, stp = px * cfg["target_pct"] / 100, px * cfg["stop_pct"] / 100

        def work():
            sig = fast.signals(b.c, cfg["window_s"], cfg["power"], cfg["follow"])
            return fast.simulate(b.o, b.h, b.l, b.c, sig, spread, tgt, stp, cfg["hold_s"], cfg["gap_s"], cfg["max_positions"], 0.05 * spread)
        res = await asyncio.to_thread(work)
        cut = len(b) * 0.6
        early, late = fast.summary(res[res[:, 0] < cut], lot * uv), fast.summary(res[res[:, 0] >= cut], lot * uv)
        luck = luck_probability(res[:, 3].tolist()) if len(res) >= 30 else None
        checks = [("trades", len(res) >= 100, "عدد صفقات كافٍ (100+)", "Enough trades (100+)", len(res)),
                  ("early", early["net"] > 0, "رابح في أول 60% من الفترة", "Profitable in the first 60%", early["net"]),
                  ("late", late["net"] > 0, "رابح في آخر 40% من الفترة", "Profitable in the last 40%", late["net"]),
                  ("pf", (late["profit_factor"] or 0) >= 1.1, "عامل الربح 1.1 أو أكثر في آخر الفترة", "Profit factor >= 1.1 in the last part", late["profit_factor"]),
                  ("luck", luck is not None and luck <= 0.05, "احتمال الصدفة 5% أو أقل", "Chance of luck <= 5%", luck)]
        money = np.cumsum(res[:, 3]) * lot * uv if len(res) else np.zeros(1)
        out = {"kind": "fast", "strategy": "fast", "timeframe": "S1", "symbol": symbol, "bars": len(b), "from": int(b.t[0]), "to": int(b.t[-1]),
               "lot": lot, "spread": spread, "target": tgt, "stop": stp, "target_money": tgt * lot * uv, "stop_money": stp * lot * uv, "all": fast.summary(res, lot * uv),
               "early": early, "late": late, "params": rule, "equity": [round(float(x), 2) for x in money[::max(1, len(money) // 300)]],
               "token": fam == "XAUUSD", "verdict": {"passed": all(c[1] for c in checks), "checks": [dict(id=i, ok=bool(o), ar=ar, en=en, value=x) for i, o, ar, en, x in checks]}}
        self.db.update("backtests", bid, status="done", passed=int(out["verdict"]["passed"]), result=json.dumps(out, ensure_ascii=False), params=json.dumps(rule), symbol=fam)

    async def run_backtest(self, bid: int, symbol: str, tf: str, strategy: str, bars_n: int, use_broker: bool):
        src: object = self.broker if use_broker else self.feed
        try:
            if src is None:
                raise BrokerError("Connect a trading account first", "اربط حساب التداول أولًا")
            if strategy == "fast":
                return await self._fast_test(bid, symbol)
            spec, params = await src.spec(symbol), self.settings["strategies"][strategy]["params"]
            b = await src.bars(symbol, tf, bars_n)
            try:
                uv = await src.unit_value(symbol, getattr(src, "currency", "USD"))
            except BrokerError:
                uv = spec.contract_size
            t = src.tick(symbol)
            px = float(b.c[-1]) if len(b) else 0
            own = self.feed.spread_of(symbol) if src is self.feed and hasattr(self.feed, "spread_of") else 0
            spread = own or max(t.spread if t else 0, px * 0.0001)                  # at least 1 basis point
            lots = spec.vol_step >= 0.01 and spec.vol_step < 0.1
            args = dict(tf=tf, strategy=strategy, params=params, spec=dataclasses.asdict(spec), spread=spread,
                        slip=self.settings["paper"]["slippage_pct"], risk={**self.settings["risk"], **({} if lots else {"max_lot": 1e9})}, manage=self.settings["manage"],
                        balance=self.settings["paper"]["start_balance"], uv=uv)
            if os.environ.get("HB_EMBEDDED"):                # inside the phone app there are no helper processes
                try:
                    res = {"ok": await asyncio.to_thread(full_test, b, tf, strategy, params, spec, spread, args["slip"], args["risk"], args["manage"], args["balance"], uv)}
                except ValueError as e:
                    res = {"error": str(e)}
            else:
                res = await self._worker(b, args)
            if "error" in res:
                msg = (f"Only {len(b)} candles available", f"المتاح {len(b)} شمعة فقط، اختر إطارًا أصغر") if res["error"] == "not_enough_data" else (res["error"], res["error"])
                raise BrokerError(*msg)
            r = res["ok"]
            r["tests_on_symbol"] = self.db.one("SELECT COUNT(*) n FROM backtests WHERE symbol=? AND ts>?", symbol, time.time() - 30 * 86400)["n"]
            self.db.update("backtests", bid, status="done", passed=int(r["verdict"]["passed"]), result=json.dumps(r, ensure_ascii=False), params=json.dumps(params))
            new = r["walk_forward"]["last_params"]
            if new and new != params and r["walk_forward"]["expectancy_r"] > 0 and not r["verdict"]["passed"]:
                key = f"params:{strategy}:{symbol}:{json.dumps(new, sort_keys=True)}"
                if not self.db.one("SELECT id FROM proposals WHERE key=?", key):
                    txt = "، ".join(f"{k}={v}" for k, v in new.items())
                    self.db.insert("proposals", ts=time.time(), key=key, strategy=strategy, patch=json.dumps({"strategies": {strategy: {"params": new}}}),
                                   ar=f"تجربة إعدادات {symbol}: {txt}. أعد الاختبار بعد الموافقة", en=f"Try {symbol} settings: {txt}. Re-test after approving")
        except asyncio.CancelledError:
            raise
        except BrokerError as e:
            self.db.update("backtests", bid, status="error", error=json.dumps({"ar": e.ar, "en": e.en}, ensure_ascii=False))
        except Exception as e:  # noqa: BLE001
            log.exception("backtest")
            self.db.update("backtests", bid, status="error", error=json.dumps({"ar": f"فشل الاختبار: {type(e).__name__}", "en": f"Backtest failed: {type(e).__name__}"}))

    # ======================== state for the app ========================
    async def state(self) -> dict:
        v, now = self.venue, time.time()
        vid = self.vid(v) if v else self.venue_id
        out = {"ts": now, "running": self.running, "mode": self.settings["mode"], "timeframe": self.settings["timeframe"], "venue": vid,
               "uptime": int(now - self.started), "style": self.settings["style"], "engine_ok": now - self.last_step < 30,
               "broker": {"state": "disconnected" if self.broker_state == "connected" and self.broker and not self.broker.connected else self.broker_state,
                          "error": self.broker_error, "name": self.broker.name if self.broker else "", "demo": self.broker.is_demo if self.broker else None,
                          "account": self.broker.account_id if self.broker else "", "label": (self.vault.get("broker") or {}).get("label", "")},
               "feed_ok": bool(v and v.connected), "halt": self.halt(v) if v else None,
               "news": {"ok": self.news.ok, "next": self.news.upcoming()}, "account": None, "open": [], "prices": {}}
        if v:
            for s in self.symbols:
                t = v.tick(s)
                if t:
                    out["prices"][s] = {"bid": t.bid, "ask": t.ask, "ts": t.ts}
        rows = self.db.all("SELECT * FROM trades WHERE venue=? AND status IN ('open','sending') ORDER BY id DESC", vid)
        if v and v.connected:
            try:
                a = await self.account(v)
                live = {p.id: p for p in await v.positions()} if rows else {}
                st = self._risk_state(v)
                out["account"] = {"balance": a.balance, "equity": a.equity, "currency": a.currency, "floating": a.equity - a.balance,
                                  "day_pnl": a.equity - st.get("day_equity", a.equity), "week_pnl": a.equity - st.get("week_equity", a.equity)}
                if st.get("session_equity"):
                    out["session"] = {"pnl": a.equity - st["session_equity"], "since": st.get("session_ts")}
                for t in rows:
                    p = live.get(t["broker_id"])
                    t["profit"] = p.profit if p else None
            except BrokerError as e:
                out["feed_ok"], out["account_error"] = False, {"ar": e.ar, "en": e.en}
        for t in rows:
            t["reasons"] = json.loads(t["reasons"] or "[]")
        out["open"] = rows
        if self.is_fast:
            out["fast"] = [{"symbol": x, **self.fast_note.get(x, {"ar": "يبدأ", "en": "Starting"})} for x in self.symbols]
        out["stats"] = self.stats(vid)
        out["market"] = [m for s, m in self.market.items() if s in self.symbols and m["tf"] == self.settings["timeframe"]]
        out["pending"] = self.db.one("SELECT COUNT(*) n FROM signals WHERE status='pending' AND venue=?", self.venue_id)["n"]
        return out

    def stats(self, vid: str) -> dict:
        ts = self.db.all("SELECT strategy,pnl,r FROM trades WHERE venue=? AND status='closed'", vid)
        pnl = np.array([t["pnl"] or 0 for t in ts])
        eq = np.array([e["equity"] for e in self.db.all("SELECT equity FROM equity WHERE venue=? ORDER BY ts", vid)])
        dd = float((1 - eq / np.maximum.accumulate(eq)).max() * 100) if len(eq) and eq.min() > 0 else 0.0
        loss = -pnl[pnl < 0].sum() if len(pnl) else 0
        return {"trades": len(ts), "wins": int((pnl > 0).sum()), "realized": round(float(pnl.sum()), 2) if len(pnl) else 0.0,
                "win_rate": round(float((pnl > 0).mean() * 100), 1) if len(pnl) else None, "max_drawdown": round(dd, 2),
                "profit_factor": round(float(pnl[pnl > 0].sum() / loss), 2) if loss > 0 else None, "by_strategy": analyst.strategy_stats(ts)}
