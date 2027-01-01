"""Any MT4/MT5 broker (VT Markets, FXCC, TopFX, Valetax, Monaxa, Tickmill, OneRoyal, Ultima Markets,
Windsor, ...) through MetaApi.cloud. MetaApi runs the MetaTrader terminal in ITS cloud, so nothing is
installed on the phone, a PC or this server. Live state arrives by streaming (WebSocket), which also
avoids MetaApi's tight REST quota.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time

from ..models import Account, Bars, BrokerPosition, ClosedInfo, Fill, Spec, TF_SECONDS, Tick
from .base import Broker, BrokerError, Rejected, Unknown
from .exness import categorize

log = logging.getLogger("metatrader")
TF = {"M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m", "H1": "1h", "H4": "4h", "D1": "1d"}
MAGIC = 260266
# Names only, for the picker and for MetaApi's server search. Any other broker works as well.
BROKERS = [
    dict(id="vtmarkets", name="VT Markets"), dict(id="fxcc", name="FXCC"), dict(id="topfx", name="TopFX"),
    dict(id="valetax", name="Valetax"), dict(id="monaxa", name="Monaxa"), dict(id="tickmill", name="Tickmill"),
    dict(id="oneroyal", name="OneRoyal"), dict(id="ultima", name="Ultima Markets"), dict(id="windsor", name="Windsor Brokers"),
    dict(id="exness_mt", name="Exness (MT4/MT5)"), dict(id="other", name="Other MT4/MT5 broker"),
]
AR = {
    "TRADE_RETCODE_NO_MONEY": "الهامش غير كافٍ", "TRADE_RETCODE_MARKET_CLOSED": "السوق مغلق الآن",
    "TRADE_RETCODE_INVALID_STOPS": "مستوى الوقف أو الهدف غير مقبول", "TRADE_RETCODE_INVALID_VOLUME": "حجم الصفقة غير مقبول",
    "TRADE_RETCODE_TRADE_DISABLED": "التداول معطل على الحساب", "TRADE_RETCODE_REJECT": "رفض الوسيط الأمر",
    "TRADE_RETCODE_REQUOTE": "تغير السعر قبل التنفيذ", "TRADE_RETCODE_CLIENT_DISABLES_AT": "التداول الآلي معطل على الحساب",
    "TRADE_RETCODE_SERVER_DISABLES_AT": "الوسيط يمنع التداول الآلي على هذا الحساب",
}
UNCERTAIN = {"TRADE_RETCODE_TIMEOUT", "TRADE_RETCODE_CONNECTION", "TRADE_RETCODE_ERROR", "TRADE_RETCODE_UNKNOWN"}


def _api(token: str):
    from metaapi_cloud_sdk import MetaApi   # imported only when used: saves memory on small servers
    return MetaApi(token, {"application": "HaithamBot", "websocketLogPath": "/tmp/metaapi.log"})


def _explain(e: Exception) -> BrokerError:
    det = getattr(e, "details", None)
    code = det if isinstance(det, str) else (det or {}).get("code", "") if isinstance(det, dict) else ""
    text = str(e)
    if "E_AUTH" in code or "E_AUTH" in text:
        return BrokerError("The broker refused the login. Check number, password and server", "رفض الوسيط الدخول: تأكد من رقم الحساب وكلمة المرور والسيرفر")
    if "E_SRV_NOT_FOUND" in code or "E_SRV_NOT_FOUND" in text:
        names = det.get("serversByBrokers") if isinstance(det, dict) else None
        near = "، ".join(s for v in (names or {}).values() for s in v)[:300]
        return BrokerError(f"Server name not found. {near}", f"اسم السيرفر غير موجود، اكتبه كما في رسالة الوسيط. {near}")
    if "Unauthorized" in type(e).__name__:
        return BrokerError("The MetaApi token is not valid", "رمز MetaApi غير صحيح")
    if "Forbidden" in type(e).__name__:
        return BrokerError(f"MetaApi refused the request (plan or balance?): {text[:150]}", "رفض MetaApi الطلب، راجع الاشتراك والرصيد في موقعهم")
    return BrokerError(text[:200], f"خطأ من MetaApi: {text[:150]}")


async def provision(token: str, login: str, password: str, server: str, platform: str, name: str) -> str:
    """Registers the trading account with MetaApi and returns its id. The MT password is NOT stored by this bot."""
    api = _api(token)
    try:
        acc = await api.metatrader_account_api.create_account({
            "name": name[:60] or "Haitham Bot", "type": "cloud", "login": login, "password": password, "server": server,
            "platform": platform, "magic": MAGIC, "keywords": [name] if name else []})
        return acc.id
    except Exception as e:  # noqa: BLE001
        raise _explain(e) from e
    finally:
        api.close()


class MetaTraderBroker(Broker):
    name = "metatrader"

    def __init__(self, token: str, account_id: str, api=None):
        super().__init__()
        self._token, self._id, self._api = token, account_id, api
        self._acc = self._conn = None
        self._sub: set[str] = set()
        self.account_id = account_id
        self.label = ""

    async def start(self):
        try:
            self._api = self._api or _api(self._token)
            self._acc = await self._api.metatrader_account_api.get_account(self._id)
            if self._acc.state not in ("DEPLOYED", "DEPLOYING"):
                await self._acc.deploy()
            await self._acc.wait_connected(timeout_in_seconds=180)
            self._conn = self._acc.get_streaming_connection(None, dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30))
            await self._conn.connect()
            await self._conn.wait_synchronized({"timeoutInSeconds": 180})
        except Exception as e:  # noqa: BLE001
            await self.stop()
            raise _explain(e) from e
        i = self._info()
        self.is_demo = {"ACCOUNT_TRADE_MODE_DEMO": True, "ACCOUNT_TRADE_MODE_REAL": False}.get(i.get("type"))
        self.account_id, self.label = str(i.get("login") or self._id), f'{i.get("broker", "")} · {i.get("server", "")}'
        if i.get("investorMode") or i.get("tradeAllowed") is False:
            self.last_error = "Read-only login: trading needs the master password"

    async def stop(self):
        try:
            if self._conn:
                await self._conn.close()
            if self._api:
                self._api.close()
        except Exception as e:  # noqa: BLE001
            log.debug("close: %s", e)
        self._conn = self._api = None

    @property
    def connected(self):
        c = getattr(self, "_conn", None)
        return bool(c and c.terminal_state.connected and c.terminal_state.connected_to_broker)

    @connected.setter
    def connected(self, v):
        pass

    def _st(self):
        if not self._conn:
            raise BrokerError("MetaTrader account is not connected", "حساب التداول غير متصل")
        return self._conn.terminal_state

    def _info(self) -> dict:
        i = self._st().account_information
        if not i:
            raise BrokerError("Account data has not arrived yet", "لم تصل بيانات الحساب بعد")
        return i

    def _need_live(self):
        """Never act on stale state after a disconnect."""
        if not self.connected:
            raise BrokerError("Connection to the broker is down", "الاتصال بالوسيط مقطوع")

    # -- market data --------------------------------------------------------------------------
    async def instruments(self):
        return sorted((dict(symbol=s["symbol"], name=s.get("description") or s["symbol"], category=categorize(s["symbol"]))
                       for s in self._st().specifications), key=lambda x: x["symbol"])

    async def spec(self, symbol):
        s = self._st().specification(symbol)
        if not s:
            raise BrokerError(f"Instrument {symbol} not found at this broker", f"الأصل {symbol} غير موجود لدى هذا الوسيط")
        digits = int(s.get("digits", 2))
        point = s.get("point") or 10 ** -digits
        return Spec(symbol, s.get("description") or symbol, categorize(symbol), float(s.get("contractSize") or 1),
                    float(s.get("minVolume") or 0.01), float(s.get("volumeStep") or 0.01), float(s.get("maxVolume") or 100), digits,
                    s.get("profitCurrency") or "USD", min_stop=max(s.get("stopsLevel") or 0, s.get("freezeLevel") or 0) * point,
                    tradable=s.get("tradeMode") in (None, "SYMBOL_TRADE_MODE_FULL"))

    async def bars(self, symbol, tf, limit):
        rows, end, now, sec = {}, None, time.time(), TF_SECONDS[tf]
        try:
            while len(rows) < limit + 1:
                got = await self._acc.get_historical_candles(symbol, TF[tf], end, min(1000, limit + 1 - len(rows) + (1 if end else 0)))
                fresh = {c["time"].timestamp(): c for c in got or []}
                if not set(fresh) - set(rows):
                    break
                rows.update(fresh)
                end = min(c["time"] for c in got)
        except Exception as e:  # noqa: BLE001
            raise _explain(e) from e
        return Bars.from_rows((t, c["open"], c["high"], c["low"], c["close"], c.get("tickVolume") or 0)
                              for t, c in rows.items() if t + sec <= now).tail(limit)

    async def subscribe(self, symbols):
        if not self._conn:
            return
        want = set(symbols)
        for s in want - self._sub:
            try:
                await self._conn.subscribe_to_market_data(s)
                self._sub.add(s)
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)[:150]
        for s in self._sub - want:
            self._sub.discard(s)
            try:
                await self._conn.unsubscribe_from_market_data(s)
            except Exception as e:  # noqa: BLE001
                log.debug("unsubscribe: %s", e)

    def tick(self, symbol):
        p = self._conn.terminal_state.price(symbol) if self._conn else None
        return Tick(symbol, float(p["bid"]), float(p["ask"]), p["time"].timestamp()) if p and p.get("bid") else None

    async def unit_value(self, symbol, currency):
        p, s = self._st().price(symbol), self._st().specification(symbol)
        if p and p.get("lossTickValue") and s and s.get("tickSize"):
            return float(p["lossTickValue"]) / float(s["tickSize"])
        return await super().unit_value(symbol, currency)

    # -- trading ------------------------------------------------------------------------------
    async def account(self):
        self._need_live()
        i = self._info()
        return Account(float(i["balance"]), float(i["equity"]), i.get("currency", "USD"), float(i.get("margin") or 0))

    async def positions(self):
        self._need_live()
        return [BrokerPosition(str(p["id"]), p["symbol"], "buy" if p["type"] == "POSITION_TYPE_BUY" else "sell", float(p["volume"]),
                               float(p["openPrice"]), p.get("stopLoss"), p.get("takeProfit"), float(p.get("profit") or 0),
                               p.get("clientId") or "", p["time"].timestamp()) for p in self._st().positions]

    async def _trade(self, coro) -> dict:
        from metaapi_cloud_sdk.clients.metaapi.trade_exception import TradeException
        try:
            return await asyncio.wait_for(coro, 60)
        except TradeException as e:
            if e.stringCode in UNCERTAIN:
                raise Unknown(str(e), "حالة الأمر غير مؤكدة، جارٍ التحقق") from e
            raise Rejected(f"{e.stringCode}: {e}", AR.get(e.stringCode, f"رفض الوسيط الأمر: {e.stringCode}"), e.stringCode) from e
        except Exception as e:  # noqa: BLE001 - anything else may have reached the broker
            raise Unknown(str(e)[:200] or type(e).__name__, "حالة الأمر غير مؤكدة، جارٍ التحقق") from e

    async def open(self, symbol, side, volume, sl, tp, client_id):
        self._need_live()
        for p in await self.positions():
            if p.client_id == client_id:
                return Fill(p.id, p.open_price, p.volume)
        fn = self._conn.create_market_buy_order if side == "buy" else self._conn.create_market_sell_order
        r = await self._trade(fn(symbol, volume, sl, tp, {"clientId": client_id, "magic": MAGIC}))
        pid = str(r.get("positionId") or "")
        for _ in range(40):
            for p in await self.positions():
                if p.client_id == client_id or (pid and p.id == pid):
                    return Fill(p.id, p.open_price, p.volume)
            await asyncio.sleep(0.25)
        raise Unknown("Order accepted but the position is not visible yet", "قبل الوسيط الأمر ولم تظهر الصفقة بعد")

    async def modify(self, pos_id, sl, tp):
        self._need_live()
        await self._trade(self._conn.modify_position(pos_id, sl, tp))

    async def close(self, pos_id, volume, client_id):
        self._need_live()
        await self._trade(self._conn.close_position_partially(pos_id, volume) if volume else self._conn.close_position(pos_id))

    async def closed_info(self, pos_id):
        deals = self._conn.history_storage.get_deals_by_position(pos_id) if self._conn else []
        closes = [d for d in deals if d.get("entryType") in ("DEAL_ENTRY_OUT", "DEAL_ENTRY_OUT_BY", "DEAL_ENTRY_INOUT")]
        if not closes:
            return None
        s = lambda k, ds=deals: sum(float(d.get(k) or 0) for d in ds)  # noqa: E731
        vol = s("volume", closes) or 1
        reason = {"DEAL_REASON_SL": "sl", "DEAL_REASON_TP": "tp", "DEAL_REASON_SO": "stop_out"}.get(closes[-1].get("reason"), "")
        return ClosedInfo(sum(d["price"] * (d.get("volume") or 0) for d in closes) / vol, s("profit") + s("commission") + s("swap"),
                          -s("commission"), s("swap"), reason, closes[-1]["time"].timestamp())
