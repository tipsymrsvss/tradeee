
import math

import pytest

from learn_from_backtest import (
    bucket,
    context_keys,
    outcome,
    trade_identity,
    update_stats,
    empty_stats,
    validate_stats,
)


def test_rsi_bucket_boundaries():
    edges = [30, 40, 50]
    labels = ["<30", "30-39", "40-49", "50"]

    assert bucket("29.9", edges, labels) == "<30"
    assert bucket("30", edges, labels) == "30-39"
    assert bucket("39.9", edges, labels) == "30-39"
    assert bucket("40", edges, labels) == "40-49"
    assert bucket("45", edges, labels) == "40-49"
    assert bucket("50", edges, labels) == "50+"


def test_unknown_feature_bucket():
    assert bucket(None, [1, 2], ["low", "mid", "high"]) == "unknown"
    assert bucket("invalid", [1, 2], ["low", "mid", "high"]) == "unknown"
    assert bucket(float("nan"), [1, 2], ["low", "mid", "high"]) == "unknown"


def test_empty_labels_bucket():
    assert bucket(10, [], []) == "unknown"


def test_trade_identity_is_stable_for_repeated_hourly_backtests():
    trade = {
        "market_type": "SPOT",
        "symbol": "BTC/USDT",
        "strategy": "ai",
        "side": "LONG",
        "entry_time": "2026-01-01T00:00:00+00:00",
    }

    assert trade_identity(trade) == trade_identity(dict(trade))


def test_trade_identity_changes_for_different_market():
    trade = {
        "market_type": "SPOT",
        "symbol": "BTC/USDT",
        "strategy": "ai",
        "side": "LONG",
        "entry_time": "2026-01-01T00:00:00+00:00",
    }

    futures_trade = dict(trade, market_type="FUTURES")

    assert trade_identity(trade) != trade_identity(futures_trade)


def test_learning_context_separates_spot_futures_and_market_regimes():
    spot = {
        "market_type": "SPOT",
        "side": "LONG",
        "trend_regime": "UPTREND",
        "volatility_regime": "LOW_VOL",
        "rsi_band": "50-60",
        "volume_band": "NORMAL",
    }

    futures = dict(spot, market_type="FUTURES")

    assert "market=SPOT" in context_keys(spot)
    assert "market=FUTURES" in context_keys(futures)
    assert context_keys(spot)[-1] != context_keys(futures)[-1]


def test_learning_context_handles_missing_features():
    keys = context_keys({})

    assert "market=unknown" in keys
    assert "side=unknown" in keys
    assert "trend=unknown" in keys
    assert "news=unknown" in keys


def test_realized_pnl_is_used_to_classify_outcome():
    assert outcome({"pnl_quote": "2", "r_multiple": "-0.2"})[0] == 1
    assert outcome({"pnl_quote": "-1", "r_multiple": "0.4"})[0] == -1


def test_r_multiple_is_used_when_realized_pnl_is_missing():
    assert outcome({"r_multiple": "1.5"}) == (1, 1.5)
    assert outcome({"r_multiple": "-0.5"}) == (-1, -0.5)
    assert outcome({"r_multiple": "0"}) == (0, 0.0)


def test_invalid_numeric_values_do_not_produce_nan_statistics():
    won, r = outcome({"r_multiple": "nan"})

    assert won == 0
    assert math.isfinite(r)


def test_update_stats_counts_trade_once_per_context_dimension():
    stats = {}

    trade = {
        "market_type": "SPOT",
        "side": "LONG",
        "trend_regime": "UPTREND",
        "volatility_regime": "NORMAL_VOL",
        "rsi_band": "50-60",
        "volume_band": "HIGH",
        "r_multiple": "2",
    }

    update_stats(stats, trade)

    assert stats["market=SPOT"]["trades"] == 1
    assert stats["market=SPOT"]["wins"] == 1
    assert stats["market=SPOT"]["net_r"] == 2.0

    assert stats["side=LONG"]["trades"] == 1
    assert stats["trend=UPTREND"]["trades"] == 1


