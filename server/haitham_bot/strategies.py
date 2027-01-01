"""Entry rules. Each strategy is a set of measurable conditions evaluated on closed candles.

The same ``evaluate`` is used by the backtester (whole arrays) and by the live engine (last candle),
so what is tested is what is traded. Strength is a checklist score, NOT a win probability.
"""
from __future__ import annotations

from dataclasses import dataclass
import numpy as np

from .indicators import Features, rolling, shift
from .models import BUY, SELL, Signal

WARMUP = 220  # candles required before any signal


@dataclass(slots=True)
class Setup:
    long: np.ndarray
    short: np.ndarray
    strength_long: np.ndarray
    strength_short: np.ndarray
    checks_long: list     # [(key, weight, bool array)]
    checks_short: list


TEXT = {
    "trend_ema": ("الاتجاه: EMA21 {d} EMA50", "Trend: EMA21 {e} EMA50"),
    "pullback": ("ارتداد السعر من EMA21 وإغلاقه مع الاتجاه", "Price pulled back to EMA21 and closed with the trend"),
    "adx": ("قوة الاتجاه ADX = {adx:.0f}", "Trend strength ADX = {adx:.0f}"),
    "di": ("مؤشر الاتجاه DI في صالح الصفقة", "DI lines favour the trade"),
    "macd": ("زخم MACD في صالح الصفقة", "MACD momentum favours the trade"),
    "macd_flip": ("انقلاب زخم MACD لصالح الصفقة", "MACD momentum just flipped in favour"),
    "htf": ("الإطار الزمني الأعلى في نفس الاتجاه", "Higher timeframe agrees"),
    "htf_ok": ("الإطار الزمني الأعلى لا يعارض الصفقة", "Higher timeframe does not disagree"),
    "volume": ("حجم التداول أعلى من المتوسط ({vr:.1f}×)", "Volume above average ({vr:.1f}x)"),
    "rsi_room": ("مؤشر RSI = {rsi:.0f} ولم يصل للتشبع", "RSI = {rsi:.0f}, not exhausted"),
    "break": ("إغلاق السعر خارج نطاق آخر {n} شمعة", "Close outside the last {n}-candle range"),
    "expansion": ("توسع في التذبذب ATR", "ATR volatility expanding"),
    "rsi_turn": ("خروج RSI من منطقة التشبع (RSI = {rsi:.0f})", "RSI turned out of the extreme zone (RSI = {rsi:.0f})"),
    "range": ("سوق عرضي: ADX = {adx:.0f}", "Ranging market: ADX = {adx:.0f}"),
    "level": ("السعر عند مستوى {lv}", "Price at {lv_en}"),
    "band": ("لمس حد بولنجر", "Touched the Bollinger band"),
    "candle": ("شمعة انعكاسية واضحة", "Clear reversal candle"),
    "vwap": ("السعر {d2} متوسط VWAP", "Price {e2} VWAP"),
    "fast": ("EMA9 {d} EMA21", "EMA9 {e} EMA21"),
}


def _reason(key: str, side: str, f: Features, i: int, params: dict) -> dict:
    up = side == BUY
    ctx = dict(d="فوق" if up else "تحت", e="above" if up else "below", d2="فوق" if up else "تحت",
               e2="above" if up else "below", adx=f.adx[i], vr=f.vol_ratio[i], rsi=f.rsi[i],
               n=params.get("lookback", 20), lv="دعم" if up else "مقاومة",
               lv_en="support" if up else "resistance")
    ar, en = TEXT[key]
    return {"ar": ar.format(**ctx), "en": en.format(**ctx)}


def _build(required_l, required_s, checks_l, checks_s, n) -> Setup:
    def combine(req):
        m = np.ones(n, bool)
        for r in req:
            m &= np.nan_to_num(r).astype(bool)
        m[:WARMUP] = False
        return m

    def score(checks):
        total = sum(w for _, w, _ in checks)
        return sum(w * np.nan_to_num(a).astype(bool) for _, w, a in checks) * 100 / total

    return Setup(combine(required_l), combine(required_s), score(checks_l), score(checks_s), checks_l, checks_s)


