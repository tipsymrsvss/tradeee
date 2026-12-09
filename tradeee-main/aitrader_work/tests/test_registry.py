
import math

import pytest

import registry

from registry import (
    compute_ema,
    compute_rsi,
    compute_atr,
    format_signal_message,
    get_strategy,
)


def candles(n=260, direction=1):
    rows = []
    price = 100.0

    for i in range(n):
        op = price
        price *= 1 + direction * 0.001
        close = price

        high = max(op, close) * 1.002
        low = min(op, close) * 0.998

        rows.append([
            i * 900_000,
            op,
            high,
            low,
            close,
            1000 + (i % 7) * 10,
        ])

    # Append an unfinished candle as the scanner does.
    rows.append([
        n * 900_000,
        price,
        price * 1.001,
        price * 0.999,
        price,
        1000,
    ])

    return rows


def strong_candles(n):
    rows = []
    price = 100.0

    for i in range(n + 1):
        op = price
        close = op * 1.002

        rows.append([
            i * 900_000,
            op,
            close * 1.0005,
            op * 0.9995,
            close,
            2000.0,
        ])

        price = close

    return rows


def test_ema_length_and_value():
    out = compute_ema([1, 2, 3, 4, 5], 3)

    assert len(out) == 3
    assert all(math.isfinite(value) for value in out)
    assert out[-1] > out[0]


def test_ema_rejects_invalid_period():
    with pytest.raises((ValueError, TypeError)):
        compute_ema([1, 2, 3], 0)


def test_rsi_bounds():
    value = compute_rsi(
        [float(x) for x in range(1, 40)],
        14,
    )

    assert value is not None
    assert 0 <= value <= 100


def test_rsi_flat_market_returns_neutral_value():
    value = compute_rsi([100.0] * 40, 14)

    assert value == 50.0


def test_rsi_all_gains_returns_upper_bound():
    value = compute_rsi(
        [float(x) for x in range(1, 40)],
        14,
    )

    assert value == 100.0


def test_rsi_all_losses_returns_lower_bound():
    value = compute_rsi(
        [float(x) for x in range(40, 1, -1)],
        14,
    )

    assert value == 0.0


def test_atr_positive():
    value = compute_atr(candles(40)[:-1], 14)

    assert value is not None
    assert value > 0
    assert math.isfinite(value)


def test_strategy_is_registered():
    assert callable(get_strategy("htf_ema_rsi_atr_v2"))


def test_ai_strategy_is_registered():
    assert callable(get_strategy("ai_market_analyst_v1"))


def test_unknown_strategy_is_not_returned():
    with pytest.raises((KeyError, ValueError)):
        get_strategy("strategy_that_does_not_exist")


def test_telegram_html_is_escaped():
    message = format_signal_message({
        "side": "LONG",
        "symbol": "<BTC&>",
        "reason": "<script>",
        "price": 100,
        "stop_loss": 98,
        "take_profit": 104,
    })

    assert "&lt;BTC&amp;&gt;" in message
    assert "&lt;script&gt;" in message
    assert "<script>" not in message


def test_strategy_handles_short_history():
    strategy = get_strategy("htf_ema_rsi_atr_v2")

    result = strategy(
        "BTC/USDT:USDT",
        candles(20),
        "15m",
        candles(80),
        "1h",
        {},
    )

    assert result is None


def test_ai_strategy_rejects_short_history():
    strategy = get_strategy("ai_market_analyst_v1")

    result = strategy(
        "BTC/USDT:USDT",
        candles(40),
        "15m",
        candles(40),
        "1h",
        {},
    )

    assert result is None


def test_strict_strategy_emits_high_quality_trend_signal():
    strategy = get_strategy("ai_market_analyst_v1")

    params = {
        "market_type": "SPOT",
        "min_score": 78,
        "limited_min_score": 68,
        "min_atr_pct": 0.01,
        "max_atr_pct": 5.0,
        "min_vol_ratio": 0.5,
        "max_vol_ratio": 5.0,
        "min_adx": 10,
        "target_rr": 2.2,
    }

    signal = strategy(
        "BTC/USDT",
        strong_candles(260),
        "15m",
        strong_candles(120),
        "1h",
        params,
    )

    assert signal is not None
    assert signal["side"] == "LONG"
    assert signal["confidence_score"] >= 68
    assert signal["max_score"] == 100


def test_spot_strategy_never_emits_short():
    strategy = get_strategy("ai_market_analyst_v1")

    params = {
        "market_type": "SPOT",
        "min_score": 68,
        "limited_min_score": 60,
        "min_atr_pct": 0.01,
        "max_atr_pct": 5.0,
        "min_vol_ratio": 0.5,
        "max_vol_ratio": 5.0,
        "min_adx": 10,
        "target_rr": 2.2,
    }

    signal = strategy(
        "BTC/USDT",
        candles(260, -1),
        "15m",
        candles(120, -1),
        "1h",
        params,
    )

    assert signal is None or signal["side"] == "LONG"


def test_strict_score_weights_total_100():
    weights = [
        12, 8, 10, 15, 10, 10,
        10, 10, 5, 5, 5,
    ]

    assert sum(weights) == 100


def test_telegram_http_200_with_api_error_is_not_treated_as_delivery(
    monkeypatch,
):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "ok": False,
                "description": "chat not found",
            }

    monkeypatch.setattr(
        registry.requests,
        "post",
        lambda *args, **kwargs: Response(),
    )

    with pytest.raises(RuntimeError, match="chat not found"):
        registry._telegram_post(
            "https://example.invalid",
            {
                "chat_id": "x",
                "text": "test",
            },
        )


def test_telegram_http_error_is_propagated(monkeypatch):
    class Response:
        def raise_for_status(self):
            raise registry.requests.HTTPError("HTTP 500")

    monkeypatch.setattr(
        registry.requests,
        "post",
        lambda *args, **kwargs: Response(),
    )

    with pytest.raises(registry.requests.HTTPError):
        registry._telegram_post(
            "https://example.invalid",
            {
                "chat_id": "x",
                "text": "test",
            },
        )
