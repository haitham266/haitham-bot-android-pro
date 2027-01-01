"""Exness official Trader API (Ed25519-signed REST + WebSocket, no MetaTrader).

Docs: https://www.exness-api.com  -  The API key must have the *Trading* scope only, never *Transfers*.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import json
import logging
import time
import uuid
from urllib.parse import quote, urlencode

import httpx
import websockets
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from ..models import Account, Bars, BrokerPosition, ClosedInfo, Fill, Spec, TF_SECONDS, Tick
from .base import Broker, BrokerError, Rejected, Unknown

log = logging.getLogger("exness")
AR = {
    1000: "مفتاح API غير صحيح", 1001: "التوقيع غير صحيح: راجع المفتاح الخاص", 1002: "المفتاح لا يملك صلاحية التداول",
    2000: "رقم الحساب غير موجود", 2001: "الحساب معطل", 2002: "الحساب يسمح بالإغلاق فقط", 4000: "الأصل غير موجود",
    4001: "التداول موقوف على هذا الأصل", 4003: "السوق مغلق الآن", 4004: "لا توجد أسعار الآن", 5001: "حجم الصفقة أصغر من المسموح",
    5002: "حجم الصفقة أكبر من المسموح", 5005: "مستوى الوقف أو الهدف غير مقبول", 5006: "الهامش غير كافٍ", 6000: "تغير السعر قبل التنفيذ",
}


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def load_key(text: str) -> Ed25519PrivateKey:
    """PEM, 128/64-char hex, or base64 seed."""
    text = text.strip()
    try:
        if "BEGIN" in text:
            k = load_pem_private_key(text.encode(), None)
            if isinstance(k, Ed25519PrivateKey):
                return k
            raise ValueError
        try:
            raw = bytes.fromhex(text)
        except ValueError:
            raw = base64.urlsafe_b64decode(text.replace("+", "-").replace("/", "_") + "=" * (-len(text) % 4))
        if len(raw) not in (32, 64):
            raise ValueError
        return Ed25519PrivateKey.from_private_bytes(raw[:32])
    except Exception as e:  # noqa: BLE001
        raise BrokerError("The private key is not a valid Ed25519 key", "المفتاح الخاص غير صالح (يجب أن يكون Ed25519)") from e


def sign_headers(api_key: str, key: Ed25519PrivateKey, method: str, path: str, body: bytes = b"", idem: str = "", ts: int | None = None):
    ts = ts or int(time.time() * 1000)
    data = json.dumps({"api_key": api_key, "idempotency_key": idem, "timestamp": ts, "sign_version": 1, "method": method,
                       "path": path, "body_hash": b64(hashlib.sha256(body).digest())}, separators=(",", ":")).encode()
    return {"EXN-API-KEY": api_key, "EXN-IDEMPOTENCY-KEY": idem, "EXN-TIMESTAMP": str(ts), "EXN-SIGN-VERSION": "1",
            "EXN-DATA": b64(data), "EXN-SIGN": b64(key.sign(data))}


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(s: str | None) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else 0.0


def num(x: float) -> str:
    return f"{x:.8f}".rstrip("0").rstrip(".")


class ExnessBroker(Broker):
    name = "exness"

    def __init__(self, api_key: str, private_key: str, gateway: str, account_id: str, client: httpx.AsyncClient | None = None):
        self._ok = 0.0                       # last successful contact
        super().__init__()
        gateway = gateway.strip().rstrip("/")
        if not gateway.startswith("http"):
            gateway = "https://" + gateway
        if not gateway.startswith("https://"):
            raise BrokerError("The gateway must use HTTPS", "عنوان البوابة يجب أن يكون HTTPS")
        if not str(account_id).isdigit():
            raise BrokerError("Account number must contain digits only", "رقم الحساب يجب أن يكون أرقامًا فقط")
        self.api_key, self.key = api_key.strip(), load_key(private_key)
        self.gateway, self.account_id, self.base = gateway, str(account_id), ""
        self.http = client or httpx.AsyncClient(timeout=20, follow_redirects=False)
        self._specs: dict[str, Spec] = {}
        self._names: list[str] = []
        self._sub: list[str] = []
        self._tasks: list[asyncio.Task] = []
        self._ws = None
        self._snap: tuple[float, dict] | None = None
        self._lock = asyncio.Lock()
        self.currency = "USD"

    @property
    def connected(self):
        return bool(self.base) and time.time() - self._ok < 30

    @connected.setter
    def connected(self, v):
        self._ok = time.time() if v else 0.0

    # -- transport ----------------------------------------------------------------------------
    async def _req(self, method: str, path: str, body: dict | None = None, idem: str = "", base: str | None = None):
        raw = json.dumps(body, separators=(",", ":")).encode() if body is not None else b""
        mutating = method != "GET"
        for attempt in range(3):
            headers = sign_headers(self.api_key, self.key, method, path, raw, idem)
            if raw:
                headers["Content-Type"] = "application/json"
            try:
                r = await self.http.request(method, (base or self.base) + path, content=raw or None, headers=headers)
            except httpx.HTTPError as e:
                # Retrying is safe: GETs have no effect and orders reuse the same idempotency key.
                if attempt < 2:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise (Unknown if mutating else BrokerError)(f"No reply from Exness ({type(e).__name__})", "لا يوجد رد من Exness") from e
            try:
                data = r.json()
            except ValueError:
                data = {}
            if r.status_code < 300:
                return data
            code = data.get("code", 0)
            msg = data.get("error_message") or f"HTTP {r.status_code}"
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                await asyncio.sleep(min(float(r.headers.get("Retry-After", 1 + attempt) or 1), 5))
                continue
            if mutating and r.status_code >= 500:
                raise Unknown(msg, "حالة الأمر غير مؤكدة، جارٍ التحقق")
            raise Rejected(msg, AR.get(code, f"رفض الوسيط الطلب: {msg}"), str(code))

    def _a(self, group: str) -> str:
        return f"/v1/{group}/accounts/{self.account_id}"

    async def start(self):
        d = await self._req("GET", f"/v1/trading/access-point?account_id={self.account_id}", base=self.gateway)
        ap = str(d.get("access_point", "")).rstrip("/")
        if ap and not ap.startswith("http"):
            ap = "https://" + ap
        if not ap.startswith("https://"):
            raise BrokerError("Exness returned no access point", "لم يرجع Exness عنوان الاتصال بالحساب")
        self.base = ap
        acc = await self._req("GET", self._a("configuration") + "/account")
        st = acc.get("settings") or {}
        self.currency = st.get("currency") or "USD"
        demo = acc.get("is_demo")
        self.is_demo = demo if isinstance(demo, bool) else None
        if st.get("trade_mode") == "trading_disabled":
            raise BrokerError("Trading is disabled on this account", "التداول معطل على هذا الحساب")
        self._names = (await self._req("GET", self._a("configuration") + "/instruments")).get("instruments") or []
        self.connected = True
        self._tasks = [asyncio.create_task(self._ticks_loop()), asyncio.create_task(self._heartbeat())]

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        self._tasks, self.connected = [], False

    async def _heartbeat(self):
        while True:
            await asyncio.sleep(10)
            try:
                await self._snapshot(8)
            except BrokerError as e:
                self.last_error = e.en

    # -- market data --------------------------------------------------------------------------
    async def instruments(self):
        return [dict(symbol=s, name=s, category=categorize(s)) for s in self._names]

    async def spec(self, symbol):
        if symbol not in self._specs:
            c = await self._req("GET", f"{self._a('configuration')}/instruments/{quote(symbol, safe='')}/conditions")
            cm = c.get("commission_settings") or {}
            amt = float((cm.get("commission_value") or {}).get("amount") or 0)
            per_lot = {"per_lot_per_side": amt, "per_lot_per_trade": amt / 2}.get(cm.get("commission_type"), 0.0)
            pct = amt / 1e6 if cm.get("commission_type") == "per_million_usd" else 0.0
            self._specs[symbol] = Spec(
                symbol, c.get("description") or symbol, categorize(symbol), float(c.get("contract_size") or 1),
                float(c.get("volume_min") or 0.01), float(c.get("volume_step") or 0.01), float(c.get("volume_max") or 100),
                int(c.get("point_digits") or 2), c.get("quote_currency") or "USD", pct, per_lot,
                tradable=c.get("trade_mode") != "trading_disabled")
        return self._specs[symbol]

    async def bars(self, symbol, tf, limit):
        sec, now = TF_SECONDS[tf], time.time()
        # Markets close at weekends, so look further back than limit*sec and keep the newest candles.
        rows, end, need, empty = {}, now, limit + 1, 0
        while len(rows) < need and empty < 4:
            span = min(need - len(rows), 900) * sec
            q = urlencode(dict(instrument=symbol, price_type="bid", timeframe=tf, **{"from": iso(end - span), "to": iso(end)}))
            got = (await self._req("GET", f"{self._a('market-data')}/candles?{q}")).get("candles") or []
            before = len(rows)
            for c in got:
                rows[epoch(c["time"])] = (epoch(c["time"]), c["open"], c["high"], c["low"], c["close"], c.get("volume") or 0)
            empty = empty + 1 if len(rows) == before else 0
            end -= span
        return Bars.from_rows(r for t, r in rows.items() if t + sec <= now).tail(limit)

    async def subscribe(self, symbols):
        if symbols != self._sub:
            self._sub = list(symbols)
            if self._ws:
                await self._ws.close()

    async def _ticks_loop(self):
        delay, path = 1, f"{self._a('server-events')}/ws/ticks"
        while True:
            if not self._sub:
                await asyncio.sleep(1)
                continue
            try:
                url = "wss://" + self.base.split("://", 1)[1] + path
                async with websockets.connect(url, additional_headers=sign_headers(self.api_key, self.key, "GET", path),
                                              ping_interval=20, ping_timeout=20) as ws:
                    self._ws = ws
                    await ws.send(json.dumps({"id": uuid.uuid4().hex, "subscribe": {
                        "event": "ticks", "instruments": self._sub, "send-last-ticks-on-subscribe": True}}))
                    async for raw in ws:
                        m = json.loads(raw)
                        if "bid" in m and "instrument" in m:
                            delay, self.connected = 1, True
                            self.ticks[m["instrument"]] = Tick(m["instrument"], float(m["bid"]), float(m["ask"]), time.time())
                        elif m.get("error_message"):
                            self.last_error = m["error_message"]
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.last_error = f"stream: {type(e).__name__}"
                log.warning("tick stream lost: %s", e)
            finally:
                self._ws = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def rate(self, src, dst, like=""):
        try:
            return await super().rate(src, dst, like)
        except BrokerError:
            suffix = like[6:] if len(like) > 6 else ""
            for name, inv in ((src + dst + suffix, False), (dst + src + suffix, True)):
                if name in self._names:
                    px = float((await self.bars(name, "M15", 1)).c[-1])
                    return 1 / px if inv else px
            if "USD" not in (src, dst):
                return await self.rate(src, "USD", like) * await self.rate("USD", dst, like)
            raise

    # -- trading ------------------------------------------------------------------------------
    async def _snapshot(self, max_age=2.5) -> dict:
        async with self._lock:
            if not self._snap or time.time() - self._snap[0] > max_age:
                self._snap = (time.time(), await self._req("GET", self._a("trading") + "/snapshot"))
                self.connected = True
            return self._snap[1]

    async def account(self):
        a = (await self._snapshot())["account_state"]
        return Account(float(a["balance"]), float(a["equity"]), self.currency, float(a.get("used_margin") or 0))

    async def positions(self):
        s = await self._snapshot()
        guard = {o.get("position_id"): o for o in s.get("orders") or [] if o.get("order_type") == "sltp"}
        out = []
        for p in s.get("positions") or []:
            o = guard.get(p["position_id"], {})
            out.append(BrokerPosition(p["position_id"], p["instrument"], p["direction"], float(p["volume"]), float(p.get("open_price") or 0),
                                      float(o["stop_loss_price"]) if o.get("stop_loss_price") else None,
                                      float(o["take_profit_price"]) if o.get("take_profit_price") else None,
                                      open_ts=epoch(p.get("create_time"))))
        return out

    async def _wait(self, ack: dict):
        """Orders are asynchronous: the ACK only means 'received'. Waits for the final status."""
        op = ack.get("operation_id")
        self._snap = None
        if not op:
            raise Unknown("Exness sent no operation id", "لم يرجع الوسيط رقم العملية")
        for i in range(25):
            await asyncio.sleep(0.15 if i < 5 else 0.5)
            try:
                s = await self._req("GET", f"{self._a('trading')}/operations/{op}")
            except BrokerError:
                continue
            if s["status"] == "confirmed":
                self._snap = None
                return
            if s["status"] in ("rejected", "failed"):
                code = s.get("error_code") or 0
                raise Rejected(s.get("error_message") or s["status"], AR.get(code, f"رفض الوسيط الأمر: {s.get('error_message') or ''}"), str(code))
        raise Unknown("Order status is still pending", "حالة الأمر ما زالت معلقة")

    async def open(self, symbol, side, volume, sl, tp, client_id):
        s = await self.spec(symbol)
        before = {p.id for p in await self.positions()}
        body = dict(instrument=symbol, side=side, volume=num(volume), stop_loss_price=f"{sl:.{s.digits}f}", take_profit_price=f"{tp:.{s.digits}f}")
        t = self.tick(symbol)
        if t:
            body["price"] = f"{(t.ask if side == 'buy' else t.bid):.{s.digits}f}"
        await self._wait(await self._req("POST", self._a("trading") + "/positions", body, client_id))
        for _ in range(8):
            self._snap = None
            new = [p for p in await self.positions() if p.id not in before and p.symbol == symbol and p.side == side]
            if new:
                return Fill(new[-1].id, new[-1].open_price, new[-1].volume)
            await asyncio.sleep(0.4)
        raise Unknown("Order confirmed but the position is not visible yet", "تم تأكيد الأمر ولم تظهر الصفقة بعد")

    async def modify(self, pos_id, sl, tp):
        pos = next((p for p in await self.positions() if p.id == pos_id), None)
        if not pos:
            raise Rejected("Position not found", "الصفقة غير موجودة")
        d = (await self.spec(pos.symbol)).digits
        body = dict(stop_loss_price=f"{sl:.{d}f}", take_profit_price=f"{tp:.{d}f}")
        order = next((o for o in (await self._snapshot()).get("orders") or [] if o.get("order_type") == "sltp" and o.get("position_id") == pos_id), None)
        idem = uuid.uuid4().hex
        if order:
            ack = await self._req("PATCH", f"{self._a('trading')}/orders/{order['order_id']}", body, idem)
        else:
            ack = await self._req("POST", self._a("trading") + "/orders", dict(body, position_id=pos_id, type="sltp"), idem)
        await self._wait(ack)

    async def close(self, pos_id, volume, client_id):
        q = f"?{urlencode(dict(volume=num(volume)))}" if volume else ""
        await self._wait(await self._req("DELETE", f"{self._a('trading')}/positions/{pos_id}{q}", None, client_id))

    async def closed_info(self, pos_id):
        q, deals = urlencode({"from": iso(time.time() - 30 * 86400), "limit": 200}), []
        for _ in range(20):
            d = await self._req("GET", f"{self._a('history')}/deals?{q}")
            deals += [x["deal"] for x in d.get("items") or [] if x["deal"].get("position_id") == pos_id]
            if not d.get("next_cursor"):
                break
            q = urlencode({"cursor": d["next_cursor"], "limit": 200})
        closes = [x for x in deals if x["type"] == "close"]
        if not closes:
            return None
        amt = lambda x: float((x.get("profit") or {}).get("amount") or 0)  # noqa: E731
        comm = sum(float(x.get("commission") or 0) for x in deals)
        swap = sum(amt(x) for x in deals if x["type"] == "swap_fee")
        vol = sum(float(x["volume"]) for x in closes)
        px = sum(float(x["price"]) * float(x["volume"]) for x in closes) / vol
        return ClosedInfo(px, sum(map(amt, closes)) + swap - abs(comm), abs(comm), swap, "", epoch(closes[-1]["create_time"]))


def categorize(s: str) -> str:
    u = s.upper()
    if any(x in u for x in ("XAU", "XAG", "GOLD", "SILVER", "XPT", "XPD")):
        return "metals"
    if any(x in u for x in ("BTC", "ETH", "SOL", "XRP", "LTC", "DOGE", "BNB", "ADA")):
        return "crypto"
    if any(x in u for x in ("US30", "US500", "USTEC", "NAS", "SPX", "DJ", "GER", "DE30", "DE40", "UK100", "JP225", "HK50", "STOXX", "FR40", "AUS200")):
        return "indices"
    if any(x in u for x in ("OIL", "WTI", "BRENT", "XNG", "NGAS")):
        return "energy"
    cur = {"USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "CNH", "SGD", "HKD", "TRY", "ZAR", "MXN", "SEK", "NOK", "PLN", "AED", "SAR"}
    return "forex" if u[:3] in cur and u[3:6] in cur else "other"
