from backtest import summarize


def trade(symbol, entry, exit_, r=1.0, multiplier=1.0):
    return {
        "symbol": symbol, "strategy": "test", "side": "LONG",
        "entry_time": entry, "exit_time": exit_, "r_multiple": r,
        "net_return_pct": r, "outcome": "WIN" if r > 0 else "LOSS",
        "suggested_risk_multiplier": multiplier,
    }


def test_concurrent_positions_obey_combined_risk_limit():
    rows = [
        trade("A", "2026-01-01T00:00:00+00:00", "2026-01-01T02:00:00+00:00"),
        trade("B", "2026-01-01T00:30:00+00:00", "2026-01-01T03:00:00+00:00"),
        trade("C", "2026-01-01T01:00:00+00:00", "2026-01-01T04:00:00+00:00"),
    ]
    summary = summarize(rows, 1000, 0.02, max_open_positions=5, max_portfolio_risk=0.04)
    assert summary["trades"] == 2
    assert summary["portfolio_skipped_trades"] == 1
    assert rows[2]["skip_reason"] == "portfolio_risk_limit"


def test_limited_signal_uses_reduced_risk():
    rows = [trade("A", "2026-01-01T00:00:00+00:00", "2026-01-01T01:00:00+00:00", r=1, multiplier=0.25)]
    summary = summarize(rows, 1000, 0.01, max_open_positions=2, max_portfolio_risk=0.05)
    assert summary["ending_equity"] == 1002.5
    assert rows[0]["risk_pct_applied"] == 0.25
