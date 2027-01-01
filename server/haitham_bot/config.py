"""User settings: defaults, limits and validation. Hard limits cannot be exceeded from the app."""
from __future__ import annotations

import copy
import os
from pathlib import Path

from .models import TF_SECONDS
from .strategies import PARAM_LIMITS, STRATEGIES, params_for

DATA_DIR = Path(os.environ.get("HB_DATA", "./data"))
TZ_OFFSET = int(float(os.environ.get("HB_TZ_OFFSET", "3")) * 3600)   # trading-day boundary (default Aden, UTC+3)

DEFAULTS = {
    "style": "fast",                       # fast (seconds) | candles (closed-candle strategies)
    "mode": "paper",                       # paper | semi | auto
    "paper_feed": "binance",               # binance | broker (prices used for paper trading)
    "timeframe": "H4",                     # small timeframes lost to costs in every test we ran
    "symbols": {"binance": ["BTCUSD", "XAUUSD"], "broker": []},
    "fast": {"lot": 0.01, "target_pct": 0.34, "stop_pct": 0.18, "max_positions": 4, "gap_s": 5, "window_s": 30, "power": 2.0,
             "hold_s": 3600, "follow": True, "session_target": 0.0, "session_loss": 50.0},
    "strategies": {n: {"enabled": n in ("trend", "breakout"), "params": dict(s["params"])} for n, s in STRATEGIES.items()},
    "risk": {
        "risk_pct": 0.5, "max_daily_loss_pct": 2.0, "max_weekly_loss_pct": 5.0, "max_open": 3, "max_per_symbol": 1,
        "max_total_risk_pct": 2.0, "max_leverage": 5.0, "max_lot": 1.0, "min_strength": 60,
        "max_spread_pct_of_stop": 15.0, "max_consecutive_losses": 3, "cooldown_minutes": 60,
        "close_on_limit": True, "news_filter": True, "news_before_min": 30, "news_after_min": 30,
        "allow_buy": True, "allow_sell": True, "intraday_close": False, "session_target": 0.0,
    },
    "manage": {
        "breakeven": True, "breakeven_r": 1.0, "partial": True, "partial_r": 1.0, "partial_pct": 50.0,
        "trailing": True, "trail_start_r": 1.5, "trail_atr": 2.0,
    },
    "paper": {"start_balance": 1000.0, "slippage_pct": 0.01, "btc_spread": 18.0, "gold_spread": 0.25},
    "notify": {"open": True, "close": True, "signal": True, "risk": True, "connection": True, "error": True},
}

# (min, max) enforced on the server, whatever the app or the analyst module sends.
LIMITS = {
    "risk": dict(risk_pct=(0.05, 3), max_daily_loss_pct=(0.5, 10), max_weekly_loss_pct=(1, 20), max_open=(1, 10),
                 max_per_symbol=(1, 3), max_total_risk_pct=(0.1, 6), max_leverage=(0.5, 50), max_lot=(0.01, 100),
                 min_strength=(0, 100), max_spread_pct_of_stop=(1, 50), max_consecutive_losses=(1, 10),
                 cooldown_minutes=(0, 1440), news_before_min=(0, 240), news_after_min=(0, 240),
                 session_target=(0, 1e7)),
    "manage": dict(breakeven_r=(0.3, 5), partial_r=(0.3, 5), partial_pct=(10, 90), trail_start_r=(0.3, 10),
                   trail_atr=(0.5, 10)),
    "paper": dict(start_balance=(10, 1e7), slippage_pct=(0, 1), btc_spread=(0, 500), gold_spread=(0, 10)),
    "fast": dict(lot=(0.01, 100), target_pct=(0.005, 5), stop_pct=(0.005, 5), max_positions=(1, 10), gap_s=(1, 600), window_s=(3, 120),
                 power=(1, 10), hold_s=(10, 14400), session_target=(0, 1e7), session_loss=(1, 1e7)),
}
INT_KEYS = {"max_positions", "gap_s", "window_s", "hold_s", "max_open", "max_per_symbol", "min_strength", "max_consecutive_losses", "cooldown_minutes",
            "news_before_min", "news_after_min"}


class SettingsError(ValueError):
    def __init__(self, ar: str, en: str):
        super().__init__(en)
        self.ar, self.en = ar, en


