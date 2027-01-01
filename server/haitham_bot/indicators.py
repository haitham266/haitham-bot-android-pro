"""Technical indicators. Every value at index i uses candles 0..i only (no look-ahead)."""
from __future__ import annotations

from dataclasses import dataclass
import numpy as np

from .models import Bars, HTF_OF, TF_SECONDS


def _ewm(x: np.ndarray, alpha: float) -> np.ndarray:
    out = np.empty(len(x))
    if not len(x):
        return out
    s = float(x[0])
    vals = x.tolist()
    res = [0.0] * len(vals)
    for i, v in enumerate(vals):
        s += alpha * (v - s)
        res[i] = s
    out[:] = res
    return out


def ema(x, n):
    return _ewm(np.asarray(x, float), 2 / (n + 1))


def wilder(x, n):
    return _ewm(np.asarray(x, float), 1 / n)


def sma(x, n):
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        cs = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def rolling(x, n, fn):
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        out[n - 1:] = fn(np.lib.stride_tricks.sliding_window_view(x, n), axis=1)
    return out


def shift(x, k=1, fill=np.nan):
    out = np.full(len(x), fill, dtype=float)
    if len(x) > k:
        out[k:] = x[:-k]
    return out


def rsi(c, n=14):
    d = np.diff(c, prepend=c[:1])
    up, dn = wilder(np.maximum(d, 0), n), wilder(np.maximum(-d, 0), n)
    total = up + dn
    return np.where(total > 0, 100 * up / np.where(total > 0, total, 1), 50.0)


def true_range(b: Bars):
    pc = shift(b.c, 1)
    pc[:1] = b.c[:1]
    return np.maximum(b.h - b.l, np.maximum(np.abs(b.h - pc), np.abs(b.l - pc)))


def adx(b: Bars, n=14):
    up = np.diff(b.h, prepend=b.h[:1])
    dn = -np.diff(b.l, prepend=b.l[:1])
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = np.maximum(wilder(true_range(b), n), 1e-12)
    pdi, mdi = 100 * wilder(pdm, n) / tr, 100 * wilder(mdm, n) / tr
    s = pdi + mdi
    dx = np.where(s > 0, 100 * np.abs(pdi - mdi) / np.where(s > 0, s, 1), 0.0)
    return wilder(dx, n), pdi, mdi


def vwap_daily(b: Bars):
    """Session VWAP, re-anchored each UTC day. NaN when the source has no volume."""
    tp = (b.h + b.l + b.c) / 3
    day = b.t // 86400
    start = np.zeros(len(b), dtype=int)
    new = np.flatnonzero(np.diff(day, prepend=day[:1] - 1))
    for i, s in enumerate(new):
        start[s: new[i + 1] if i + 1 < len(new) else len(b)] = s
    cpv = np.insert(np.cumsum(tp * b.v), 0, 0.0)
    cv = np.insert(np.cumsum(b.v), 0, 0.0)
    i = np.arange(len(b))
    vol = cv[i + 1] - cv[start]
    return np.where(vol > 0, (cpv[i + 1] - cpv[start]) / np.where(vol > 0, vol, 1), np.nan)


def swing_levels(b: Bars, k=5):
    """Last confirmed swing high (resistance) and swing low (support).

    A swing needs k candles on each side, so it only becomes known k candles later.
    """
    n = len(b)
    res, sup = np.full(n, np.nan), np.full(n, np.nan)
    w = 2 * k + 1
    if n < w:
        return sup, res
    mx, mn = rolling(b.h, w, np.max), rolling(b.l, w, np.min)
    last_r = last_s = np.nan
    for i in range(w - 1, n):
        if b.h[i - k] == mx[i]:
            last_r = b.h[i - k]
        if b.l[i - k] == mn[i]:
            last_s = b.l[i - k]
        res[i], sup[i] = last_r, last_s
    return sup, res


def htf_trend(b: Bars, tf: str):
    """Trend of the higher timeframe (+1/0/-1), from COMPLETED higher-timeframe candles only."""
    out = np.zeros(len(b))
    htf = HTF_OF.get(tf)
    if not htf or len(b) < 50:
        return out
    step, base = TF_SECONDS[htf], TF_SECONDS[tf]
    bucket = b.t // step
    last = np.flatnonzero(np.diff(bucket, append=bucket[-1] + 1))     # last candle of each bucket
    closes = b.c[last]
    fast, slow = ema(closes, 21), ema(closes, 50)
    trend = np.where((fast > slow) & (closes > slow), 1, np.where((fast < slow) & (closes < slow), -1, 0))
    trend[:30] = 0                                                    # not enough history yet
    bucket_end = (bucket[last] + 1) * step
    idx = np.searchsorted(bucket_end, b.t + base, side="right") - 1   # completed when candle i closes
    ok = idx >= 0
    out[ok] = trend[idx[ok]]
    return out


@dataclass(slots=True)
class Features:
    bars: Bars
    ema9: np.ndarray
    ema21: np.ndarray
    ema50: np.ndarray
    ema200: np.ndarray
    rsi: np.ndarray
    macd_hist: np.ndarray
    atr: np.ndarray
    atr_rel: np.ndarray
    adx: np.ndarray
    pdi: np.ndarray
    mdi: np.ndarray
    vwap: np.ndarray
    vol_ratio: np.ndarray
    has_volume: bool
    support: np.ndarray
    resistance: np.ndarray
    bb_up: np.ndarray
    bb_dn: np.ndarray
    bull: np.ndarray
    bear: np.ndarray
    htf: np.ndarray


def candle_patterns(b: Bars, atr):
    """Bullish / bearish engulfing and pin-bar candles of meaningful size."""
    body, rng = np.abs(b.c - b.o), np.maximum(b.h - b.l, 1e-12)
    po, pc = shift(b.o), shift(b.c)
    big = rng > 0.7 * atr
    lower, upper = np.minimum(b.o, b.c) - b.l, b.h - np.maximum(b.o, b.c)
    engulf_up = (b.c > b.o) & (pc < po) & (b.c >= po) & (b.o <= pc)
    engulf_dn = (b.c < b.o) & (pc > po) & (b.c <= po) & (b.o >= pc)
    pin_up = (lower > 2 * body) & (lower > 0.6 * rng)
    pin_dn = (upper > 2 * body) & (upper > 0.6 * rng)
    return big & (engulf_up | pin_up), big & (engulf_dn | pin_dn)


def compute(b: Bars, tf: str) -> Features:
    c = b.c
    atr = wilder(true_range(b), 14)
    macd = ema(c, 12) - ema(c, 26)
    a, pdi, mdi = adx(b)
    vavg = shift(sma(b.v, 20))
    has_volume = bool(len(b) and np.count_nonzero(b.v) > 0.9 * len(b))
    vr = np.where(vavg > 0, b.v / np.where(vavg > 0, vavg, 1), 1.0)
    mid, sd = sma(c, 20), rolling(c, 20, np.std)
    sup, res = swing_levels(b)
    bull, bear = candle_patterns(b, atr)
    base = sma(atr, 100)
    return Features(b, ema(c, 9), ema(c, 21), ema(c, 50), ema(c, 200), rsi(c), macd - ema(macd, 9), atr,
                    np.where(base > 0, atr / np.where(base > 0, base, 1), 1.0), a, pdi, mdi, vwap_daily(b), vr,
                    has_volume, sup, res, mid + 2 * sd, mid - 2 * sd, bull, bear, htf_trend(b, tf))
