
import pytest

from backtest import (
    summarize,
    tf_ms,
    normalize_candle,
    normalize_candles,
    make_trade,
)


def trade(
    symbol,
    entry,
    exit_,
    r=1.0,
    multiplier=1.0,
    side="LONG",
):
    return {
        "symbol": symbol,
        "strategy": "test",
        "side": side,
        "entry_time": entry,
        "exit_time": exit_,
        "r_multiple": r,
        "net_return_pct": r,
        "outcome": "WIN" if r > 0 else "LOSS",
        "suggested_risk_multiplier": multiplier,
    }


def test_concurrent_positions_obey_combined_risk_limit():
    rows = [
        trade("A", "2026-01-01T00:00:00+00:00", "2026-01-01T02:00:00+00:00"),
        trade("B", "2026-01-01T00:30:00+00:00", "2026-01-01T03:00:00+00:00"),
        trade("C", "2026-01-01T01:00:00+00:00", "2026-01-01T04:00:00+00:00"),
    ]

    summary = summarize(
        rows,
        1000,
        0.02,
        max_open_positions=5,
        max_portfolio_risk=0.04,
    )

    assert summary["trades"] == 2
    assert summary["portfolio_skipped_trades"] == 1
    assert rows[2]["skip_reason"] == "portfolio_risk_limit"


def test_limited_signal_uses_reduced_risk():
    rows = [
        trade(
            "A",
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T01:00:00+00:00",
            r=1,
            multiplier=0.25,
        )
    ]

    summary = summarize(
        rows,
        1000,
        0.01,
        max_open_positions=2,
        max_portfolio_risk=0.05,
    )

    assert summary["ending_equity"] == 1002.5
    assert rows[0]["risk_pct_applied"] == 0.25


def test_position_limit_is_enforced():
    rows = [
        trade("A", "2026-01-01T00:00:00+00:00", "2026-01-01T03:00:00+00:00"),
        trade("B", "2026-01-01T00:10:00+00:00", "2026-01-01T03:00:00+00:00"),
    ]

    summary = summarize(
        rows,
        1000,
        0.01,
        max_open_positions=1,
        max_portfolio_risk=0.05,
    )

    assert summary["trades"] == 1
    assert summary["portfolio_skipped_trades"] == 1
    assert rows[1]["skip_reason"] == "max_open_positions"


def test_closed_position_releases_portfolio_risk():
    rows = [
        trade("A", "2026-01-01T00:00:00+00:00", "2026-01-01T01:00:00+00:00"),
        trade("B", "2026-01-01T01:00:00+00:00", "2026-01-01T02:00:00+00:00"),
    ]

    summary = summarize(
        rows,
        1000,
        0.02,
        max_open_positions=1,
        max_portfolio_risk=0.02,
    )

    assert summary["trades"] == 2
    assert summary["portfolio_skipped_trades"] == 0


def test_invalid_trade_timestamp_is_skipped():
    rows = [
        trade("A", "invalid-date", "2026-01-01T01:00:00+00:00"),
    ]

    summary = summarize(
        rows,
        1000,
        0.01,
        max_portfolio_risk=0.05,
    )

    assert summary["trades"] == 0
    assert summary["portfolio_skipped_trades"] == 1
    assert rows[0]["skip_reason"] == "invalid_timestamp"


def test_exit_before_entry_is_skipped():
    rows = [
        trade("A", "2026-01-01T02:00:00+00:00", "2026-01-01T01:00:00+00:00"),
    ]

    summary = summarize(
        rows,
        1000,
        0.01,
        max_portfolio_risk=0.05,
    )

    assert summary["trades"] == 0
    assert rows[0]["skip_reason"] == "invalid_exit_before_entry"


def test_short_trade_is_counted_separately():
    rows = [
        trade(
            "A",
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T01:00:00+00:00",
            r=1,
            side="SHORT",
        )
    ]

    summary = summarize(
        rows,
        1000,
        0.01,
        max_portfolio_risk=0.05,
    )

    assert summary["short_trades"] == 1
    assert summary["long_trades"] == 0
    assert summary["short_win_rate_pct"] == 100