def trend(f: Features, p: dict) -> Setup:
    b = f.bars
    up, dn = f.ema21 > f.ema50, f.ema21 < f.ema50
    pl = (b.l <= f.ema21) & (b.c > f.ema21) & (b.c > b.o)
    ps = (b.h >= f.ema21) & (b.c < f.ema21) & (b.c < b.o)
    strong = f.adx >= p["adx_min"]
    vol = f.vol_ratio > 1.0 if f.has_volume else np.zeros(len(b), bool)
    L = [("trend_ema", 20, up), ("pullback", 20, pl), ("adx", 15, strong), ("di", 10, f.pdi > f.mdi),
         ("macd", 10, f.macd_hist > 0), ("htf", 15, f.htf > 0), ("rsi_room", 5, f.rsi < 68)]
    S = [("trend_ema", 20, dn), ("pullback", 20, ps), ("adx", 15, strong), ("di", 10, f.mdi > f.pdi),
         ("macd", 10, f.macd_hist < 0), ("htf", 15, f.htf < 0), ("rsi_room", 5, f.rsi > 32)]
    if f.has_volume:
        L.append(("volume", 5, vol)); S.append(("volume", 5, vol))
    return _build([up, pl, strong, f.htf >= 0], [dn, ps, strong, f.htf <= 0], L, S, len(b))


def breakout(f: Features, p: dict) -> Setup:
    b, n = f.bars, int(p["lookback"])
    hi, lo = shift(rolling(b.h, n, np.max)), shift(rolling(b.l, n, np.min))
    bl, bs = (b.c > hi) & (b.c > b.o), (b.c < lo) & (b.c < b.o)
    vol = f.vol_ratio > 1.2
    exp = f.atr > shift(f.atr)
    L = [("break", 30, bl), ("expansion", 15, exp), ("htf", 20, f.htf > 0), ("adx", 10, f.adx > 20),
         ("macd", 15, f.macd_hist > 0)]
    S = [("break", 30, bs), ("expansion", 15, exp), ("htf", 20, f.htf < 0), ("adx", 10, f.adx > 20),
         ("macd", 15, f.macd_hist < 0)]
    rl, rs = [bl, exp, f.htf >= 0], [bs, exp, f.htf <= 0]
    if f.has_volume:
        L.append(("volume", 15, vol)); S.append(("volume", 15, vol))
        rl.append(vol); rs.append(vol)
    return _build(rl, rs, L, S, len(b))


def bounce(f: Features, p: dict) -> Setup:
    b, x = f.bars, p["rsi_extreme"]
    pr = shift(f.rsi)
    tl, ts = (pr < x) & (f.rsi >= x), (pr > 100 - x) & (f.rsi <= 100 - x)
    rng = f.adx < 28
    near_s = np.abs(b.l - f.support) < 0.6 * f.atr
    near_r = np.abs(b.h - f.resistance) < 0.6 * f.atr
    band_l = np.minimum(b.l, shift(b.l)) <= f.bb_dn
    band_s = np.maximum(b.h, shift(b.h)) >= f.bb_up
    L = [("rsi_turn", 30, tl), ("range", 20, rng), ("level", 20, near_s), ("band", 15, band_l), ("candle", 15, f.bull)]
    S = [("rsi_turn", 30, ts), ("range", 20, rng), ("level", 20, near_r), ("band", 15, band_s), ("candle", 15, f.bear)]
    return _build([tl, rng, near_s | band_l, b.c > b.o], [ts, rng, near_r | band_s, b.c < b.o], L, S, len(b))


def scalp(f: Features, p: dict) -> Setup:
    b, ph = f.bars, shift(f.macd_hist)
    ref = np.where(np.isnan(f.vwap), f.ema50, f.vwap)
    fl, fs = (ph <= 0) & (f.macd_hist > 0), (ph >= 0) & (f.macd_hist < 0)
    vl, vs = b.c > ref, b.c < ref
    strong = f.adx >= p["adx_min"]
    L = [("macd_flip", 25, fl), ("vwap", 20, vl), ("fast", 20, f.ema9 > f.ema21), ("htf", 15, f.htf > 0),
         ("rsi_room", 10, (f.rsi > 48) & (f.rsi < 70)), ("adx", 10, strong)]
    S = [("macd_flip", 25, fs), ("vwap", 20, vs), ("fast", 20, f.ema9 < f.ema21), ("htf", 15, f.htf < 0),
         ("rsi_room", 10, (f.rsi < 52) & (f.rsi > 30)), ("adx", 10, strong)]
    return _build([fl, vl, f.ema9 > f.ema21, strong, f.htf >= 0], [fs, vs, f.ema9 < f.ema21, strong, f.htf <= 0],
                  L, S, len(b))


