"""Adapters against fake servers that check every request the way the real API documents it."""
import base64
import datetime as dt
import hashlib
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from haitham_bot.brokers import exness
from haitham_bot.brokers.base import BrokerError, Rejected, Unknown
from haitham_bot.brokers.binance import BinanceFeed
from haitham_bot.brokers.metatrader import MetaTraderBroker
from haitham_bot.news import News

KEY = Ed25519PrivateKey.generate()
PEM = KEY.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
RAW = KEY.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())


def unb(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Exness:
    """Mimics the documented behaviour: signed requests, ACK then operation status, SL/TP as 'sltp' orders."""

    def __init__(self):
        self.pos, self.orders, self.seen, self.fail_next, self.op_status, self.posts = {}, {}, {}, 0, "confirmed", 0

    def __call__(self, r: httpx.Request):
        d = json.loads(unb(r.headers["EXN-DATA"]))
        KEY.public_key().verify(unb(r.headers["EXN-SIGN"]), unb(r.headers["EXN-DATA"]))
        assert d["path"] == r.url.raw_path.decode() and d["method"] == r.method
        assert unb(d["body_hash"]) == hashlib.sha256(r.content).digest()
        assert str(d["timestamp"]) == r.headers["EXN-TIMESTAMP"] and d["api_key"] == "exnsk_1"
        idem = r.headers["EXN-IDEMPOTENCY-KEY"]
        assert idem == d["idempotency_key"] and (idem == "") == (r.method == "GET")
        p, q = r.url.path, r.url.params
        ok = lambda x: httpx.Response(200, json=x)  # noqa: E731
        if p == "/v1/trading/access-point":
            assert r.url.host == "gw.test"
            return ok({"access_point": "https://ap.test", "account_id": q["account_id"]})
        assert r.url.host == "ap.test"
        if p.endswith("/account"):
            return ok({"account_id": "55", "settings": {"currency": "USD", "trade_mode": "enabled"}})
        if p.endswith("/instruments"):
            return ok({"instruments": ["XAUUSDm", "USDJPYm"]})
        if p.endswith("/conditions"):
            return ok({"instrument": "XAUUSDm", "contract_size": "100", "volume_min": "0.01", "volume_step": "0.01", "volume_max": "200", "point_digits": 3, "quote_currency": "USD"})
        if p.endswith("/candles"):
            a, b = (dt.datetime.fromisoformat(q[k].replace("Z", "+00:00")).timestamp() for k in ("from", "to"))
            ts = [t for t in range(int(a // 3600 + 1) * 3600, int(b), 3600) if dt.datetime.fromtimestamp(t, dt.timezone.utc).weekday() < 5]
            return ok({"candles": [dict(time=exness.iso(t), open=10, high=11, low=9, close=10.5, volume=5) for t in ts]})
        if p.endswith("/snapshot"):
            return ok({"orders": list(self.orders.values()), "positions": list(self.pos.values()), "account_state": {"balance": "1000.5", "equity": "1001", "used_margin": "10"}})
        if "/operations/" in p:
            return ok({"operation_id": "9", "status": self.op_status, "error_code": 5006, "error_message": "Insufficient margin"})
        if p.endswith("/deals"):
            return ok({"items": [{"deal": d} for d in (
                dict(type="open", position_id="1", volume="0.02", price="2000", create_time="2026-01-01T00:00:00Z", commission="0.1"),
                dict(type="close", position_id="1", volume="0.02", price="2010", profit={"amount": "20"}, create_time="2026-01-01T02:00:00Z", commission="0.1"),
                dict(type="close", position_id="2", volume="1", price="1", profit={"amount": "-999"}, create_time="2026-01-01T02:00:00Z"))]})
        if r.method == "POST" and p.endswith("/positions"):
            self.posts += 1
            b = json.loads(r.content)
            if idem not in self.seen:
                self.seen[idem] = 1
                if self.op_status == "confirmed":
                    i = str(len(self.pos) + 1)
                    self.pos[i] = dict(position_id=i, direction=b["side"], instrument=b["instrument"], volume=b["volume"], open_price="2000.1", state="open", create_time=exness.iso(time.time()))
                    self.orders[i] = dict(order_id="9" + i, position_id=i, order_type="sltp", stop_loss_price=b["stop_loss_price"], take_profit_price=b["take_profit_price"])
            if self.fail_next:
                self.fail_next -= 1
                raise httpx.ReadTimeout("lost")
            return ok({"operation_id": "9", "status": "accepted"})
        if r.method == "PATCH":
            self.orders[p.rsplit("/", 1)[1][1:]].update(json.loads(r.content))
            return ok({"operation_id": "9", "status": "accepted"})
        if r.method == "DELETE":
            i = p.rsplit("/", 1)[1]
            if "volume" in q:
                self.pos[i]["volume"] = str(float(self.pos[i]["volume"]) - float(q["volume"]))
            else:
                del self.pos[i], self.orders[i]
            return ok({"operation_id": "9", "status": "accepted"})
        raise AssertionError(f"undocumented call {r.method} {p}")


async def connect(monkeypatch=None):
    srv = Exness()
    b = exness.ExnessBroker("exnsk_1", PEM, "gw.test", "55", httpx.AsyncClient(transport=httpx.MockTransport(srv)))
    await b.start()
    return b, srv


@pytest.mark.parametrize("text", [PEM, RAW.hex(), RAW.hex() + "ab" * 32, base64.b64encode(RAW).decode()])
def test_exness_key_formats(text):
    assert exness.load_key(text).public_key().public_bytes_raw() == KEY.public_key().public_bytes_raw()


def test_exness_bad_inputs():
    with pytest.raises(BrokerError):
        exness.load_key("hello")
    with pytest.raises(BrokerError):
        exness.ExnessBroker("k", PEM, "http://gw.test", "55")


@pytest.mark.asyncio
async def test_exness_trade_cycle():
    b, srv = await connect()
    try:
        assert b.is_demo is None and (await b.account()).balance == 1000.5
        f = await b.open("XAUUSDm", "buy", 0.02, 1990.0, 2020.0, "HB_test_1")
        p = (await b.positions())[0]
        assert (f.position_id, p.sl, p.tp, p.volume) == ("1", 1990.0, 2020.0, 0.02)
        await b.modify("1", 2000.5, 2020)
        assert (await b.positions())[0].sl == 2000.5
        await b.close("1", 0.01, "HB_test_1-p")
        assert (await b.positions())[0].volume == pytest.approx(0.01)
        await b.close("1", None, "HB_test_1-c")
        assert await b.positions() == []
        c = await b.closed_info("1")
        assert c.price == 2010 and c.pnl == pytest.approx(19.8)
    finally:
        await b.stop()


@pytest.mark.asyncio
async def test_exness_timeout_reuses_idempotency_key():
    b, srv = await connect()
    try:
        srv.fail_next = 1
        await b.open("XAUUSDm", "sell", 0.01, 2010, 1980, "HB_test_2")
        assert srv.posts == 2 and len(srv.pos) == 1                       # retried, executed once
        srv.fail_next = 9
        with pytest.raises(Unknown):
            await b.open("XAUUSDm", "sell", 0.01, 2010, 1980, "HB_test_3")
    finally:
        await b.stop()


@pytest.mark.asyncio
async def test_exness_rejection_and_weekend_candles():
    b, srv = await connect()
    try:
        srv.op_status = "rejected"
        with pytest.raises(Rejected) as e:
            await b.open("XAUUSDm", "buy", 1, 1, 2, "HB_test_4")
        assert e.value.ar == "الهامش غير كافٍ"
        bars = await b.bars("XAUUSDm", "H1", 300)
        assert len(bars) == 300 and bars.t[-1] + 3600 <= time.time()
    finally:
        await b.stop()


# ---------------------------------------------------------------- MetaTrader (fake MetaApi connection)
class TS:
    connected = connected_to_broker = True

    def __init__(self):
        self.positions = []
        self.specifications = [dict(symbol="XAUUSD.r", digits=2, point=.01, contractSize=100, minVolume=.01, volumeStep=.01, maxVolume=50, tickSize=.01,
                                    stopsLevel=20, profitCurrency="USD", tradeMode="SYMBOL_TRADE_MODE_FULL", description="Gold")]
        self.account_information = dict(balance=500.0, equity=505.0, currency="USD", login=123, broker="VT", server="VT-Demo", type="ACCOUNT_TRADE_MODE_DEMO", tradeAllowed=True)

    def specification(self, s): return next((x for x in self.specifications if x["symbol"] == s), None)
    def price(self, s): return dict(symbol=s, bid=2000.0, ask=2000.3, lossTickValue=1.0, time=dt.datetime.now(dt.timezone.utc))


class Conn:
    def __init__(self):
        self.terminal_state, self.mode, self.sent, self.deals = TS(), "ok", 0, []
        self.history_storage = self

    async def connect(self): ...
    async def wait_synchronized(self, o): ...
    async def close(self): ...
    async def subscribe_to_market_data(self, s): ...
    def get_deals_by_position(self, i): return [d for d in self.deals if d["positionId"] == i]

    async def create_market_buy_order(self, sym, vol, sl, tp, opt):
        from metaapi_cloud_sdk.clients.metaapi.trade_exception import TradeException
        self.sent += 1
        assert len(opt["clientId"]) + len(opt.get("comment", "")) <= 26       # documented limit
        if self.mode == "money":
            raise TradeException("no", 10019, "TRADE_RETCODE_NO_MONEY")
        self.terminal_state.positions.append(dict(id="5", type="POSITION_TYPE_BUY", symbol=sym, volume=vol, openPrice=2000.3, stopLoss=sl, takeProfit=tp,
                                                  clientId=opt["clientId"], time=dt.datetime.now(dt.timezone.utc), profit=0))
        if self.mode == "timeout":
            raise TimeoutError()
        return dict(stringCode="TRADE_RETCODE_DONE", positionId="5", orderId="5")

    async def close_position(self, i): self.terminal_state.positions.clear()


class Api:
    def __init__(self):
        self.metatrader_account_api, self.conn, self.state = self, Conn(), "DEPLOYED"

    async def get_account(self, i): return self
    async def wait_connected(self, **k): ...
    def get_streaming_connection(self, *a): return self.conn
    def close(self): ...

    async def get_historical_candles(self, s, tf, start, limit):
        end = int((start.timestamp() if start else time.time()) // 3600) * 3600
        return [dict(time=dt.datetime.fromtimestamp(end - i * 3600, dt.timezone.utc), open=10, high=11, low=9, close=10, tickVolume=3) for i in range(limit)][::-1]


@pytest.mark.asyncio
async def test_metatrader_adapter():
    api = Api()
    b = MetaTraderBroker("t", "acc", api)
    await b.start()
    assert b.is_demo is True and b.connected
    s = await b.spec("XAUUSD.r")
    assert s.min_stop == pytest.approx(.2) and await b.unit_value("XAUUSD.r", "USD") == 100
    bars = await b.bars("XAUUSD.r", "H1", 1500)
    assert len(bars) == 1500 and bars.t[-1] + 3600 <= time.time()
    api.conn.mode = "money"
    with pytest.raises(Rejected) as e:
        await b.open("XAUUSD.r", "buy", .01, 1990, 2020, "HB" + "a" * 20)
    assert e.value.ar == "الهامش غير كافٍ"
    api.conn.mode = "timeout"
    with pytest.raises(Unknown):
        await b.open("XAUUSD.r", "buy", .01, 1990, 2020, "HB" + "b" * 20)
    n = api.conn.sent
    f = await b.open("XAUUSD.r", "buy", .01, 1990, 2020, "HB" + "b" * 20)     # found at the broker, not sent again
    assert f.position_id == "5" and api.conn.sent == n
    await b.close("5", None, "x")
    now = dt.datetime.now(dt.timezone.utc)
    api.conn.deals = [dict(positionId="5", entryType="DEAL_ENTRY_IN", profit=0, commission=-.1, swap=0, volume=.01, price=2000.3, time=now),
                      dict(positionId="5", entryType="DEAL_ENTRY_OUT", profit=-10, commission=0, swap=-.2, volume=.01, price=1990, time=now, reason="DEAL_REASON_SL")]
    c = await b.closed_info("5")
    assert c.pnl == pytest.approx(-10.3) and c.reason == "sl"
    api.conn.terminal_state.connected = False
    with pytest.raises(BrokerError):
        await b.positions()                                                  # stale state is never used


@pytest.mark.asyncio
async def test_binance_bars_are_closed_and_region_block_is_explained():
    def srv(r):
        if "fapi" in r.url.host:
            return httpx.Response(451)
        n = int(r.url.params["limit"])
        end = int(r.url.params.get("endTime", time.time() * 1000)) // 3600000 * 3600000
        return httpx.Response(200, json=[[end - i * 3600000, "10", "11", "9", "10", "5"] for i in range(n)][::-1])
    f = BinanceFeed(httpx.AsyncClient(transport=httpx.MockTransport(srv)))
    b = await f.bars("BTCUSDT", "H1", 2500)
    assert len(b) == 2500 and b.t[-1] + 3600 <= time.time() and set(b.t[1:] - b.t[:-1]) == {3600}
    assert len(await f.bars("XAUUSD", "H1", 10)) == 10 and f._source("XAUUSD") == ("PAXGUSDT", False)    # region block: fall back
    with pytest.raises(BrokerError):
        await f.bars("XAGUSD", "H1", 10)
    f._symbols = ["BTCUSD", "BTCUSDT"]
    f.spreads["BTCUSD"] = 20
    f._on_tick("BTCUSDT", 50000, 50000.02)
    assert f.tick("BTCUSD").spread == pytest.approx(20) and f.tick("BTCUSDT").spread == pytest.approx(.02)


@pytest.mark.asyncio
async def test_news_calendar(db):
    t = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)
    rows = [dict(title="CPI", country="USD", impact="High", date=t.isoformat()), dict(title="x", country="EUR", impact="Low", date=t.isoformat())]
    n = News(db, httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=rows))))
    await n.refresh()
    assert n.ok and n.blocking("XAUUSD", 30, 30)["title"] == "CPI" and not n.blocking("EURGBP", 30, 30)
