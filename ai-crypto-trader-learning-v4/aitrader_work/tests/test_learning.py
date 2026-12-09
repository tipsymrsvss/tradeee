from learn_from_backtest import bucket


def test_rsi_bucket_boundaries():
    assert bucket('29.9', [30, 40, 50], ['<30', '30-39', '40-49', '50']) == '<30'
    assert bucket('45', [30, 40, 50], ['<30', '30-39', '40-49', '50']) == '40-49'


def test_unknown_feature_bucket():
    assert bucket(None, [1, 2], ['low', 'mid', 'high']) == 'unknown'

from learn_from_backtest import context_keys, outcome, trade_identity


def test_trade_identity_is_stable_for_repeated_hourly_backtests():
    trade = {"market_type":"SPOT", "symbol":"BTC/USDT", "strategy":"ai", "side":"LONG", "entry_time":"2026-01-01T00:00:00+00:00"}
    assert trade_identity(trade) == trade_identity(dict(trade))


def test_learning_context_separates_spot_futures_and_market_regimes():
    spot = {"market_type":"SPOT", "side":"LONG", "trend_regime":"UPTREND", "volatility_regime":"LOW_VOL", "rsi_band":"50-60", "volume_band":"NORMAL"}
    futures = dict(spot, market_type="FUTURES")
    assert "market=SPOT" in context_keys(spot)
    assert "market=FUTURES" in context_keys(futures)
    assert context_keys(spot)[-1] != context_keys(futures)[-1]


def test_realized_pnl_is_used_to_classify_outcome():
    assert outcome({"pnl_quote":"2", "r_multiple":"-0.2"})[0] == 1
    assert outcome({"pnl_quote":"-1", "r_multiple":"0.4"})[0] == -1


from market_context import historical_regime


def test_historical_regime_labels_market_context_without_future_candles():
    candles = []
    for i in range(110):
        close = 100 + i * 0.5
        candles.append([i * 900000, close - 0.1, close + 0.4, close - 0.4, close, 100 + i])
    result = historical_regime(candles, 100, {"rsi": 62})
    assert result["trend_regime"] in {"UPTREND", "DOWNTREND", "SIDEWAYS"}
    assert result["volatility_regime"] in {"LOW_VOL", "NORMAL_VOL", "HIGH_VOL"}
    assert result["rsi_band"] == "60-70"
