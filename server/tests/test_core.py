"""Indicators, strategies, risk and backtester."""
import numpy as np
import pytest

from conftest import random_bars
from haitham_bot import backtest, config
from haitham_bot.indicators import compute, rsi
from haitham_bot.models import Bars, Spec
from haitham_bot.risk import PosState, manage, position_size
from haitham_bot.strategies import STRATEGIES, Setup, evaluate, params_for, signal_at

S = config.load({})
SPEC = Spec("X", contract_size=1.0)


@pytest.mark.parametrize("name", STRATEGIES)
def test_no_lookahead(name):
    """Cutting off the future must not change any past signal."""
    b = random_bars(2500, seed=3)
    p = params_for(name)
    full = evaluate(name, compute(b, "H1"), p)
    hits = np.flatnonzero(full.long | full.short)
    assert len(hits) > 5
    for i in list(hits[-6:]) + [900, 1500]:
        part = evaluate(name, compute(b[: i + 1], "H1"), p)
        assert (part.long[-1], part.short[-1]) == (full.long[i], full.short[i])
        assert part.strength_long[-1] == pytest.approx(full.strength_long[i])


def test_rsi_bounds_and_direction():
    assert rsi(np.arange(1.0, 60))[-1] == 100
    assert rsi(np.arange(60.0, 1, -1))[-1] == 0
    assert rsi(np.full(50, 5.0))[-1] == 50


def test_size_never_exceeds_risk():
    spec = Spec("XAUUSD", contract_size=100, commission_per_lot=3.5)
    for eq in (500, 2000, 10000, 123456):
        v = position_size(eq, 1.0, 2000, 1990, 100, spec, 0.3, max_leverage=100)
        loss = v * (10.3 * 100 + 7)
        assert loss <= eq * 0.01 + 1e-9
    assert position_size(50, 1.0, 2000, 1990, 100, spec, 0.3) == 0        # too small to trade safely
    v = position_size(10000, 3, 2000, 1999.9, 100, spec, 0, max_leverage=5)
    assert v * 2000 * 100 <= 50000                                       # leverage cap


def test_stop_only_tightens_and_partial_once():
    st = PosState("buy", 100, 98, 110, 98, 1.0, 1.0)
    acts = dict(manage(st, 102.5, 0.5, S["manage"], SPEC))
    assert acts["partial"] == 0.5 and acts["sl"] > 100
    st.sl, st.partial_done = acts["sl"], True
    assert manage(st, 99, 0.5, S["manage"], SPEC) == []
    short = PosState("sell", 100, 102, 90, 102, 1.0, 1.0, partial_done=True)
    assert dict(manage(short, 96, 0.5, S["manage"], SPEC))["sl"] < 100


def flat(rows):
    n = len(rows)
    a = np.array(rows, float)
    return Bars(np.arange(n) * 3600, a[:, 0], a[:, 1], a[:, 2], a[:, 3], np.ones(n))


def one_trade(after, side="long", **kw):
    """One forced signal at index 300, then the given candles."""
    b = flat([(100, 101, 99, 100)] * 301 + after)
    n, f = len(b), compute(b, "H1")
    f.atr[:] = 1.0
    L = np.zeros(n, bool)
    L[300] = True
    Z, H = np.zeros(n, bool), np.full(n, 100.0)
    s = Setup(L if side == "long" else Z, Z if side == "long" else L, H, H, [], [])
    m = dict(S["manage"], partial=False, breakeven=False, trailing=False)
    return backtest.simulate(f, "H1", "trend", dict(sl_atr=2, rr=2, adx_min=0), SPEC, kw.get("spread", 0), 0,
                             dict(S["risk"], max_spread_pct_of_stop=50), m, balance=10000, setup=s, detail=True)["last_trades"][0]


def test_backtest_fills():
    assert one_trade([(100, 100.5, 99.5, 100), (100, 104.5, 99.9, 104)])["reason"] == "tp"
    t = one_trade([(100, 105, 97, 100)])                                  # both touched: assume the stop
    assert t["reason"] == "sl" and t["r"] == pytest.approx(-1, abs=.01)
    t = one_trade([(100, 100.5, 99.5, 100), (95, 96, 94, 95)])            # gap: filled at the worse open
    assert t["exit"] == 95 and t["r"] < -2
    t = one_trade([(100, 100.5, 99.5, 100), (100, 100.2, 95.9, 96)], "short", spread=0.2)
    assert t["reason"] == "end" or t["exit"] == pytest.approx(96)         # shorts need the ASK to reach the target


def test_random_entries_without_costs_have_no_edge():
    """If the simulator invented profit, this would catch it."""
    exp = []
    for seed in range(12):
        f = compute(random_bars(4000, seed=seed), "H1")
        n, x = 4000, np.random.default_rng(seed).random(4000)
        H = np.full(n, 100.0)
        st = Setup(x < .02, x > .98, H, H, [], [])
        exp.append(backtest.simulate(f, "H1", "trend", params_for("trend"), Spec("X", vol_min=1e-6, vol_step=1e-6), 0, 0,
                                     dict(S["risk"], max_leverage=50), S["manage"], balance=1e5, setup=st)["expectancy_r"])
    assert abs(np.mean(exp)) < 3 * np.std(exp) / len(exp) ** .5 + .03


def test_noise_does_not_pass_the_verdict():
    passed = 0
    for seed in range(4):
        b = random_bars(6000, seed=seed + 50)
        for n in ("trend", "scalp"):
            r = backtest.full_test(b, "H1", n, params_for(n), SPEC, 0.02, 0.01, S["risk"], S["manage"], 1e4)
            assert r["walk_forward"]["folds"] and 0 <= (r["luck"] or 0) <= 1
            passed += r["verdict"]["passed"]
    assert passed <= 1


def test_settings_limits():
    with pytest.raises(config.SettingsError):
        config.merge(S, {"risk": {"risk_pct": 25}})
    with pytest.raises(config.SettingsError):
        config.merge(S, {"risk": {"martingale": True}})
    with pytest.raises(config.SettingsError):
        config.merge(S, {"mode": "auto"})
    new = config.merge(S, {"strategies": {"trend": {"params": {"sl_atr": 99}}}, "timeframe": "M15"})
    assert new["strategies"]["trend"]["params"]["sl_atr"] == 6 and S["timeframe"] == "H4"


def test_signal_has_reasons_in_both_languages():
    b = random_bars(2500, seed=3)
    f, p = compute(b, "H1"), params_for("trend")
    st = evaluate("trend", f, p)
    s = signal_at("trend", f, p, int(np.flatnonzero(st.long)[-1]), "X", "H1")
    assert s.sl < s.price < s.tp and len(s.reasons) >= 3 and all(r["ar"] and r["en"] for r in s.reasons)
