"""Honest study of fast scalping on REAL one-second prices (Binance public archive).
Settings are chosen on the first 60% of the days and judged on the last 40%, which they never saw."""
import datetime as dt, io, itertools, sys, zipfile
from pathlib import Path
import httpx, numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from haitham_bot import fast
H = httpx.Client(timeout=120, follow_redirects=True)
BASE = "https://data.binance.vision/data/"


def get(url):
    r = H.get(BASE + url)
    if r.status_code != 200:
        return None
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return z.read(z.namelist()[0])


def btc(d):
    raw = get(f"spot/daily/klines/BTCUSDT/1s/BTCUSDT-1s-{d}.zip")
    if raw is None: return None
    a = np.loadtxt(io.BytesIO(raw), delimiter=",", usecols=(1, 2, 3, 4)); return a.T


def gold(d):
    raw = get(f"futures/um/daily/aggTrades/XAUUSDT/XAUUSDT-aggTrades-{d}.zip")
    if raw is None: return None
    rows = np.loadtxt(io.BytesIO(raw), delimiter=",", usecols=(1, 5), skiprows=1)
    s = (rows[:, 1] // 1000 % 86400).astype(int); p = rows[:, 0]
    first = np.flatnonzero(np.diff(s, prepend=-1)); last = np.append(first[1:], len(s)) - 1; sec = s[first]
    full = np.searchsorted(sec, np.arange(86400), side="right") - 1; full[full < 0] = 0
    c = p[last][full]; o, h, l = c.copy(), c.copy(), c.copy()
    o[sec], h[sec], l[sec] = p[first], np.maximum.reduceat(p, first), np.minimum.reduceat(p, first)
    return np.array([o, h, l, c])


def study(name, loader, days, spreads, unit, lot_value):
    today = dt.date.today(); data = []
    for k in range(2, days + 12):
        x = loader((today - dt.timedelta(days=k)).isoformat())
        if x is not None: data.append(x)
        if len(data) == days: break
    data.reverse(); px = float(data[-1][3][-1]); cut = int(len(data) * .6)
    print(f"\n### {name}: {len(data)} days, last price {px:.2f}, median 1-minute move {np.median([np.median(np.abs(d[3][60::60]-d[3][:-60:60])) for d in data]):.2f}", flush=True)
    cache = {}
    def run(part, w, pw, fo, sp, tg, st, hold, gap=5, mp=4):
        out = []
        for i, d in part:
            key = (i, w, pw)
            if key not in cache: cache[key] = fast.signals(d[3], w, pw)
            out.append(fast.simulate(*d, cache[key] if fo else -cache[key], sp, tg * unit, st * unit, hold, gap, mp, slip=.05 * sp))
        return fast.summary(np.concatenate(out), lot_value)
    train, test = list(enumerate(data))[:cut], list(enumerate(data))[cut:]
    print("video style (target 1, stop 2, hold 2 min, follow):")
    for sp in spreads: print("  spread", sp, run(train + test, 10, 2.5, True, sp, 1, 2, 120), flush=True)
    for sp in spreads:
        rows = []
        for w, pw, fo, (tg, st, hold) in itertools.product((10, 30, 90), (2.0, 3.5, 5.0), (True, False), ((1, 2, 120), (2, 2, 300), (4, 4, 900), (8, 5, 1800), (15, 8, 3600))):
            r = run(train, w, pw, fo, sp, tg, st, hold)
            if r["trades"] >= 60: rows.append((r["net"], (w, pw, fo, tg, st, hold), r))
        rows.sort(key=lambda x: -x[0]); good = sum(x[0] > 0 for x in rows)
        print(f"spread {sp}: {good}/{len(rows)} settings profitable in training; best five then judged on unseen days")
        for net, p, r in rows[:5]:
            t = run(test, *p[:3], sp, *p[3:]); print("   ", p, "train", r["net"], r["profit_factor"], r["trades"], "| UNSEEN", t, flush=True)


study("BTCUSD 0.08 lot", btc, 40, (1.5, 9, 18), 15.0, .08)
study("XAUUSD 0.08 lot", gold, 40, (0.1, 0.25), 0.8, 8.0)
