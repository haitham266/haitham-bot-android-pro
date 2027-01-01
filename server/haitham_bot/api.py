"""HTTPS + WebSocket API used by the phone. Every route except /health and /api/pair needs a device token."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import __version__, config
from .brokers.base import BrokerError
from .brokers.metatrader import BROKERS, provision
from .db import DB
from .engine import Engine
from .models import TF_SECONDS
from .security import Auth, Vault
from .strategies import STRATEGIES

log = logging.getLogger("api")


class Pair(BaseModel):
    code: str = Field(max_length=200)
    device: str = Field("phone", max_length=60)


class Mode(BaseModel):
    mode: str
    confirm: str = ""


class Emergency(BaseModel):
    close: str = "bot"          # none | bot | all


class Stop(BaseModel):
    close: bool = False


class Backtest(BaseModel):
    symbol: str = Field(max_length=40)
    timeframe: str
    strategy: str
    bars: int = Field(12000, ge=1500, le=40000)
    source: str = "binance"     # binance | broker


class BrokerCred(BaseModel):
    type: str                   # exness | metatrader
    label: str = Field("", max_length=60)
    api_key: str = Field("", max_length=300)
    private_key: str = Field("", max_length=4000)
    gateway: str = Field("", max_length=300)
    account_id: str = Field("", max_length=80)
    token: str = Field("", max_length=8000)
    login: str = Field("", max_length=30)
    password: str = Field("", max_length=200)
    server: str = Field("", max_length=120)
    platform: str = Field("mt5", pattern="^mt[45]$")


class PaperReset(BaseModel):
    balance: float = Field(ge=10, le=1e7)


def fail(ar: str, en: str, status=400):
    return HTTPException(status, {"ar": ar, "en": en})


def create_app(engine: Engine | None = None, db: DB | None = None) -> FastAPI:
    if db is None:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        db = DB(config.DATA_DIR / "bot.db")
    eng = engine or Engine(db, Vault(db, config.DATA_DIR))
    auth = Auth(db)
    jobs: set[asyncio.Task] = set()

    @asynccontextmanager
    async def life(_):
        await eng.start()
        yield
        for j in jobs:
            j.cancel()
        await eng.stop()

    app = FastAPI(title="Haitham Bot", version=__version__, lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = eng

    @app.exception_handler(BrokerError)
    async def broker_error(_, e: BrokerError):
        return JSONResponse({"detail": {"ar": e.ar, "en": e.en}}, 502)

    @app.exception_handler(config.SettingsError)
    async def settings_error(_, e):
        return JSONResponse({"detail": {"ar": e.ar, "en": e.en}}, 422)

    @app.middleware("http")
    async def body_limit(req: Request, call):
        if int(req.headers.get("content-length") or 0) > 100_000:
            return JSONResponse({"detail": {"ar": "الطلب كبير جدًا", "en": "Request too large"}}, 413)
        return await call(req)

    def user(req: Request) -> dict:
        ip = req.client.host if req.client else "?"
        if auth.blocked(ip):
            raise fail("محاولات كثيرة، انتظر 15 دقيقة", "Too many attempts, wait 15 minutes", 429)
        d = auth.check(req.headers.get("authorization"))
        if not d:
            auth.fail(ip)
            raise fail("الجهاز غير مربوط بالسيرفر", "This device is not paired", 401)
        return d

    U = Depends(user)

    def spawn(coro):
        t = asyncio.create_task(coro)
        jobs.add(t)
        t.add_done_callback(jobs.discard)

    @app.get("/health")
    async def health():
        ok = time.time() - eng.last_step < 60
        return JSONResponse({"ok": ok, "version": __version__}, 200 if ok else 503)

    @app.post("/api/pair")
    async def pair(p: Pair, req: Request):
        ip = req.client.host if req.client else "?"
        if auth.blocked(ip):
            raise fail("محاولات كثيرة، انتظر 15 دقيقة", "Too many attempts, wait 15 minutes", 429)
        token = auth.pair(p.code, p.device)
        if not token:
            auth.fail(ip)
            raise fail("رمز الربط غير صحيح أو منتهي. أنشئ رمزًا جديدًا من السيرفر", "Pairing code is wrong or expired. Create a new one on the server", 403)
        eng.audit(f"تم ربط جهاز: {p.device}", f"Device paired: {p.device}")
        return {"token": token, "version": __version__}

    # -- state ---------------------------------------------------------------------------------
    @app.get("/api/state")
    async def state(_=U):
        return await eng.state()

    @app.get("/api/schema")
    async def schema(_=U):
        return {**config.schema(), "brokers": BROKERS, "version": __version__}

    @app.get("/api/candles")
    async def candles(symbol: str, timeframe: str = "M15", limit: int = 200, _=U):
        v = eng.venue
        if timeframe not in TF_SECONDS or not v:
            raise fail("غير متاح", "Not available")
        b = await v.bars(symbol, timeframe, min(max(limit, 20), 500))
        return {"symbol": symbol, "timeframe": timeframe, "rows": [[int(b.t[i]), float(b.o[i]), float(b.h[i]), float(b.l[i]), float(b.c[i])] for i in range(len(b))]}

    @app.get("/api/equity")
    async def equity(days: float = 7, _=U):
        rows = db.all("SELECT ts, equity FROM equity WHERE venue=? AND ts>? ORDER BY ts", eng.vid(eng.venue) if eng.venue else "", time.time() - days * 86400)
        return [[r["ts"], r["equity"]] for r in rows[::max(1, len(rows) // 300)]]

    @app.get("/api/trades")
    async def trades(before: int = 2**62, limit: int = 50, _=U):
        rows = db.all("SELECT * FROM trades WHERE venue=? AND status IN ('closed','rejected') AND id<? ORDER BY id DESC LIMIT ?",
                      eng.vid(eng.venue) if eng.venue else "", before, min(limit, 200))
        for r in rows:
            r["reasons"] = json.loads(r["reasons"] or "[]")
        return rows

    @app.get("/api/signals")
    async def signals(limit: int = 50, _=U):
        rows = db.all("SELECT * FROM signals WHERE venue=? ORDER BY id DESC LIMIT ?", eng.venue_id, min(limit, 200))
        for r in rows:
            r["reasons"] = json.loads(r["reasons"] or "[]")
        return rows

    @app.get("/api/events")
    async def events(after: int = 0, limit: int = 100, _=U):
        rows = db.all("SELECT * FROM events WHERE id>? ORDER BY id DESC LIMIT ?", after, min(limit, 300))
        for r in rows:
            r["data"] = json.loads(r["data"] or "{}")
        return rows

    # -- control -------------------------------------------------------------------------------
    @app.post("/api/start")
    async def start(_=U):
        v = eng.venue
        if not eng.symbols:
            raise fail("اختر أصلًا واحدًا على الأقل", "Choose at least one instrument")
        if eng.is_fast and eng.settings["mode"] == "semi":
            raise fail("الأسلوب السريع يعمل في الوضع الآلي أو التجريبي فقط", "Fast style works only in auto or paper mode")
        if not eng.is_fast and not any(s["enabled"] for s in eng.settings["strategies"].values()):
            raise fail("فعّل استراتيجية واحدة على الأقل", "Enable at least one strategy")
        if eng.live and not eng.live_gate()["ok"]:
            raise fail("شروط التداول على الحساب غير مكتملة", "Live trading conditions are not met")
        if v and eng._risk_state(v).get("emergency"):
            raise fail("أعد ضبط زر الطوارئ أولًا", "Reset the emergency stop first", 409)
        eng.set_running(True)
        return {"ok": True}

    @app.post("/api/stop")
    async def stop(p: Stop, _=U):
        eng.set_running(False)
        return await eng.close_all(eng.venue, "manual") if p.close and eng.venue else {"ok": True}

    @app.post("/api/emergency")
    async def emergency(p: Emergency, _=U):
        if p.close not in ("none", "bot", "all"):
            raise fail("خيار غير معروف", "Unknown option")
        return await eng.emergency(p.close)

    @app.post("/api/emergency/reset")
    async def emergency_reset(_=U):
        if eng.venue:
            eng._set_risk(eng.venue, emergency=False)
        eng.audit("أُلغي وضع الطوارئ", "Emergency stop reset")
        return {"ok": True}

    @app.post("/api/trades/{tid}/close")
    async def close_trade(tid: int, _=U):
        v = eng.venue
        t = db.one("SELECT * FROM trades WHERE id=? AND status='open' AND venue=?", tid, eng.vid(v) if v else "")
        if not t:
            raise fail("الصفقة ليست مفتوحة", "Trade is not open", 404)
        return await eng.close_trade(v, t, "manual")

    @app.post("/api/signals/{sid}/approve")
    async def approve(sid: int, _=U):
        return await eng.approve(sid)

    @app.post("/api/signals/{sid}/reject")
    async def reject(sid: int, _=U):
        db.run("UPDATE signals SET status='rejected' WHERE id=? AND status='pending'", sid)
        return {"ok": True}

    @app.get("/api/live-gate")
    async def gate(_=U):
        return eng.live_gate()

    @app.post("/api/mode")
    async def mode(p: Mode, _=U):
        if p.mode not in ("paper", "semi", "auto"):
            raise fail("وضع غير معروف", "Unknown mode")
        old = eng.settings["mode"]
        if p.mode != "paper":
            g = eng.live_gate()
            if not g["ok"]:
                bad = next(c for c in g["checks"] if not c["ok"])
                raise fail("غير متاح بعد: " + bad["ar"], "Not available yet: " + bad["en"], 409)
            if old == "paper" and p.confirm.strip().upper() not in ("CONFIRM", "أوافق", "اوافق"):
                raise fail("اكتب كلمة التأكيد", "Type the confirmation word", 428)
        if (old == "paper") != (p.mode == "paper"):
            eng.set_running(False)                        # switching money type always needs a fresh START
            eng._last_bar.clear()
        eng.settings["mode"] = p.mode
        eng.save_settings()
        eng.audit(f"تغيير وضع التشغيل إلى {p.mode}", f"Mode changed to {p.mode}")
        return {"ok": True}

    # -- settings ------------------------------------------------------------------------------
    @app.get("/api/settings")
    async def get_settings(_=U):
        return eng.settings

    @app.put("/api/settings")
    async def put_settings(req: Request, _=U):
        patch = await req.json()
        if not isinstance(patch, dict):
            raise fail("بيانات غير صالحة", "Invalid data")
        try:
            new = config.merge(eng.settings, patch)
        except (TypeError, ValueError, AttributeError) as e:
            if isinstance(e, config.SettingsError):
                raise
            raise fail("قيمة غير صالحة", "Invalid value", 422) from e
        if new["paper_feed"] == "broker" and not eng.broker:
            raise fail("اربط حساب التداول أولًا", "Connect a trading account first")
        if new["paper_feed"] != eng.settings["paper_feed"] and db.one("SELECT id FROM trades WHERE venue='paper' AND status='open'"):
            raise fail("أغلق الصفقات التجريبية المفتوحة قبل تغيير مصدر الأسعار", "Close open paper trades before changing the price source", 409)
        eng.settings = new
        eng.save_settings()
        eng._pick_paper_feed()
        eng._apply_spreads()
        eng._last_bar.clear()
        eng.recheck_gate()
        eng.audit("تغيير الإعدادات", "Settings changed", patch=patch)
        return eng.settings

    @app.post("/api/paper/reset")
    async def paper_reset(p: PaperReset, _=U):
        eng.paper.reset(p.balance)
        eng.settings["paper"]["start_balance"] = p.balance
        eng.save_settings()
        db.run("UPDATE trades SET status='rejected', error='paper reset' WHERE venue='paper' AND status IN ('open','sending')")
        db.run("DELETE FROM equity WHERE venue='paper'")
        db.set("risk:paper", {})
        eng._acc.clear()
        eng.audit(f"إعادة ضبط الحساب التجريبي إلى {p.balance:g}", f"Paper account reset to {p.balance:g}")
        return {"ok": True}

    @app.get("/api/instruments")
    async def instruments(source: str = "binance", _=U):
        src = eng.broker if source == "broker" else eng.feed
        if not src:
            raise fail("اربط حساب التداول أولًا", "Connect a trading account first")
        return await src.instruments()

    # -- broker --------------------------------------------------------------------------------
    @app.put("/api/broker")
    async def put_broker(c: BrokerCred, _=U):
        if eng.live:
            raise fail("ارجع إلى الوضع التجريبي قبل تغيير الحساب", "Switch to paper mode before changing the account", 409)
        if c.type == "exness":
            if not (c.api_key and c.private_key and c.gateway and c.account_id):
                raise fail("أكمل جميع الحقول", "Fill in every field")
            cred = dict(type="exness", label=c.label or "Exness", api_key=c.api_key, private_key=c.private_key, gateway=c.gateway, account_id=c.account_id.strip())
            eng.make_broker(cred)                          # validates key and host format
        elif c.type == "metatrader":
            if not c.token or not (c.account_id or (c.login and c.password and c.server)):
                raise fail("أكمل جميع الحقول", "Fill in every field")
            acc = c.account_id.strip() or await provision(c.token.strip(), c.login.strip(), c.password, c.server.strip(), c.platform, c.label)
            cred = dict(type="metatrader", label=c.label or "MetaTrader", token=c.token.strip(), account_id=acc, login=c.login, server=c.server)
        else:
            raise fail("نوع وسيط غير معروف", "Unknown broker type")
        if eng.broker:
            await eng.disconnect_broker()
        eng.settings["symbols"]["broker"] = []             # names differ between brokers
        eng.save_settings()
        eng.vault.put("broker", cred)
        eng.connect_broker()
        eng.audit(f"ربط حساب تداول: {cred['label']}", f"Trading account saved: {cred['label']}")
        return {"ok": True}

    @app.delete("/api/broker")
    async def delete_broker(_=U):
        if eng.broker and db.one("SELECT id FROM trades WHERE venue=? AND status IN ('open','sending')", eng.vid(eng.broker)):
            raise fail("توجد صفقات مفتوحة على هذا الحساب، أغلقها أولًا", "This account has open trades, close them first", 409)
        await eng.disconnect_broker()
        eng.vault.drop("broker")
        eng.audit("حذف بيانات حساب التداول", "Trading account removed")
        return {"ok": True}

    # -- lab -----------------------------------------------------------------------------------
    @app.post("/api/backtests")
    async def backtest(p: Backtest, _=U):
        if p.timeframe not in TF_SECONDS or p.strategy not in (*STRATEGIES, "fast") or p.source not in ("binance", "broker"):
            raise fail("اختيار غير صالح", "Invalid choice")
        if db.one("SELECT id FROM backtests WHERE status='running'"):
            raise fail("يوجد اختبار قيد التنفيذ", "A backtest is already running", 409)
        bid = db.insert("backtests", ts=time.time(), status="running", symbol=p.symbol, tf="S1" if p.strategy == "fast" else p.timeframe, strategy=p.strategy,
                        params=json.dumps(eng.fast_rule() if p.strategy == "fast" else eng.settings["strategies"][p.strategy]["params"]), feed=p.source)
        spawn(eng.run_backtest(bid, p.symbol, p.timeframe, p.strategy, p.bars, p.source == "broker"))
        return {"id": bid}

    @app.get("/api/backtests")
    async def backtests(_=U):
        rows = db.all("SELECT * FROM backtests ORDER BY id DESC LIMIT 60")
        for r in rows:
            res = json.loads(r.pop("result") or "null")
            r["params"], r["error"] = json.loads(r["params"]), json.loads(r["error"]) if (r["error"] or "").startswith("{") else r["error"]
            r["summary"] = res and ({"oos": res["late"]} if res.get("kind") == "fast" else {"oos": res["out_of_sample"]})
            if isinstance(r["error"], str):
                r["error"] = {"ar": "انقطع الاختبار", "en": r["error"]}
        return rows

    @app.get("/api/backtests/{bid}")
    async def backtest_one(bid: int, _=U):
        r = db.one("SELECT * FROM backtests WHERE id=?", bid)
        if not r or not r["result"]:
            raise fail("غير موجود", "Not found", 404)
        return json.loads(r["result"])

    @app.get("/api/proposals")
    async def proposals(_=U):
        rows = db.all("SELECT * FROM proposals WHERE status='open' ORDER BY id DESC LIMIT 20")
        for r in rows:
            r["patch"] = json.loads(r["patch"])
        return rows

    @app.post("/api/proposals/{pid}/{action}")
    async def proposal(pid: int, action: str, _=U):
        p = db.one("SELECT * FROM proposals WHERE id=? AND status='open'", pid)
        if not p or action not in ("approve", "reject"):
            raise fail("غير موجود", "Not found", 404)
        if action == "approve":
            eng.settings = config.merge(eng.settings, json.loads(p["patch"]))
            eng.save_settings()
            eng.recheck_gate()
            eng.audit("تطبيق اقتراح بموافقتك", "Suggestion applied with your approval", patch=json.loads(p["patch"]))
        db.update("proposals", pid, status="approved" if action == "approve" else "rejected")
        return {"ok": True}

    # -- devices -------------------------------------------------------------------------------
    @app.get("/api/devices")
    async def devices(me=U):
        return [dict(id=d["id"], name=d["name"], created=d["created"], last_seen=d["last_seen"], me=d["id"] == me["id"])
                for d in db.all("SELECT * FROM devices WHERE revoked=0 ORDER BY id")]

    @app.delete("/api/devices/{did}")
    async def revoke(did: int, _=U):
        db.update("devices", did, revoked=1)
        eng.audit("إلغاء ربط جهاز", "Device removed")
        return {"ok": True}

    # -- live stream ---------------------------------------------------------------------------
    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        ip = sock.client.host if sock.client else "?"
        dev = None if auth.blocked(ip) else auth.check(sock.headers.get("authorization"))
        if not dev:
            auth.fail(ip)
            await sock.close(4401)
            return
        await sock.accept()
        q: asyncio.Queue = asyncio.Queue(200)
        eng.listeners.add(q)

        async def push():
            last = 0.0
            while True:
                if time.time() - last >= 2:
                    if not auth.check(sock.headers.get("authorization")):
                        await sock.close(4401)
                        return
                    await sock.send_text(json.dumps({"type": "state", "state": await eng.state()}, ensure_ascii=False))
                    last = time.time()
                try:
                    await sock.send_text(json.dumps(await asyncio.wait_for(q.get(), 1), ensure_ascii=False))
                except asyncio.TimeoutError:
                    pass

        t = asyncio.create_task(push())
        try:
            while True:
                await sock.receive_text()
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            t.cancel()
            eng.listeners.discard(q)

    return app


def main():
    import uvicorn

    from .security import ensure_cert
    logging.basicConfig(level=os.environ.get("HB_LOG", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)   # request URLs are not logged
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    key, crt, _ = ensure_cert(config.DATA_DIR)
    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.environ.get("HB_PORT", "8443")), ssl_keyfile=str(key), ssl_certfile=str(crt),
                log_level="warning", server_header=False, ws_ping_interval=25, ws_ping_timeout=25, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()
