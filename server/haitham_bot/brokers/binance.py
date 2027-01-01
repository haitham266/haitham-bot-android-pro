"""Binance PUBLIC market data (no key, no account). Used for paper trading and backtests only."""
from __future__ import annotations

import asyncio
import json
import logging
import time

import httpx
import websockets

from ..models import Bars, Spec, TF_SECONDS, Tick
from .base import BrokerError, Feed

log = logging.getLogger("binance")
SPOT, FUT = "https://data-api.binance.vision/api/v3", "https://fapi.binance.com/fapi/v1"
WS_SPOT = "wss://data-stream.binance.vision/stream?streams="
WS_FUT = "wss://fstream.binance.com/public/stream?streams="
# symbol: (name, category, futures?, commission per side, volume step, digits)
CATALOG = {
    "BTCUSDT": ("Bitcoin", "crypto", False, 0.001, 0.00001, 2),
    "ETHUSDT": ("Ethereum", "crypto", False, 0.001, 0.0001, 2),
    "SOLUSDT": ("Solana", "crypto", False, 0.001, 0.001, 2),
    "BNBUSDT": ("BNB", "crypto", False, 0.001, 0.001, 2),
    "XRPUSDT": ("XRP", "crypto", False, 0.001, 0.1, 4),
    "PAXGUSDT": ("Gold token (PAXG)", "metals", False, 0.001, 0.0001, 2),
    "XAUUSDT": ("Gold futures", "metals", True, 0.0005, 0.001, 2),
    "XAGUSDT": ("Silver futures", "metals", True, 0.0005, 0.001, 3),
}
IV = {"M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m", "H1": "1h", "H4": "4h", "D1": "1d"}


class BinanceFeed(Feed):
    name = "binance"

    def __init__(self, client: httpx.AsyncClient | None = None):
        super().__init__()
        self.http = client or httpx.AsyncClient(timeout=15)
        self._symbols: list[str] = []
        self._tasks: list[asyncio.Task] = []
        self._poller: asyncio.Task | None = None

    async def _get(self, url: str, **params):
        try:
            r = await self.http.get(url, params=params)
        except httpx.HTTPError as e:
            self.last_error = f"network: {type(e).__name__}"
            raise BrokerError("Cannot reach the price server", "تعذر الاتصال بخادم الأسعار") from e
        if r.status_code == 451:
            raise BrokerError("Binance futures prices are not served in your server's region",
                              "أسعار عقود Binance غير متاحة في منطقة السيرفر. استخدم PAXGUSDT للذهب")
        if r.status_code != 200:
            raise BrokerError(f"Price server error {r.status_code}", f"خطأ من خادم الأسعار {r.status_code}")
        return r.json()

    async def instruments(self):
        return [dict(symbol=s, name=v[0], category=v[1]) for s, v in CATALOG.items()]

    async def spec(self, symbol):
        if symbol not in CATALOG:
            raise BrokerError(f"Unknown instrument {symbol}", f"أصل غير معروف {symbol}")
        n, cat, _, fee, step, digits = CATALOG[symbol]
        return Spec(symbol, n, cat, 1.0, step, step, 1e6, digits, "USDT", commission_pct=fee)

    async def bars(self, symbol, tf, limit):
        await self.spec(symbol)
        base = FUT if CATALOG[symbol][2] else SPOT
        sec, rows, end = TF_SECONDS[tf], [], None
        while len(rows) < limit + 1:
            q = dict(symbol=symbol, interval=IV[tf], limit=min(1000, limit + 1 - len(rows)))
            if end:
                q["endTime"] = end
            chunk = await self._get(f"{base}/klines", **q)
            if not chunk:
                break
            rows = chunk + rows
            end = chunk[0][0] - 1
            if len(chunk) < q["limit"]:
                break
        now = time.time()
        return Bars.from_rows((k[0] // 1000, *k[1:6]) for k in rows if k[0] / 1000 + sec <= now).tail(limit)

    async def subscribe(self, symbols):
        symbols = [s for s in symbols if s in CATALOG]
        if symbols == self._symbols and self._tasks and not any(t.done() for t in self._tasks):
            return
        await self.stop()
        self._symbols = symbols
        for fut, url in ((False, WS_SPOT), (True, WS_FUT)):
            group = [s for s in symbols if CATALOG[s][2] == fut]
            if group:
                self._tasks.append(asyncio.create_task(self._stream(url, group)))
        self._tasks.append(asyncio.create_task(self._fallback()))

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        self._tasks = []
        self._symbols = []
        self.connected = False

    def _on_tick(self, sym, bid, ask):
        if bid > 0 and ask >= bid:
            self.ticks[sym] = Tick(sym, bid, ask, time.time())
            self.connected = True

    async def _stream(self, url, symbols):
        delay = 1
        while True:
            try:
                async with websockets.connect(url + "/".join(f"{s.lower()}@bookTicker" for s in symbols),
                                              ping_interval=20, ping_timeout=20, max_queue=64) as ws:
                    async for raw in ws:
                        delay = 1
                        d = json.loads(raw).get("data", {})
                        if d.get("s") in CATALOG:
                            self._on_tick(d["s"], float(d["b"]), float(d["a"]))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - reconnect on anything
                self.last_error = f"stream: {type(e).__name__}"
                log.warning("stream lost (%s), retry in %ss", e, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def _fallback(self):
        """REST quotes while the stream is silent, and the source of truth for ``connected``."""
        while True:
            await asyncio.sleep(5)
            now = time.time()
            for s in self._symbols:
                t = self.ticks.get(s)
                if t and now - t.ts < 10:
                    continue
                try:
                    d = await self._get(f"{FUT if CATALOG[s][2] else SPOT}/ticker/bookTicker", symbol=s)
                    self._on_tick(s, float(d["bidPrice"]), float(d["askPrice"]))
                except BrokerError as e:
                    self.last_error = e.en
            self.connected = any(time.time() - t.ts < 30 for s, t in self.ticks.items() if s in self._symbols)
