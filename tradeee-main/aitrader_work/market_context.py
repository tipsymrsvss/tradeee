
"""Causal historical market-state descriptors shared by backtest and learning.

Only candles up to and including the signal candle are used.
No future candle data is accessed.
"""

from __future__ import annotations

import math
from typing import Any


def _finite(value: Any) -> float:
    """Convert a value to a finite float or raise ValueError."""
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid numeric candle value") from exc

    if not math.isfinite(result):
        raise ValueError("Non-finite candle value")

    return result


def _ema(values: list[float], period: int) -> float:
    """Calculate an EMA using an SMA seed."""
    if not values:
        raise ValueError("EMA requires at least one value")

    period = max(1, min(period, len(values)))

    seed = sum(values[:period]) / period
    alpha = 2.0 / (period + 1.0)

    result = seed

    for value in values[period:]:
        result = alpha * value + (1.0 - alpha) * result

    return result


def _rsi_band(value: Any) -> str:
    if value is None:
        return "unknown"

    try:
        rsi = float(value)
    except (TypeError, ValueError, OverflowError):
        return "unknown"

    if not math.isfinite(rsi) or not 0 <= rsi <= 100:
        return "unknown"

    if rsi < 30:
        return "<30"
    if rsi < 40:
        return "30-40"
    if rsi < 50:
        return "40-50"
    if rsi < 60:
        return "50-60"
    if rsi < 70:
        return "60-70"

    return "70+"


def historical_regime(
    candles: list[list],
    index: int,
    signal: dict,
) -> dict:
    """Describe market state using only candles available at signal time.

    Args:
        candles: Chronologically ordered OHLCV candles.
        index: Index of the signal candle in the original candle list.
        signal: Strategy signal dictionary; its RSI is used for RSI bucketing.

    Returns:
        A dictionary of stable market-regime descriptors.

    Raises:
        ValueError: If the requested candle window is invalid.
    """
    if not isinstance(candles, list) or not candles:
        raise ValueError("candles must be a non-empty list")

    if isinstance(index, bool) or not isinstance(index, int):
        raise ValueError("index must be an integer")

    if index < 0 or index >= len(candles):
        raise ValueError("index is outside the candle list")

    if not isinstance(signal, dict):
        signal = {}

    # Use at most 101 candles, ending exactly at the signal candle.
    window = candles[max(0, index - 100):index + 1]

    closes = []
    highs = []
    lows = []
    volumes = []
    previous_timestamp = None

    for candle in window:
        if not isinstance(candle, (list, tuple)) or len(candle) < 6:
            raise ValueError("Invalid OHLCV candle")

        timestamp = _finite(candle[0])
        open_price = _finite(candle[1])
        high = _finite(candle[2])
        low = _finite(candle[3])
        close = _finite(candle[4])
        volume = _finite(candle[5])

        if timestamp < 0:
            raise ValueError("Invalid candle timestamp")

        if previous_timestamp is not None and timestamp <= previous_timestamp:
            raise ValueError("Candles must be strictly chronological")

        if min(open_price, high, low, close) <= 0:
            raise ValueError("OHLC prices must be positive")

        if volume < 0:
            raise ValueError("Candle volume cannot be negative")

        if high < max(open_price, close, low):
            raise ValueError("Invalid candle high")

        if low > min(open_price, close, high):
            raise ValueError("Invalid candle low")

        previous_timestamp = timestamp

        closes.append(close)
        highs.append(high)
        lows.append(low)
        volumes.append(volume)

    price = closes[-1]

    # EMA uses available history only. With fewer than 50 candles,
    # the available sample is used rather than inventing missing data.
    ema_period = min(50, len(closes))
    ema = _ema(closes, ema_period)

    # Change over approximately 20 candles.
    lookback_index = max(0, len(closes) - 20)
    lookback_price = closes[lookback_index]

    change = (
        (price / lookback_price - 1.0) * 100.0
        if lookback_price > 0
        else 0.0
    )

    # True range includes gaps from the previous close.
    true_ranges = []

    start = max(0, len(closes) - 14)

    for i in range(start, len(closes)):
        if i == 0:
            previous_close = closes[i]
        else:
            previous_close = closes[i - 1]

        true_range = max(
            highs[i] - lows[i],
            abs(highs[i] - previous_close),
            abs(lows[i] - previous_close),
        )

        true_ranges.append(true_range)

    atr = (
        sum(true_ranges) / len(true_ranges)
        if true_ranges
        else 0.0
    )

    atr_pct = atr / price * 100.0 if price > 0 else 0.0

    # Compare current volume with preceding candles only.
    # The current candle is deliberately excluded from the average.
    previous_volumes = volumes[-21:-1]

    vol_avg = (
        sum(previous_volumes) / len(previous_volumes)
        if previous_volumes
        else 0.0
    )

    vol_ratio = (
        volumes[-1] / vol_avg
        if vol_avg > 0
        else 0.0
    )

    if price > ema * 1.003 and change > 1.0:
        trend = "UPTREND"
    elif price < ema * 0.997 and change < -1.0:
        trend = "DOWNTREND"
    else:
        trend = "SIDEWAYS"

    if atr_pct >= 1.5:
        volatility = "HIGH_VOL"
    elif atr_pct < 0.45:
        volatility = "LOW_VOL"
    else:
        volatility = "NORMAL_VOL"

    rsi_band = _rsi_band(signal.get("rsi"))

    if vol_ratio < 0.8:
        volume_band = "LOW"
    elif vol_ratio < 1.5:
        volume_band = "NORMAL"
    else:
        volume_band = "HIGH"

    return {
        "trend_regime": trend,
        "volatility_regime": volatility,
        "rsi_band": rsi_band,
        "volume_band": volume_band,
        "trend_change_20_pct": round(change, 4),
        "atr_pct": round(atr_pct, 4),
        "volume_ratio_context": round(vol_ratio, 4),
    }