def price_action(f: Features, p: dict) -> Setup:
    b = f.bars
    near_s = np.abs(b.l - f.support) < 0.6 * f.atr
    near_r = np.abs(b.h - f.resistance) < 0.6 * f.atr
    vol = f.vol_ratio > 1.1
    L = [("candle", 30, f.bull), ("level", 30, near_s), ("htf_ok", 10, f.htf >= 0), ("htf", 15, f.htf > 0),
         ("rsi_room", 10, f.rsi < 60)]
    S = [("candle", 30, f.bear), ("level", 30, near_r), ("htf_ok", 10, f.htf <= 0), ("htf", 15, f.htf < 0),
         ("rsi_room", 10, f.rsi > 40)]
    if f.has_volume:
        L.append(("volume", 5, vol)); S.append(("volume", 5, vol))
    return _build([f.bull, near_s, f.htf >= 0], [f.bear, near_r, f.htf <= 0], L, S, len(b))


STRATEGIES = {
    "trend": dict(fn=trend, ar="مع الاتجاه", en="Trend following",
                  desc_ar="يدخل عند ارتداد السعر إلى المتوسط EMA21 داخل اتجاه قوي.",
                  desc_en="Enters on pullbacks to EMA21 inside a strong trend.",
                  params=dict(sl_atr=2.0, rr=2.0, adx_min=22), grid=dict(sl_atr=[1.5, 2.0, 2.5], rr=[1.5, 2.0, 3.0])),
    "breakout": dict(fn=breakout, ar="اختراق المستويات", en="Breakout",
                     desc_ar="يدخل عند إغلاق السعر خارج نطاقه مع توسع التذبذب والحجم.",
                     desc_en="Enters when price closes outside its range with expanding volatility and volume.",
                     params=dict(sl_atr=2.0, rr=2.0, lookback=20), grid=dict(sl_atr=[1.5, 2.5], rr=[1.5, 2.0, 3.0], lookback=[20, 40])),
    "bounce": dict(fn=bounce, ar="الارتدادات", en="Range bounce",
                   desc_ar="يدخل عند الارتداد من الدعم أو المقاومة في السوق العرضي.",
                   desc_en="Trades reversals from support/resistance in ranging markets.",
                   params=dict(sl_atr=1.5, rr=1.5, rsi_extreme=30), grid=dict(sl_atr=[1.5, 2.0, 2.5], rr=[1.0, 1.5, 2.0])),
    "scalp": dict(fn=scalp, ar="سكالبينج", en="Scalping",
                  desc_ar="صفقات قصيرة مع انقلاب الزخم حول VWAP.",
                  desc_en="Short trades on momentum flips around VWAP.",
                  params=dict(sl_atr=1.5, rr=1.3, adx_min=20), grid=dict(sl_atr=[1.0, 1.5, 2.0], rr=[1.0, 1.3, 2.0])),
    "price_action": dict(fn=price_action, ar="حركة السعر والشموع", en="Price action",
                         desc_ar="شموع انعكاسية عند الدعم والمقاومة بتوافق مع الإطار الأعلى.",
                         desc_en="Reversal candles at support/resistance in line with the higher timeframe.",
                         params=dict(sl_atr=1.5, rr=2.0), grid=dict(sl_atr=[1.0, 1.5, 2.0], rr=[1.5, 2.0, 3.0])),
}
PARAM_LIMITS = dict(sl_atr=(0.8, 6.0), rr=(0.8, 6.0), adx_min=(0, 60), lookback=(5, 200), rsi_extreme=(10, 45))


def params_for(name: str, override: dict | None = None) -> dict:
    out = dict(STRATEGIES[name]["params"])
    for k, v in (override or {}).items():
        if k in out:
            lo, hi = PARAM_LIMITS[k]
            v = min(max(float(v), lo), hi)
            out[k] = int(v) if k in ("lookback", "adx_min", "rsi_extreme") else round(v, 3)
    return out


def evaluate(name: str, f: Features, params: dict) -> Setup:
    return STRATEGIES[name]["fn"](f, params)


def signal_at(name: str, f: Features, params: dict, i: int, symbol: str, tf: str, regime: str = "",
              setup: Setup | None = None) -> Signal | None:
    """The signal produced by candle i, if any."""
    s = setup or evaluate(name, f, params)
    i = i % len(f.bars)
    if s.long[i] == s.short[i]:
        return None
    side = BUY if s.long[i] else SELL
    checks = s.checks_long if side == BUY else s.checks_short
    strength = (s.strength_long if side == BUY else s.strength_short)[i]
    price, dist = float(f.bars.c[i]), float(f.atr[i] * params["sl_atr"])
    if dist <= 0:
        return None
    sgn = 1 if side == BUY else -1
    return Signal(symbol, tf, name, side, int(round(strength)), price, price - sgn * dist,
                  price + sgn * dist * params["rr"], float(f.atr[i]), int(f.bars.t[i]),
                  [_reason(k, side, f, i, params) for k, _, a in checks if bool(np.nan_to_num(a[i]))], regime)
