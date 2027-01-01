"""Event-driven backtester with costs, out-of-sample split, walk-forward test and a strict verdict.

Conservative assumptions: entry at the NEXT candle open; if a candle touches both stop and target the
stop is taken; gaps through the stop fill at the worse open price; spread, slippage and commission are
charged on every fill. Overnight swap/funding is not modelled and is reported as such.
"""
from __future__ import annotations

import itertools
import math
import numpy as np

from .analyst import regimes
from .config import TZ_OFFSET
from .indicators import Features, compute
from .models import BUY, Bars, Spec, TF_SECONDS
from .risk import PosState, manage, position_size, sign
from .strategies import STRATEGIES, WARMUP, evaluate, params_for, signal_at


def simulate(f: Features, tf: str, name: str, params: dict, spec: Spec, spread: float, slip_pct: float,
             risk: dict, mng: dict, start: int = WARMUP, end: int | None = None, balance: float = 1000.0,
             unit_value: float | None = None, setup=None, detail: bool = False) -> dict:
    """Trades one strategy on candles [start, end). ``spread`` is in price units; candles are bid prices."""
    b = f.bars
    end = min(end or len(b), len(b))
    uv = unit_value or spec.contract_size
    s = setup or evaluate(name, f, params)
    o, h, l, c, atr, t = (x.tolist() for x in (b.o, b.h, b.l, b.c, f.atr, b.t))
    strength = np.where(s.long, s.strength_long, s.strength_short)
    entries = (s.long ^ s.short) & (strength >= risk["min_strength"])
    if not risk.get("allow_buy", True):
        entries &= ~s.long
    if not risk.get("allow_sell", True):
        entries &= ~s.short
    entries, longs = entries.tolist(), s.long.tolist()
    cash, pos, trades, skipped = balance, None, [], 0
    day, day_start, day_eq, daily = None, balance, balance, []
    losses, cool_until = 0, 0
    eq_curve, peak, max_dd = [], balance, 0.0

    def close_part(price, vol, reason, i):
        nonlocal cash, pos, losses, cool_until
        sgn = sign(pos["st"].side)
        pnl = sgn * (price - pos["st"].entry) * vol * uv
        fee = vol * (spec.commission_per_lot + spec.commission_pct * price * uv)
        cash += pnl - fee
        pos["pnl"] += pnl - fee
        pos["st"].volume = round(pos["st"].volume - vol, 8)
        if pos["st"].volume < 1e-9:
            r = pos["pnl"] / pos["risk"]
            trades.append((pos["t"], t[i], pos["st"].side, pos["st"].entry, price, pos["pnl"], r, reason))
            losses = losses + 1 if pos["pnl"] < 0 else 0
            if losses >= risk["max_consecutive_losses"]:
                cool_until, losses = t[i] + risk["cooldown_minutes"] * 60, 0
            pos = None

    for i in range(max(start, 1), end):
        d = (t[i] + TZ_OFFSET) // 86400
        if d != day:
            if day is not None:
                daily.append(day_eq / day_start - 1)
            day, day_start = d, day_eq
        slip = o[i] * slip_pct / 100
        # 1) Fill the signal of the previous candle at this open.
        j = i - 1
        if pos is None and j >= start and entries[j] and t[i] >= cool_until \
                and cash > day_start * (1 - risk["max_daily_loss_pct"] / 100):
            side = BUY if longs[j] else "sell"
            sgn, dist = sign(side), max(atr[j] * params["sl_atr"], spec.min_stop)
            if spread <= dist * risk["max_spread_pct_of_stop"] / 100:
                entry = o[i] + spread + slip if sgn > 0 else o[i] - slip
                sl, tp = entry - sgn * dist, entry + sgn * dist * params["rr"]
                vol = position_size(cash, risk["risk_pct"], entry, sl, uv, spec, slip, risk["max_leverage"], risk["max_lot"])
                if vol > 0:
                    fee = vol * (spec.commission_per_lot + spec.commission_pct * entry * uv)
                    cash -= fee
                    pos = dict(st=PosState(side, entry, sl, tp, sl, vol, vol), t=t[i], pnl=-fee, risk=dist * vol * uv + 2 * fee)
                else:
                    skipped += 1
        # 2) Stop / target inside this candle (stop first).
        if pos:
            st, sgn = pos["st"], sign(pos["st"].side)
            adj = 0.0 if sgn > 0 else spread            # shorts close at the ask
            hit_sl = l[i] <= st.sl if sgn > 0 else h[i] + adj >= st.sl
            if hit_sl:
                px = (min(o[i], st.sl) - slip) if sgn > 0 else (max(o[i] + adj, st.sl) + slip)
                close_part(px, st.volume, "sl" if st.sl == st.init_sl else "trail", i)
            elif (h[i] >= st.tp if sgn > 0 else l[i] + adj <= st.tp):
                close_part(st.tp, st.volume, "tp", i)
        # 3) Trade management at the close, same code as live.
        if pos:
            st, sgn = pos["st"], sign(pos["st"].side)
            px = c[i] + (spread if sgn < 0 else 0)
            for kind, val in manage(st, px, atr[i], mng, spec):
                if kind == "partial":
                    st.partial_done = True
                    close_part(px - sgn * slip, val, "partial", i)
                else:
                    st.sl = val
            last_of_day = (t[i] + TF_SECONDS[tf] + TZ_OFFSET) // 86400 != d
            if pos and (i == end - 1 or (risk.get("intraday_close") and last_of_day)):
                close_part(px - sgn * slip, pos["st"].volume, "end" if i == end - 1 else "day_end", i)
        eq = cash
        if pos:
            st, sgn = pos["st"], sign(pos["st"].side)
            eq += sgn * (c[i] + (spread if sgn < 0 else 0) - st.entry) * st.volume * uv
        day_eq = eq
        peak = max(peak, eq)
        max_dd = max(max_dd, 1 - eq / peak)
        if detail:
            eq_curve.append((t[i], eq))
    if day is not None:
        daily.append(day_eq / day_start - 1)
    out = metrics(trades, balance, cash, max_dd, daily, b, max(start, 1), end)
    out["skipped_too_small"] = skipped
    if detail:
        step = max(1, len(eq_curve) // 300)
        out["equity"] = [[int(a), round(e, 2)] for a, e in eq_curve[::step]]
        out["last_trades"] = [dict(open=int(x[0]), close=int(x[1]), side=x[2], entry=x[3], exit=x[4], pnl=round(x[5], 2),
                                   r=round(x[6], 2), reason=x[7]) for x in trades[-50:]]
    out["_r"] = [x[6] for x in trades]
    return out


def metrics(trades, start_bal, end_bal, max_dd, daily, b: Bars, i0: int, i1: int) -> dict:
    pnl = np.array([x[5] for x in trades])
    r = np.array([x[6] for x in trades])
    wins, loss = pnl[pnl > 0], pnl[pnl < 0]
    d = np.array(daily)
    d = d[1:] if len(d) > 1 else d
    span = max((int(b.t[i1 - 1]) - int(b.t[i0])) / 86400, 1) if i1 > i0 else 1
    per_year = len(d) / span * 365
    return {
        "from": int(b.t[i0]) if i1 > i0 else 0, "to": int(b.t[i1 - 1]) if i1 > i0 else 0,
        "trades": len(trades), "return_pct": round((end_bal / start_bal - 1) * 100, 2),
        "profit_factor": round(float(wins.sum() / -loss.sum()), 2) if len(loss) else None,
        "win_rate": round(100 * len(wins) / len(pnl), 1) if len(pnl) else 0.0,
        "avg_win_loss": round(float(wins.mean() / -loss.mean()), 2) if len(wins) and len(loss) else None,
        "expectancy_r": round(float(r.mean()), 3) if len(r) else 0.0,
        "max_drawdown_pct": round(max_dd * 100, 2),
        "sharpe": round(float(d.mean() / d.std() * math.sqrt(per_year)), 2) if len(d) > 20 and d.std() > 0 else None,
    }


def luck_probability(r: list[float], n: int = 2000) -> float | None:
    """Bootstrap: how often a strategy with zero edge but the same trade spread would do this well."""
    if len(r) < 10:
        return None
    x = np.array(r)
    rng = np.random.default_rng(7)
    sims = rng.choice(x - x.mean(), size=(n, len(x))).mean(axis=1)
    return round(float((sims >= x.mean()).mean()), 3)


def _grid(name):
    g = STRATEGIES[name]["grid"]
    for combo in itertools.product(*g.values()):
        yield params_for(name, dict(zip(g, combo)))


def walk_forward(f: Features, tf, name, spec, spread, slip, risk, mng, uv, segments=8, train=3, min_trades=15) -> dict:
    """Optimise on `train` segments, trade the next unseen one, roll forward, and join only the unseen results."""
    n = len(f.bars)
    edges = np.linspace(WARMUP, n, segments + 1).astype(int)
    grid = [(p, evaluate(name, f, p)) for p in _grid(name)]
    folds, all_r, is_exp = [], [], []
    bal = 1000.0
    for k in range(train, segments):
        best = None
        for p, setup in grid:
            m = simulate(f, tf, name, p, spec, spread, slip, risk, mng, edges[k - train], edges[k], 1e5, uv, setup)
            if m["trades"] >= min_trades:
                score = m["expectancy_r"] * math.sqrt(m["trades"])
                if best is None or score > best[0]:
                    best = (score, p, m, setup)
        if not best:
            folds.append({"from": int(f.bars.t[edges[k]]), "trades": 0, "note": "few_trades"})
            continue
        _, p, m, setup = best
        out = simulate(f, tf, name, p, spec, spread, slip, risk, mng, edges[k], edges[k + 1], 1e5, uv, setup)
        bal *= 1 + out["return_pct"] / 100
        all_r += out.pop("_r")
        is_exp.append(m["expectancy_r"])
        folds.append({"from": out["from"], "to": out["to"], "params": p, "trades": out["trades"],
                      "return_pct": out["return_pct"], "profit_factor": out["profit_factor"],
                      "train_expectancy_r": m["expectancy_r"], "expectancy_r": out["expectancy_r"]})
    exp = float(np.mean(all_r)) if all_r else 0.0
    train_exp = float(np.mean(is_exp)) if is_exp else 0.0
    return {"folds": folds, "trades": len(all_r), "return_pct": round(bal / 10 - 100, 2), "expectancy_r": round(exp, 3),
            "positive_folds": sum(1 for x in folds if x.get("return_pct", 0) > 0),
            "efficiency": round(exp / train_exp, 2) if train_exp > 0 else None,
            "combinations_tested": len(grid), "last_params": next((x["params"] for x in reversed(folds) if x.get("params")), None)}


def verdict(oos: dict, wf: dict, luck) -> dict:
    """All checks must pass. Passing means "worth paper trading", never "profitable"."""
    checks = [
        ("oos_trades", oos["trades"] >= 30, "عدد صفقات كافٍ خارج العينة (30+)", "Enough out-of-sample trades (30+)", oos["trades"]),
        ("oos_pf", (oos["profit_factor"] or 0) >= 1.15, "عامل الربح خارج العينة 1.15 أو أكثر", "Out-of-sample profit factor >= 1.15", oos["profit_factor"]),
        ("oos_dd", oos["max_drawdown_pct"] <= 20, "التراجع خارج العينة 20% أو أقل", "Out-of-sample drawdown <= 20%", oos["max_drawdown_pct"]),
        ("wf_positive", wf["expectancy_r"] > 0, "نتيجة Walk-Forward موجبة", "Walk-forward expectancy is positive", wf["expectancy_r"]),
        ("wf_stable", wf["positive_folds"] * 2 > len(wf["folds"]), "أغلب فترات Walk-Forward رابحة", "Most walk-forward periods are positive",
         f'{wf["positive_folds"]}/{len(wf["folds"])}'),
        ("luck", luck is not None and luck <= 0.10, "احتمال أن النتيجة صدفة 10% أو أقل", "Chance the result is luck <= 10%", luck),
    ]
    return {"passed": all(x[1] for x in checks),
            "checks": [dict(id=i, ok=bool(ok), ar=ar, en=en, value=v) for i, ok, ar, en, v in checks]}


def full_test(b: Bars, tf: str, name: str, params: dict, spec: Spec, spread: float, slip: float, risk: dict, mng: dict,
              balance: float = 1000.0, uv: float | None = None) -> dict:
    """The complete report shown in the app."""
    if len(b) < WARMUP + 800:
        raise ValueError("not_enough_data")
    f = compute(b, tf)
    setup = evaluate(name, f, params)
    cut = WARMUP + int((len(b) - WARMUP) * 0.7)
    args = (f, tf, name, params, spec, spread, slip, risk, mng)
    whole = simulate(*args, balance=balance, unit_value=uv, setup=setup, detail=True)
    ins = simulate(*args, WARMUP, cut, balance, uv, setup)
    oos = simulate(*args, cut, None, balance, uv, setup)
    luck = luck_probability(oos["_r"])
    wf = walk_forward(f, tf, name, spec, spread, slip, risk, mng, uv)
    hold = round((float(b.c[-1]) / float(b.c[WARMUP]) - 1) * 100, 2)
    reg = regimes(f)
    by_regime = {}
    for i in np.flatnonzero(setup.long ^ setup.short):
        by_regime[reg[i]] = by_regime.get(reg[i], 0) + 1
    for m in (whole, ins, oos):
        m.pop("_r")
    return {"strategy": name, "timeframe": tf, "params": params, "symbol": spec.symbol, "bars": len(b), "balance": balance,
            "costs": {"spread": spread, "slippage_pct": slip, "commission_pct": spec.commission_pct,
                      "commission_per_lot": spec.commission_per_lot, "swap_modelled": False},
            "full": whole, "in_sample": ins, "out_of_sample": oos, "walk_forward": wf, "luck": luck,
            "buy_hold_pct": hold, "signals_by_regime": by_regime, "verdict": verdict(oos, wf, luck)}