def test_empty_stats_has_expected_fields():
    stats = empty_stats()

    assert stats == {
        "trades": 0,
        "wins": 0,
        "losses": 0,
        "breakeven": 0,
        "net_r": 0.0,
        "sum_r2": 0.0,
    }


def test_validate_stats_accepts_consistent_statistics():
    stats = {
        "trades": 3,
        "wins": 1,
        "losses": 1,
        "breakeven": 1,
        "net_r": 0.5,
        "sum_r2": 2.25,
    }

    result = validate_stats(stats, "market=SPOT")

    assert result["trades"] == 3
    assert result["wins"] == 1
    assert result["net_r"] == 0.5


def test_validate_stats_rejects_inconsistent_counts():
    stats = {
        "trades": 3,
        "wins": 2,
        "losses": 2,
        "breakeven": 0,
        "net_r": 1.0,
        "sum_r2": 2.0,
    }

    with pytest.raises(ValueError):
        validate_stats(stats, "market=SPOT")


def test_validate_stats_rejects_negative_counts():
    stats = {
        "trades": -1,
        "wins": 0,
        "losses": 0,
        "breakeven": 0,
        "net_r": 0,
        "sum_r2": 0,
    }

    with pytest.raises(ValueError):
        validate_stats(stats, "market=SPOT")


def test_validate_stats_rejects_non_finite_values():
    stats = {
        "trades": 1,
        "wins": 1,
        "losses": 0,
        "breakeven": 0,
        "net_r": float("nan"),
        "sum_r2": 1,
    }

    with pytest.raises(ValueError):
        validate_stats(stats, "market=SPOT")


from market_context import historical_regime


def make_candles(count=110):
    candles = []

    for i in range(count):
        close = 100 + i * 0.5

        candles.append([
            i * 900000,
            close - 0.1,
            close + 0.4,
            close - 0.4,
            close,
            100 + i,
        ])

    return candles


def test_historical_regime_labels_market_context_without_future_candles():
    candles = make_candles()

    result = historical_regime(candles, 100, {"rsi": 62})

    assert result["trend_regime"] in {
        "UPTREND",
        "DOWNTREND",
        "SIDEWAYS",
    }

    assert result["volatility_regime"] in {
        "LOW_VOL",
        "NORMAL_VOL",
        "HIGH_VOL",
    }

    assert result["rsi_band"] == "60-70"


def test_historical_regime_does_not_use_future_candles():
    candles = make_candles()

    original = historical_regime(candles, 50, {"rsi": 55})

    # Modify only candles after the requested index.
    for i in range(51, len(candles)):
        candles[i] = [
            candles[i][0],
            9999,
            10000,
            9000,
            9500,
            999999,
        ]

    changed = historical_regime(candles, 50, {"rsi": 55})

    assert original == changed


def test_historical_regime_rejects_invalid_index():
    candles = make_candles()

    with pytest.raises(ValueError):
        historical_regime(candles, -1, {})

    with pytest.raises(ValueError):
        historical_regime(candles, len(candles), {})


def test_historical_regime_rejects_empty_candles():
    with pytest.raises(ValueError):
        historical_regime([], 0, {})


def test_historical_regime_rejects_invalid_ohlcv():
    candles = make_candles()
    candles[10][4] = float("nan")

    with pytest.raises(ValueError):
        historical_regime(candles, 50, {})


def test_historical_regime_rejects_unsorted_candles():
    candles = make_candles()
    candles[10][0] = candles[9][0]

    with pytest.raises(ValueError):
        historical_regime(candles, 50, {})


@pytest.mark.parametrize(
    ("rsi", "expected"),
    [
        (None, "unknown"),
        (29.9, "<30"),
        (30, "30-40"),
        (40, "40-50"),
        (50, "50-60"),
        (60, "60-70"),
        (70, "70+"),
        (100, "70+"),
        (-1, "unknown"),
        (101, "unknown"),
    ],
)
def test_historical_regime_rsi_bands(rsi, expected):
    result = historical_regime(
        make_candles(),
        50,
        {"rsi": rsi},
    )

    assert result["rsi_band"] == expected
