"""Paper account: real live prices, simulated money. Positions survive restarts."""
from __future__ import annotations

import time
import uuid

from ..db import DB
from ..models import Account, BrokerPosition, ClosedInfo, Fill
from ..risk import sign
from .base import Broker, Feed, Rejected


class PaperBroker(Broker):
    name = "paper"
    is_demo = True
    account_id = "paper"

    def __init__(self, feed: Feed, db: DB, settings):
        super().__init__()
        self.feed, self.db, self._settings = feed, db, settings
        st = db.get("paper_state") or {"balance": settings()["paper"]["start_balance"], "pos": {}, "closed": {}}
        self.balance, self.pos, self.closed = st["balance"], st["pos"], st["closed"]

    def _save(self):
        for k in list(self.closed)[:-200]:
            del self.closed[k]
        self.db.set("paper_state", {"balance": self.balance, "pos": self.pos, "closed": self.closed})

    def reset(self, balance: float):
        self.balance, self.pos, self.closed = balance, {}, {}
        self._save()

    # -- market data is delegated -------------------------------------------------------------
    @property
    def connected(self):
        return self.feed.connected

    @connected.setter
    def connected(self, v):
        pass

    def tick(self, symbol):
        return self.feed.tick(symbol)

    async def instruments(self):
        return await self.feed.instruments()

    async def spec(self, symbol):
        return await self.feed.spec(symbol)

    async def bars(self, symbol, tf, limit):
        return await self.feed.bars(symbol, tf, limit)

    async def subscribe(self, symbols):
        await self.feed.subscribe(symbols)

    async def unit_value(self, symbol, currency):
        return await self.feed.unit_value(symbol, currency)

    # -- execution -----------------------------------------------------------------------------
    def _slip(self, px):
        return px * self._settings()["paper"]["slippage_pct"] / 100

    def _exit_px(self, p):
        t = self.tick(p["symbol"])
        return None if not t else (t.bid if p["side"] == "buy" else t.ask)

    def _float(self, p):
        px = self._exit_px(p)
        return 0.0 if px is None else sign(p["side"]) * (px - p["open"]) * p["vol"] * p["uv"]

    async def account(self):
        return Account(self.balance, self.balance + sum(map(self._float, self.pos.values())), "USD")

    async def positions(self):
        return [BrokerPosition(i, p["symbol"], p["side"], p["vol"], p["open"], p["sl"], p["tp"], self._float(p), p["cid"], p["ts"])
                for i, p in self.pos.items()]

    async def open(self, symbol, side, volume, sl, tp, client_id):
        for i, p in self.pos.items():
            if p["cid"] == client_id:               # same order sent twice -> same position
                return Fill(i, p["open"], p["vol"])
        t = self.tick(symbol)
        if not t or time.time() - t.ts > 30:
            raise Rejected("No fresh price", "لا يوجد سعر حديث")
        px = t.ask + self._slip(t.ask) if side == "buy" else t.bid - self._slip(t.bid)
        s, uv = await self.spec(symbol), await self.unit_value(symbol, "USD")
        fee = volume * (s.commission_per_lot + s.commission_pct * px * uv)
        pid = uuid.uuid4().hex[:10]
        self.balance -= fee
        self.pos[pid] = dict(symbol=symbol, side=side, vol=volume, open=px, sl=sl, tp=tp, cid=client_id, ts=time.time(),
                             seen=time.time(), uv=uv, fee=fee, pnl=0.0, cl=s.commission_per_lot, cp=s.commission_pct)
        self._save()
        return Fill(pid, px, volume)

    async def modify(self, pos_id, sl, tp):
        if pos_id not in self.pos:
            raise Rejected("Position not found", "الصفقة غير موجودة")
        self.pos[pos_id].update(sl=sl, tp=tp)
        self._save()

    def _close(self, pid, px, vol, reason, ts):
        p = self.pos[pid]
        vol = min(vol or p["vol"], p["vol"])
        fee = vol * (p["cl"] + p["cp"] * px * p["uv"])
        gross = sign(p["side"]) * (px - p["open"]) * vol * p["uv"]
        self.balance += gross - fee
        p["pnl"] += gross
        p["fee"] += fee
        p["vol"] = round(p["vol"] - vol, 8)
        if p["vol"] < 1e-9:
            self.closed[pid] = dict(price=px, pnl=p["pnl"] - p["fee"], commission=p["fee"], swap=0, reason=reason, ts=ts)
            del self.pos[pid]
        self._save()

    async def close(self, pos_id, volume, client_id):
        if pos_id not in self.pos:
            raise Rejected("Position not found", "الصفقة غير موجودة")
        p = self.pos[pos_id]
        px = self._exit_px(p)
        if px is None or time.time() - self.tick(p["symbol"]).ts > 60:
            raise Rejected("No fresh price", "لا يوجد سعر حديث")
        self._close(pos_id, px - sign(p["side"]) * self._slip(px), volume, "manual", time.time())

    async def closed_info(self, pos_id):
        c = self.closed.get(pos_id)
        return ClosedInfo(**c) if c else None

    def check_exits(self):
        """Stops and targets against the live quote. Called every engine step."""
        for pid in list(self.pos):
            p, t = self.pos[pid], self.tick(self.pos[pid]["symbol"])
            if not t or t.ts <= p["seen"]:
                continue
            p["seen"] = t.ts
            sgn, px = sign(p["side"]), self._exit_px(p)
            if sgn * (px - p["sl"]) <= 0:
                self._close(pid, px - sgn * self._slip(px), None, "sl", t.ts)
            elif p["tp"] and sgn * (px - p["tp"]) >= 0:
                self._close(pid, p["tp"], None, "tp", t.ts)

    async def catch_up(self):
        """After downtime: replay missed 1-minute candles so stops hit while offline are honoured."""
        for pid in list(self.pos):
            p = self.pos[pid]
            missed = int((time.time() - p["seen"]) / 60)
            if missed < 2:
                continue
            tf, per = ("M1", 60) if missed < 1400 else ("M15", 900)
            b = await self.bars(p["symbol"], tf, min(missed * 60 // per + 2, 3000))
            sgn = sign(p["side"])
            for i in range(len(b)):
                if b.t[i] < p["seen"]:
                    continue
                o, h, l, ts = float(b.o[i]), float(b.h[i]), float(b.l[i]), float(b.t[i])
                worst, best = (l, h) if sgn > 0 else (h, l)
                if sgn * (worst - p["sl"]) <= 0:
                    px = min(o, p["sl"]) if sgn > 0 else max(o, p["sl"])
                    self._close(pid, px - sgn * self._slip(px), None, "sl", ts)
                    break
                if p["tp"] and sgn * (best - p["tp"]) >= 0:
                    self._close(pid, p["tp"], None, "tp", ts)
                    break
            else:
                p["seen"] = time.time() - 60
                self._save()
