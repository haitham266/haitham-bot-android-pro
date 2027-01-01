"""Explainable market/performance analysis. Statistical rules, not a neural network: it only reports and
proposes. Nothing here can place orders or change a live setting; proposals wait for the user."""
from __future__ import annotations

import numpy as np

from .indicators import Features

REGIME_TEXT = {
    "trend_up": ("اتجاه صاعد", "Uptrend"), "trend_down": ("اتجاه هابط", "Downtrend"), "range": ("سوق عرضي", "Ranging"),
    "volatile": ("تذبذب مرتفع", "High volatility"), "quiet": ("سوق هادئ", "Quiet"), "unknown": ("غير محدد", "Undetermined"),
}


def regimes(f: Features) -> np.ndarray:
    out = np.full(len(f.bars), "range", dtype=object)
    out[f.atr_rel < 0.6] = "quiet"
    up = (f.adx >= 22) & (f.ema21 > f.ema50) & (f.pdi > f.mdi)
    dn = (f.adx >= 22) & (f.ema21 < f.ema50) & (f.mdi > f.pdi)
    out[up], out[dn] = "trend_up", "trend_down"
    out[f.atr_rel > 1.8] = "volatile"
    out[:120] = "unknown"
    return out


def describe(f: Features) -> dict:
    r = regimes(f)[-1]
    ar, en = REGIME_TEXT[r]
    return {"regime": r, "ar": ar, "en": en, "adx": round(float(f.adx[-1]), 1), "rsi": round(float(f.rsi[-1]), 1),
            "atr": float(f.atr[-1]), "atr_rel": round(float(np.nan_to_num(f.atr_rel[-1], nan=1)), 2), "htf": int(f.htf[-1])}


def market_anomaly(f: Features) -> dict | None:
    """A candle far larger than usual: entries on this instrument are skipped for that candle."""
    if len(f.bars) < 150:
        return None
    rng, usual = float(f.bars.h[-1] - f.bars.l[-1]), float(np.median(f.bars.h[-100:-1] - f.bars.l[-100:-1]))
    if usual > 0 and rng > 6 * usual:
        x = rng / usual
        return {"ar": f"حركة غير طبيعية: آخر شمعة أكبر من المعتاد {x:.0f} مرات", "en": f"Abnormal move: last candle is {x:.0f}x the usual size"}
    return None


def strategy_stats(trades: list[dict]) -> list[dict]:
    out = {}
    for t in trades:
        out.setdefault(t["strategy"], []).append(t)
    res = []
    for name, ts in out.items():
        pnl, r = np.array([t["pnl"] or 0 for t in ts]), np.array([t["r"] or 0 for t in ts])
        gain, loss = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
        res.append({"strategy": name, "trades": len(ts), "pnl": round(float(pnl.sum()), 2),
                    "win_rate": round(float((pnl > 0).mean() * 100), 1), "expectancy_r": round(float(r.mean()), 3),
                    "profit_factor": round(float(gain / loss), 2) if loss > 0 else None})
    return sorted(res, key=lambda x: -x["pnl"])


def proposals(stats: list[dict], settings: dict, recent: list[dict]) -> list[dict]:
    """Suggested setting changes. ``patch`` is applied only if the user approves it in the app."""
    out = []
    for s in stats:
        if settings["strategies"].get(s["strategy"], {}).get("enabled") and s["trades"] >= 20 and s["expectancy_r"] < -0.05:
            out.append({"key": f"disable:{s['strategy']}", "patch": {"strategies": {s["strategy"]: {"enabled": False}}},
                        "strategy": s["strategy"],
                        "ar": f"إيقاف الاستراتيجية: متوسط نتيجتها {s['expectancy_r']:.2f}R في {s['trades']} صفقة",
                        "en": f"Disable the strategy: average {s['expectancy_r']:.2f}R over {s['trades']} trades"})
    last = recent[:20]
    if len(last) >= 20 and sum(t["pnl"] or 0 for t in last) < 0 and settings["risk"]["risk_pct"] > 0.25:
        new = round(max(settings["risk"]["risk_pct"] / 2, 0.25), 2)
        out.append({"key": f"risk:{new}", "patch": {"risk": {"risk_pct": new}}, "strategy": "",
                    "ar": f"خفض المخاطرة لكل صفقة إلى {new}% لأن آخر 20 صفقة خاسرة إجمالًا",
                    "en": f"Lower risk per trade to {new}% because the last 20 trades lost money overall"})
    return out
