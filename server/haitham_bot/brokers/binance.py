"""Binance PUBLIC market data (no key, no account). Used for paper trading and backtests only."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass

import httpx
import websockets

from ..models import Bars, Spec, TF_SECONDS, Tick
from .base import BrokerError, Feed

log = logging.getLogger("binance")
SPOT, FUT = "https://data-api.binance.vision/api/v3", "https://fapi.binance.com/fapi/v1"
WS_SPOT = "wss://data-stream.binance.vision/stream?streams="
WS_FUT = "wss://fstream.binance.com/public/stream?streams="


@dataclass(frozen=True)
class Item:
    name: str
    category: str
    source: str              # the Binance market the price comes from
    futures: bool = False
    fee: float = 0.0         # per side, fraction of notional
    step: float = 0.01
    digits: int = 2
    contract: float = 1.0
    spread: float = 0.0      # broker-like spread added to the real mid price (0 = use the market's own quote)


# The first group behaves like a CFD broker account (lots, typical broker spread). The second is the raw coin market.
CATALOG = {
    "BTCUSD": Item("Bitcoin", "crypto", "BTCUSDT", spread=18.0),
    "XAUUSD": Item("Gold", "metals", "XAUUSDT", True, contract=100, spread=0.25),
    "ETHUSD": Item("Ethereum", "crypto", "ETHUSDT", spread=1.5),
    "XAGUSD": Item("Silver", "metals", "XAGUSDT", True, contract=5000, digits=3, spread=0.03),
    "BTCUSDT": Item("Bitcoin spot", "crypto", "BTCUSDT", fee=0.001, step=0.00001),
    "ETHUSDT": Item("Ethereum spot", "crypto", "ETHUSDT", fee=0.001, step=0.0001),
    "SOLUSDT": Item("Solana spot", "crypto", "SOLUSDT", fee=0.001, step=0.001),
    "BNBUSDT": Item("BNB spot", "crypto", "BNBUSDT", fee=0.001, step=0.001),
    "XRPUSDT": Item("XRP spot", "crypto", "XRPUSDT", fee=0.001, step=0.1, digits=4),
    "PAXGUSDT": Item("Gold token (PAXG)", "metals", "PAXGUSDT", fee=0.001, step=0.0001),
}
# Where futures are not served (some regions) gold falls back to the PAXG token, which tracks one ounce.
FALLBACK = {"XAUUSDT": "PAXGUSDT"}
IV = {"M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m", "H1": "1h", "H4": "4h", "D1": "1d"}


class BinanceFeed(Feed):
    name = "binance"

    def __init__(self, client: httpx.AsyncClient | None = None):
        super().__init__()
        self.http = client or httpx.AsyncClient(timeout=15)
        self._symbols: list[str] = []
        self._tasks: list[asyncio.Task] = []
        self.spreads: dict[str, float] = {}          # user overrides per symbol
        self._no_futures = False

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

    def _source(self, symbol) -> tuple[str, bool]:
        """(market, is_futures) the price is read from."""
        i = CATALOG[symbol]
        if i.futures and self._no_futures and i.source in FALLBACK:
            return FALLBACK[i.source], False
        return i.source, i.futures

    async def _market(self, symbol, path, **q):
        src, fut = self._source(symbol)
        try:
            return await self._get(f"{FUT if fut else SPOT}/{path}", symbol=src, **q)
        except BrokerError:
            if fut and src in FALLBACK:
                self._no_futures = True
                self._symbols = []                    # the stream is rebuilt with the new source
                return await self._get(f"{SPOT}/{path}", symbol=FALLBACK[src], **q)
            raise

    async def instruments(self):
        return [dict(symbol=s, name=v.name, category=v.category) for s, v in CATALOG.items()]

    async def spec(self, symbol):
        if symbol not in CATALOG:
            raise BrokerError(f"Unknown instrument {symbol}", f"أصل غير معروف {symbol}")
        i = CATALOG[symbol]
        return Spec(symbol, i.name, i.category, i.contract, i.step, i.step, 1e6, i.digits, "USD", commission_pct=i.fee)

    def spread_of(self, symbol) -> float:
        return self.spreads.get(symbol, CATALOG[symbol].spread) if CATALOG[symbol].spread else 0.0

    async def _klines(self, symbol, interval, sec, limit):
        await self.spec(symbol)
        rows, end = [], None
        while len(rows) < limit + 1:
            q = dict(interval=interval, limit=min(1000, limit + 1 - len(rows)))
            if end:
                q["endTime"] = end
            chunk = await self._market(symbol, "klines", **q)
            if not chunk:
                break
            rows = chunk + rows
            end = chunk[0][0] - 1
            if len(chunk) < q["limit"]:
                break
        now = time.time()
        return Bars.from_rows((k[0] // 1000, *k[1:6]) for k in rows if k[0] / 1000 + sec <= now).tail(limit)

    async def bars(self, symbol, tf, limit):
        return await self._klines(symbol, IV[tf], TF_SECONDS[tf], limit)

    async def seconds(self, symbol, count: int) -> Bars:
        """Real one-second prices, for testing the fast style. Only the spot market publishes them."""
        await self.spec(symbol)
        src = CATALOG[symbol].source
        src = FALLBACK.get(src, src)
        if CATALOG[symbol].futures and src == CATALOG[symbol].source:
            raise BrokerError("No one-second history for this instrument", "لا يتوفر تاريخ بالثواني لهذا الأصل")
        end = int(time.time()) - 2
        starts = list(range(end - count, end, 1000))
        gate = asyncio.Semaphore(5)

        async def part(a):
            async with gate:
                return await self._get(f"{SPOT}/klines", symbol=src, interval="1s", startTime=a * 1000, endTime=(min(a + 1000, end) - 1) * 1000, limit=1000)
        rows = [r for c in await asyncio.gather(*(part(a) for a in starts)) for r in c]
        return Bars.from_rows((k[0] // 1000, *k[1:6]) for k in rows)

    async def subscribe(self, symbols):
        symbols = [s for s in symbols if s in CATALOG]
        if symbols == self._symbols and self._tasks and not any(t.done() for t in self._tasks):
            return
        await self.stop()
        self._symbols = symbols
        for fut, url in ((False, WS_SPOT), (True, WS_FUT)):
            group = sorted({self._source(s)[0] for s in symbols if self._source(s)[1] == fut})
            if group:
                self._tasks.append(asyncio.create_task(self._stream(url, group)))
        self._tasks.append(asyncio.create_task(self._fallback()))

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        self._tasks = []
        self._symbols = []
        self.connected = False

    def _on_tick(self, source, bid, ask):
        if bid <= 0 or ask < bid:
            return
        for sym in self._symbols:
            if self._source(sym)[0] == source:
                half = self.spread_of(sym) / 2
                mid, d = (bid + ask) / 2, CATALOG[sym].digits
                self.ticks[sym] = Tick(sym, round(mid - half, d), round(mid + half, d), time.time()) if half else Tick(sym, bid, ask, time.time())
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
                        if d.get("s") in symbols:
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
            for s in list(self._symbols):
                t = self.ticks.get(s)
                if t and now - t.ts < 10:
                    continue
                try:
                    d = await self._market(s, "ticker/bookTicker")
                    self._on_tick(self._source(s)[0], float(d["bidPrice"]), float(d["askPrice"]))
                except BrokerError as e:
                    self.last_error = e.en
            self.connected = any(time.time() - t.ts < 30 for s, t in self.ticks.items() if s in self._symbols)
