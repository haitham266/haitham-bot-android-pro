"""End-to-end check against a running container using REAL public prices. Places paper trades only."""
import json, re, subprocess, time
import httpx

out = subprocess.run(["docker", "exec", "haitham-bot", "python", "-m", "haitham_bot.pair"], capture_output=True, text=True, check=True).stdout
import base64
raw = re.search(r"HB1\.(\S+)", out).group(1)
p = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
c = httpx.Client(base_url=f"https://127.0.0.1:{p['p']}", verify=False, timeout=60)
c.headers["authorization"] = "Bearer " + c.post("/api/pair", json={"code": p["c"], "device": "ci"}).json()["token"]
c.put("/api/settings", json={"symbols": {"binance": ["BTCUSDT", "PAXGUSDT"]}, "timeframe": "M5", "style": "candles"}).raise_for_status()
c.post("/api/start").raise_for_status()
for _ in range(30):
    s = c.get("/api/state").json()
    if s["feed_ok"] and len(s["market"]) == 2 and len(s["prices"]) == 2:      # quiet markets quote a few seconds later
        break
    time.sleep(2)
for m in s["market"]:                                  # last 5-minute close must agree with the live quote
    assert m["tf"] == "M5" and abs(m["price"] / s["prices"][m["symbol"]]["bid"] - 1) < .02, (m, s["prices"])
print("prices", s["prices"]); print("market", [(m["symbol"], m["en"], m["price"]) for m in s["market"]]); print("account", s["account"], "news", s["news"])
assert s["feed_ok"] and len(s["market"]) == 2 and s["account"]["equity"] == 1000, s
c.put("/api/settings", json={"symbols": {"binance": ["BTCUSD", "XAUUSD"]}}).raise_for_status()
for preset in ("video", "tested"):
    c.put("/api/settings", json={"fast": c.get("/api/schema").json()["fast_presets"][preset]}).raise_for_status()
    for sym in ("BTCUSD", "XAUUSD"):
        bid = c.post("/api/backtests", json={"symbol": sym, "timeframe": "M5", "strategy": "fast"}).json()["id"]
        while (r := c.get("/api/backtests").json()[0])["status"] == "running":
            time.sleep(1)
        assert r["status"] == "done", r
        x = c.get(f"/api/backtests/{bid}").json(); print("fast", preset, sym, "bars", x["bars"], "spread", x["spread"], "target$", round(x["target_money"], 2), x["all"], "passed", x["verdict"]["passed"])
print("fast prices", c.get("/api/state").json()["prices"])
c.put("/api/settings", json={"symbols": {"binance": ["BTCUSDT", "PAXGUSDT"]}}).raise_for_status()
for sym in ("BTCUSDT", "PAXGUSDT"):
    for tf in ("H4",):
        for st in ("trend", "breakout", "bounce", "scalp", "price_action"):
            bid = c.post("/api/backtests", json={"symbol": sym, "timeframe": tf, "strategy": st, "bars": 20000 if tf == "H1" else 12000}).json()["id"]
            while (r := c.get("/api/backtests").json()[0])["status"] == "running":
                time.sleep(1)
            assert r["status"] == "done", r
            x = c.get(f"/api/backtests/{bid}").json(); o, w = x["out_of_sample"], x["walk_forward"]
            print(f"{sym} {tf} {st:12} bars={x['bars']} oos_trades={o['trades']} pf={o['profit_factor']} ret={o['return_pct']}% dd={o['max_drawdown_pct']}% wf={w['expectancy_r']}R luck={x['luck']} passed={x['verdict']['passed']}")
for t in c.get("/api/state").json()["open"]:
    print("open", t["symbol"], t["side"], t["entry"], "sl", t["sl"], "tp", t["tp"], "floating", t["profit"], "close ->", c.post(f"/api/trades/{t['id']}/close").json())
for t in c.get("/api/trades").json():
    print("closed", t["symbol"], t["exit"], t["pnl"], t["r"], t["exit_reason"])
subprocess.run(["docker", "restart", "haitham-bot"], check=True); time.sleep(12)
s = c.get("/api/state").json(); print("after restart running =", s["running"], "account", s["account"]); assert s["running"]
print(subprocess.run(["docker", "stats", "--no-stream", "--format", "RAM {{.MemUsage}}", "haitham-bot"], capture_output=True, text=True).stdout)
print("events", [e["en"] for e in c.get("/api/events").json()][:12])
