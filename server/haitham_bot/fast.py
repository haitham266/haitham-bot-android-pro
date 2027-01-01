"""Fast scalping: several small trades in the direction of (or against) a sudden move, closed within seconds or minutes.

The rule works on ONE PRICE PER SECOND. The live engine feeds it the last seconds; the tester feeds it
days of real one-second prices. Same function, so the test describes what will actually be traded.
"""
from __future__ import annotations

import math
import numpy as np

WARMUP = 300          # seconds of prices needed before the first signal


def signals(mid: np.ndarray, window: int, power: float, follow: bool = True) -> np.ndarray:
    """+1 buy, -1 sell, 0 nothing. A move counts when it is ``power`` times larger than usual for ``window`` seconds."""
    n = len(mid)
    out = np.zeros(n, dtype=np.int8)
    if n <= WARMUP:
        return out
    step = np.abs(np.diff(mid, prepend=mid[:1]))
    cs = np.insert(np.cumsum(step * step), 0, 0.0)
    i = np.arange(WARMUP, n)
    usual = np.sqrt((cs[i + 1] - cs[i + 1 - WARMUP]) / WARMUP) * math.sqrt(window)     # typical move over the window
    move = mid[i] - mid[i - window]
    last = mid[i] - mid[i - max(1, window // 3)]                                       # still going, not fading
    hot = (np.abs(move) >= power * usual) & (usual > 0) & (move * last > 0)
    s = np.sign(move) * hot
    out[i] = s if follow else -s
    return out


def simulate(o, h, l, c, sig, spread: float, target: float, stop: float, hold: int, gap: int, max_pos: int,
             slip: float = 0.0, a: int = 0, b: int | None = None) -> np.ndarray:
    """Net result of every trade, in price units. o/h/l/c are mid prices per second.

    Entry is at the next second's open. The full spread is paid. If one second touches both levels, it is a loss.
    """
    b = min(b or len(c), len(c))
    idx = np.flatnonzero(sig[a:b]) + a
    res, open_until, side_now, next_ok = [], [], 0, 0
    half = spread / 2
    for i in idx.tolist():
        e = i + 1
        if e >= b or i < next_ok:
            continue
        open_until = [x for x in open_until if x > i]
        s = int(sig[i])
        if open_until and (s != side_now or len(open_until) >= max_pos):
            continue
        end = min(e + hold, b - 1)
        if end <= e:
            continue
        # Work in "profit if closed now" terms for both directions.
        entry = o[e] + s * (half + slip)
        if s > 0:
            worst, best = l[e:end + 1] - half - entry, h[e:end + 1] - half - entry
        else:
            worst, best = entry - h[e:end + 1] - half, entry - l[e:end + 1] - half
        hit_s, hit_t = worst <= -stop, best >= target
        ks = int(hit_s.argmax()) if hit_s.any() else 1 << 30
        kt = int(hit_t.argmax()) if hit_t.any() else 1 << 30
        if ks <= kt and ks < 1 << 30:
            k, r = ks, -stop - slip
        elif kt < 1 << 30:
            k, r = kt, target
        else:
            k, r = end - e, s * (c[end] - entry) - half - slip
        res.append((e, e + k, s, r))
        open_until.append(e + k)
        side_now, next_ok = s, i + gap
    return np.array(res, dtype=float).reshape(-1, 4)


def summary(res: np.ndarray, money: float = 1.0) -> dict:
    """money: account value of a 1.0 price move for the chosen lot."""
    p = res[:, 3] * money if len(res) else np.zeros(0)
    eq = np.concatenate([[0.0], np.cumsum(p)])
    loss = -p[p < 0].sum()
    return {"trades": len(p), "net": round(float(p.sum()), 2), "win_rate": round(float((p > 0).mean() * 100), 1) if len(p) else 0.0,
            "average": round(float(p.mean()), 4) if len(p) else 0.0, "profit_factor": round(float(p[p > 0].sum() / loss), 2) if loss > 0 else None,
            "max_drawdown": round(float((np.maximum.accumulate(eq) - eq).max()), 2)}