def test_invalid_portfolio_limits_are_rejected():
    with pytest.raises(ValueError):
        summarize([], 1000, 0.01, max_open_positions=0)

    with pytest.raises(ValueError):
        summarize([], 1000, 0.01, max_portfolio_risk=0)


def test_timeframe_conversion():
    assert tf_ms("15m") == 900000
    assert tf_ms("1h") == 3600000
    assert tf_ms("1d") == 86400000


def test_invalid_timeframe_is_rejected():
    with pytest.raises(ValueError):
        tf_ms("0m")

    with pytest.raises(ValueError):
        tf_ms("abc")


def test_invalid_candle_is_rejected():
    assert normalize_candle([1000, 10, 9, 8, 10, 100]) is None
    assert normalize_candle([1000, 10, 12, 8, 10, -1]) is None
    assert normalize_candle([1000, 0, 12, 8, 10, 100]) is None


def test_duplicate_candles_are_deduplicated():
    rows = [
        [1000, 10, 12, 8, 11, 100],
        [1000, 10, 13, 8, 12, 120],
        [2000, 12, 14, 11, 13, 90],
    ]

    result = normalize_candles(rows)

    assert len(result) == 2
    assert result[0][0] == 1000
    assert result[0][4] == 12


def test_long_trade_stop_wins_when_both_levels_hit():
    candles = [
        [0, 100, 101, 99, 100, 100],
        [900000, 100, 112, 88, 100, 100],
    ]

    signal = {
        "price": 100,
        "stop_loss": 90,
        "take_profit": 110,
        "suggested_risk_multiplier": 1,
    }

    result = make_trade(
        "BTC/USDT",
        "test",
        "LONG",
        candles[0],
        candles[1],
        signal,
        900000,
        0,
        0,
        1,
        candles,
        1,
    )

    assert result["outcome"] == "LOSS"
    assert result["exit"] == 90


def test_short_trade_stop_wins_when_both_levels_hit():
    candles = [
        [0, 100, 101, 99, 100, 100],
        [900000, 100, 112, 88, 100, 100],
    ]

    signal = {
        "price": 100,
        "stop_loss": 110,
        "take_profit": 90,
    }

    result = make_trade(
        "BTC/USDT",
        "test",
        "SHORT",
        candles[0],
        candles[1],
        signal,
        900000,
        0,
        0,
        1,
        candles,
        1,
    )

    assert result["outcome"] == "LOSS"
    assert result["exit"] == 110


def test_long_stop_gap_uses_worse_open_price():
    candles = [
        [0, 100, 101, 99, 100, 100],
        [900000, 85, 95, 80, 90, 100],
    ]

    signal = {
        "price": 100,
        "stop_loss": 90,
        "take_profit": 110,
    }

    result = make_trade(
        "BTC/USDT",
        "test",
        "LONG",
        candles[0],
        candles[1],
        signal,
        900000,
        0,
        0,
        1,
        candles,
        1,
    )

    assert result["outcome"] == "LOSS"
    assert result["exit"] == 85


def test_short_stop_gap_uses_worse_open_price():
    candles = [
        [0, 100, 101, 99, 100, 100],
        [900000, 115, 120, 110, 118, 100],
    ]

    signal = {
        "price": 100,
        "stop_loss": 110,
        "take_profit": 90,
    }

    result = make_trade(
        "BTC/USDT",
        "test",
        "SHORT",
        candles[0],
        candles[1],
        signal,
        900000,
        0,
        0,
        1,
        candles,
        1,
    )

    assert result["outcome"] == "LOSS"
    assert result["exit"] == 115


def test_entry_index_must_match_entry_candle():
    candles = [
        [0, 100, 101, 99, 100, 100],
        [900000, 100, 102, 98, 101, 100],
    ]

    signal = {
        "price": 100,
        "stop_loss": 90,
        "take_profit": 110,
    }

    with pytest.raises(ValueError):
        make_trade(
            "BTC/USDT",
            "test",
            "LONG",
            candles[0],
            candles[0],
            signal,
            900000,
            0,
            0,
            1,
            candles,
            1,
        )