def merge(current: dict, patch: dict) -> dict:
    """Applies a partial update and returns a fully validated settings dict. Unknown keys are refused."""
    out = copy.deepcopy(current)
    for key, val in patch.items():
        if key == "mode":
            raise SettingsError("غيّر وضع التشغيل من زر الوضع", "Use the mode endpoint")
        if key == "style":
            if val not in ("fast", "candles"):
                raise SettingsError("أسلوب غير معروف", "Unknown style")
            out[key] = val
        elif key == "paper_feed":
            if val not in ("binance", "broker"):
                raise SettingsError("مصدر أسعار غير معروف", "Unknown price source")
            out[key] = val
        elif key == "timeframe":
            if val not in TF_SECONDS:
                raise SettingsError("إطار زمني غير مدعوم", "Unsupported timeframe")
            out[key] = val
        elif key == "symbols":
            for venue, syms in val.items():
                if venue not in ("binance", "broker") or not isinstance(syms, list):
                    raise SettingsError("قائمة أصول غير صالحة", "Invalid symbol list")
                syms = list(dict.fromkeys(str(s).strip()[:40] for s in syms if str(s).strip()))
                if len(syms) > 12:
                    raise SettingsError("الحد الأقصى 12 أصلًا", "At most 12 instruments")
                out["symbols"][venue] = syms
        elif key == "strategies":
            for name, cfg in val.items():
                if name not in STRATEGIES:
                    raise SettingsError(f"استراتيجية غير معروفة: {name}", f"Unknown strategy: {name}")
                cur = out["strategies"][name]
                if "enabled" in cfg:
                    cur["enabled"] = bool(cfg["enabled"])
                if "params" in cfg:
                    cur["params"] = params_for(name, {**cur["params"], **cfg["params"]})
        elif key in ("risk", "manage", "paper", "notify", "fast"):
            for k, v in val.items():
                if k not in out[key]:
                    raise SettingsError(f"إعداد غير معروف: {k}", f"Unknown setting: {k}")
                if isinstance(DEFAULTS[key][k], bool):
                    out[key][k] = bool(v)
                    continue
                v = float(v)
                lo, hi = LIMITS[key][k]
                if not lo <= v <= hi:
                    raise SettingsError(f"القيمة {v:g} خارج الحد المسموح ({lo:g} – {hi:g})",
                                        f"{k}={v:g} is outside {lo:g}..{hi:g}")
                out[key][k] = int(v) if k in INT_KEYS else v
        else:
            raise SettingsError(f"إعداد غير معروف: {key}", f"Unknown setting: {key}")
    if out["risk"]["max_weekly_loss_pct"] < out["risk"]["max_daily_loss_pct"]:
        raise SettingsError("حد الخسارة الأسبوعي يجب ألا يقل عن اليومي", "Weekly loss limit must be >= daily limit")
    return out


def load(stored: dict | None) -> dict:
    """Stored settings overlaid on the defaults, so new options appear after an update."""
    out = copy.deepcopy(DEFAULTS)
    for k, v in (stored or {}).items():
        if k not in out:
            continue
        if k == "strategies":
            for n, cfg in v.items():
                if n in out[k]:
                    out[k][n] = {"enabled": bool(cfg.get("enabled")), "params": params_for(n, cfg.get("params"))}
        elif isinstance(out[k], dict):
            out[k].update({a: b for a, b in v.items() if a in out[k]})
        else:
            out[k] = v
    return out


# "video": the behaviour seen in the user's clip. "tested": the setting that did best in tools/fast_study.py (gold, 40 days).
FAST_PRESETS = {
    "video": dict(target_pct=0.03, stop_pct=0.06, max_positions=4, gap_s=5, window_s=10, power=2.5, hold_s=120, follow=True),
    "tested": {k: DEFAULTS["fast"][k] for k in ("target_pct", "stop_pct", "max_positions", "gap_s", "window_s", "power", "hold_s", "follow")},
}
FAST_RULE = tuple(FAST_PRESETS["video"])          # the fields that define the strategy (what a test result belongs to)


def schema() -> dict:
    """Limits and texts the app needs to draw the settings screens."""
    return {"limits": LIMITS, "param_limits": PARAM_LIMITS, "timeframes": list(TF_SECONDS), "fast_presets": FAST_PRESETS,
            "strategies": {n: {k: s[k] for k in ("ar", "en", "desc_ar", "desc_en")} | {"defaults": s["params"]}
                           for n, s in STRATEGIES.items()}}
