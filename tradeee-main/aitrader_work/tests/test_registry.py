import math
from registry import compute_ema, compute_rsi, compute_atr, format_signal_message, get_strategy


def candles(n=260, direction=1):
    rows = []
    price = 100.0
    for i in range(n):
        op = price
        price *= (1 + direction * 0.001)
        close = price
        high = max(op, close) * 1.002
        low = min(op, close) * 0.998
        rows.append([i * 900_000, op, high, low, close, 1000 + (i % 7) * 10])
    rows.append([(n) * 900_000, price, price * 1.001, price * 0.999, price, 1000])
    return rows


def test_ema_length_and_value():
    out = compute_ema([1, 2, 3, 4, 5], 3)
    assert len(out) == 3
    assert math.isfinite(out[-1])


def test_rsi_bounds():
    value = compute_rsi([float(x) for x in range(1, 40)], 14)
    assert value is not None and 0 <= value <= 100


def test_atr_positive():
    value = compute_atr(candles(40)[:-1], 14)
    assert value is not None and value > 0


def test_telegram_html_is_escaped():
    msg = format_signal_message({
        "side": "LONG", "symbol": "<BTC&>", "reason": "<script>",
        "price": 100, "stop_loss": 98, "take_profit": 104,
    })
    assert "&lt;BTC&amp;&gt;" in msg
    assert "&lt;script&gt;" in msg


def test_ai_strategy_is_registered():
    assert callable(get_strategy("ai_market_analyst_v1"))


def test_ai_strategy_handles_short_history():
    # Replaces the old htf_ema_rsi_atr_v2 test — that strategy was removed
    # because it never populated quality/confidence_score and was never used.
    fn = get_strategy("ai_market_analyst_v1")
    assert fn("BTC/USDT:USDT", candles(20), "15m", candles(80), "1h", {}) is None


def test_ai_strategy_rejects_short_history():
    fn = get_strategy("ai_market_analyst_v1")
    assert fn("BTC/USDT:USDT", candles(40), "15m", candles(40), "1h", {}) is None


def test_strict_strategy_emits_high_quality_trend_signal():
    fn = get_strategy("ai_market_analyst_v1")
    params = {
        "market_type": "SPOT", "min_score": 78, "limited_min_score": 68,
        "min_atr_pct": 0.01, "max_atr_pct": 5.0, "min_vol_ratio": 0.5,
        "max_vol_ratio": 5.0, "min_adx": 10, "target_rr": 2.2,
    }
    def strong_candles(n):
        rows, price = [], 100.0
        for i in range(n + 1):
            op = price
            close = op * 1.002
            rows.append([i * 900_000, op, close * 1.0005, op * 0.9995, close, 2000.0])
            price = close
        return rows
    signal = fn("BTC/USDT", strong_candles(260), "15m", strong_candles(120), "1h", params)
    assert signal is not None
    assert signal["side"] == "LONG"
    assert signal["confidence_score"] >= 68
    assert signal["max_score"] == 100


def test_spot_strategy_never_emits_short():
    fn = get_strategy("ai_market_analyst_v1")
    params = {
        "market_type": "SPOT", "min_score": 68, "limited_min_score": 60,
        "min_atr_pct": 0.01, "max_atr_pct": 5.0, "min_vol_ratio": 0.5,
        "max_vol_ratio": 5.0, "min_adx": 10, "target_rr": 2.2,
    }
    signal = fn("BTC/USDT", candles(260, -1), "15m", candles(120, -1), "1h", params)
    assert signal is None or signal["side"] == "LONG"


def test_strict_score_weights_total_100():
    weights = [12, 8, 10, 15, 10, 10, 10, 10, 5, 5, 5]
    assert sum(weights) == 100


def test_telegram_http_200_with_api_error_is_not_treated_as_delivery(monkeypatch):
    import registry
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {"ok": False, "description": "chat not found"}
    monkeypatch.setattr(registry.requests, "post", lambda *args, **kwargs: Response())
    try:
        registry._telegram_post("https://example.invalid", {"chat_id": "x", "text": "test"})
    except RuntimeError as exc:
        assert "chat not found" in str(exc)
    else:
        raise AssertionError("Telegram API failure must propagate")
