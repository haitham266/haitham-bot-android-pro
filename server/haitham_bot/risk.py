"""Position sizing and trade management. Pure functions, used by both live trading and backtests.

Size depends only on equity, risk percentage and stop distance. There is no martingale, grid or
"recover the loss" logic anywhere in the project.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import BUY, Spec


def sign(side: str) -> int:
    return 1 if side == BUY else -1


def position_size(equity: float, risk_pct: float, entry: float, sl: float, unit_value: float, spec: Spec,
                  extra_cost: float = 0.0, max_leverage: float = 5.0, max_lot: float = 1e9) -> float:
    """Lots so that hitting the stop (incl. costs) loses about ``risk_pct`` of equity. 0 = cannot be traded safely.

    unit_value: account-currency value of a 1.0 price move for 1 lot. extra_cost: expected spread+slippage in price.
    """
    dist = abs(entry - sl) + max(extra_cost, 0)
    if equity <= 0 or dist <= 0 or unit_value <= 0 or entry <= 0:
        return 0.0
    commission = 2 * (spec.commission_per_lot + spec.commission_pct * entry * unit_value)
    vol = equity * risk_pct / 100 / (dist * unit_value + commission)
    return spec.round_volume(min(vol, equity * max_leverage / (entry * unit_value), max_lot))


@dataclass(slots=True)
class PosState:
    side: str
    entry: float
    sl: float
    tp: float
    init_sl: float
    volume: float
    init_volume: float
    be_done: bool = False
    partial_done: bool = False

    @property
    def r_dist(self) -> float:
        return max(abs(self.entry - self.init_sl), 1e-12)


def manage(p: PosState, exit_price: float, atr: float, cfg: dict, spec: Spec) -> list[tuple[str, float]]:
    """Decisions at the close of a candle: ('partial', lots) and/or ('sl', new stop).

    exit_price is the side you would close at (bid for buys, ask for sells). The stop only ever tightens.
    """
    out, sgn = [], sign(p.side)
    gain_r = sgn * (exit_price - p.entry) / p.r_dist
    if cfg["partial"] and not p.partial_done and gain_r >= cfg["partial_r"]:
        part = spec.round_volume(p.init_volume * cfg["partial_pct"] / 100)
        if part > 0 and p.volume - part >= spec.vol_min - 1e-12:
            out.append(("partial", part))
    new_sl = p.sl
    if cfg["breakeven"] and gain_r >= cfg["breakeven_r"]:
        be = p.entry + sgn * 0.05 * p.r_dist            # a little beyond entry to help cover costs
        new_sl = max(new_sl, be) if sgn > 0 else min(new_sl, be)
    if cfg["trailing"] and gain_r >= cfg["trail_start_r"] and atr > 0:
        tr = exit_price - sgn * cfg["trail_atr"] * atr
        new_sl = max(new_sl, tr) if sgn > 0 else min(new_sl, tr)
    new_sl = spec.round_price(new_sl)
    # Ignore micro-moves (broker rate limits) and stops closer than the broker allows.
    if sgn * (new_sl - p.sl) > 0.05 * p.r_dist and sgn * (exit_price - new_sl) > spec.min_stop:
        out.append(("sl", new_sl))
    return out
