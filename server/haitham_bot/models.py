"""Plain data types shared by the live engine, the paper simulator and the backtester."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import numpy as np

TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}
# Higher timeframe used as the trend filter of each trading timeframe.
HTF_OF = {"M1": "M15", "M5": "H1", "M15": "H4", "M30": "H4", "H1": "D1", "H4": "D1"}
BUY, SELL = "buy", "sell"


@dataclass(slots=True)
class Bars:
    """Closed candles, oldest first. ``t`` is the open time in epoch seconds (UTC)."""
    t: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray

    def __len__(self) -> int:
        return len(self.t)

    def tail(self, n: int) -> "Bars":
        return self[-n:] if n < len(self) else self

    def __getitem__(self, s: slice) -> "Bars":
        return Bars(self.t[s], self.o[s], self.h[s], self.l[s], self.c[s], self.v[s])

    @staticmethod
    def from_rows(rows) -> "Bars":
        """rows: iterable of (t, o, h, l, c, v). Sorted, de-duplicated, broken rows dropped."""
        clean = {}
        for r in rows:
            t, o, h, l, c, v = (float(x or 0) for x in r)
            if min(o, h, l, c) > 0 and h >= max(o, c) and l <= min(o, c):
                clean[int(t)] = (o, h, l, c, v)
        ts = sorted(clean)
        a = np.array([clean[t] for t in ts], dtype=float).reshape(-1, 5)
        return Bars(np.array(ts, dtype=np.int64), a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4])


@dataclass(slots=True)
class Spec:
    """Trading conditions of one instrument."""
    symbol: str
    name: str = ""
    category: str = "other"
    contract_size: float = 1.0
    vol_min: float = 0.01
    vol_step: float = 0.01
    vol_max: float = 100.0
    digits: int = 2
    quote: str = "USD"
    commission_pct: float = 0.0        # fraction of notional, per side
    commission_per_lot: float = 0.0    # account currency, per lot per side
    min_stop: float = 0.0              # minimum SL/TP distance in price
    tradable: bool = True

    def round_volume(self, vol: float) -> float:
        """Rounds DOWN, so a rounded order never risks more than requested."""
        if vol < self.vol_min - 1e-12:
            return 0.0
        steps = math.floor(min(vol, self.vol_max) / self.vol_step + 1e-9)
        out = round(steps * self.vol_step, 8)
        return out if out >= self.vol_min - 1e-12 else 0.0

    def round_price(self, p: float) -> float:
        return round(p, self.digits)


@dataclass(slots=True)
class Tick:
    symbol: str
    bid: float
    ask: float
    ts: float

    @property
    def spread(self) -> float:
        return self.ask - self.bid

    @property
    def mid(self) -> float:
        return (self.ask + self.bid) / 2


@dataclass(slots=True)
class Account:
    balance: float
    equity: float
    currency: str = "USD"
    margin: float = 0.0


@dataclass(slots=True)
class BrokerPosition:
    id: str
    symbol: str
    side: str
    volume: float
    open_price: float
    sl: float | None = None
    tp: float | None = None
    profit: float = 0.0
    client_id: str = ""
    open_ts: float = 0.0


@dataclass(slots=True)
class Fill:
    position_id: str
    price: float
    volume: float


@dataclass(slots=True)
class ClosedInfo:
    price: float
    pnl: float                 # net of commission and swap
    commission: float = 0.0
    swap: float = 0.0
    reason: str = ""
    ts: float = 0.0


@dataclass(slots=True)
class Signal:
    symbol: str
    tf: str
    strategy: str
    side: str
    strength: int
    price: float
    sl: float
    tp: float
    atr: float
    bar_ts: int
    reasons: list = field(default_factory=list)
    regime: str = ""
