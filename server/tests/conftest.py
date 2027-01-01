import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from haitham_bot.brokers.base import Feed  # noqa: E402
from haitham_bot.db import DB  # noqa: E402
from haitham_bot.models import Bars, Spec, TF_SECONDS, Tick  # noqa: E402


def random_bars(n=3000, seed=1, tf="H1", start=100.0, vol=0.002, drift=0.0, now=None):
    """Synthetic candles for LOGIC tests only. Never used to claim performance."""
    rng = np.random.default_rng(seed)
    sec = TF_SECONDS[tf]
    now = now or time.time()
    last = int(now // sec) * sec - sec
    t = np.arange(last - (n - 1) * sec, last + 1, sec)
    c = start * np.exp(np.cumsum(rng.normal(drift, vol, n)))
    o = np.concatenate([[start], c[:-1]])
    w = np.abs(rng.normal(0, vol / 2, (2, n))) * c
    return Bars(t, o, np.maximum(o, c) + w[0], np.minimum(o, c) - w[1], c, rng.uniform(50, 150, n))


class FakeFeed(Feed):
    name = "fake"

    def __init__(self, data):
        super().__init__()
        self.data, self.connected = data, True
        for s, b in data.items():
            self.quote(s, float(b.c[-1]))

    def quote(self, s, px, spread=0.01):
        self.ticks[s] = Tick(s, px, px + spread, time.time())

    async def instruments(self):
        return [dict(symbol=s, name=s, category="metals") for s in self.data]

    async def spec(self, symbol):
        return Spec(symbol, symbol, "metals", 1.0, 0.01, 0.01, 1e5, 2, "USD")

    async def bars(self, symbol, tf, limit):
        return self.data[symbol].tail(limit)

    async def subscribe(self, symbols):
        self.symbols = symbols

    def spread_of(self, symbol):
        return 0.1

    async def seconds(self, symbol, count):
        from haitham_bot.models import Bars
        rng = np.random.default_rng(3)
        c = 2000 + np.cumsum(rng.normal(0, .05, 60000))
        o = np.concatenate([[2000.0], c[:-1]])
        return Bars(np.arange(60000) + int(time.time()) - 60000, o, np.maximum(o, c), np.minimum(o, c), c, np.ones(60000))


@pytest.fixture
def db(tmp_path):
    d = DB(tmp_path / "t.db")
    yield d
    d.close()
