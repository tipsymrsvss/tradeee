
def make_trade(
    symbol: str,
    strategy: str,
    side: str,
    signal_candle: list,
    entry_bar: list,
    signal: dict,
    base_ms: int,
    fee: float,
    slippage: float,
    max_bars: int,
    candles: list[list],
    entry_index: int,
) -> dict:
    side = str(side).upper()

    if side not in ("LONG", "SHORT"):
        raise ValueError("Invalid trade side")
    if not isinstance(signal, dict):
        raise ValueError("Signal must be a dictionary")
    if base_ms <= 0 or max_bars < 1:
        raise ValueError("Invalid timeframe or max_bars")
    if not 0 <= fee < 0.1 or not 0 <= slippage < 0.1:
        raise ValueError("Invalid fee or slippage")
    if entry_index < 0 or entry_index >= len(candles):
        raise ValueError("Invalid entry index")

    signal_candle = normalize_candle(signal_candle)
    entry_bar = normalize_candle(entry_bar)

    if signal_candle is None or entry_bar is None:
        raise ValueError("Invalid signal or entry candle")

    actual_entry_bar = normalize_candle(candles[entry_index])

    if actual_entry_bar is None or actual_entry_bar[0] != entry_bar[0]:
        raise ValueError("Entry candle does not match entry_index")

    if entry_bar[0] <= signal_candle[0]:
        raise ValueError("Entry must occur after signal candle")

    signal_price = finite_float(signal.get("price"))
    stop_price = finite_float(signal.get("stop_loss"))
    target_price = finite_float(signal.get("take_profit"))

    if any(
        value is None or value <= 0
        for value in (signal_price, stop_price, target_price)
    ):
        raise ValueError("Invalid signal price levels")

    if side == "LONG":
        if not stop_price < signal_price < target_price:
            raise ValueError("Invalid LONG signal geometry")
    else:
        if not target_price < signal_price < stop_price:
            raise ValueError("Invalid SHORT signal geometry")

    raw_entry = entry_bar[1]

    fill = raw_entry * (
        1 + slippage if side == "LONG"
        else 1 - slippage
    )

    if fill <= 0:
        raise ValueError("Invalid entry fill")

    # Preserve the original strategy SL/TP.
    # Do not shift levels when the next candle opens with a price gap.
    stop = stop_price
    target = target_price

    if stop <= 0 or target <= 0:
        raise ValueError("Invalid SL/TP")

    end_index = min(len(candles), entry_index + max_bars)

    if end_index <= entry_index:
        raise ValueError("No candles available after entry")

    exit_raw = None
    exit_timestamp = None
    outcome = "TIME_EXIT"

    for index in range(entry_index, end_index):
        bar = normalize_candle(candles[index])

        if bar is None:
            raise ValueError(
                f"Invalid candle during trade: index={index}"
            )

        timestamp, open_price, high, low, close, _ = bar

        if side == "LONG":
            # Gap through stop: fill at the worse opening price.
            if open_price <= stop:
                exit_raw = open_price
                outcome = "LOSS"

            # Gap through target: target is conservatively filled
            # at the target price, not at the better opening price.
            elif open_price >= target:
                exit_raw = target
                outcome = "WIN"

            # Intrabar stop has priority over target.
            elif low <= stop:
                exit_raw = stop
                outcome = "LOSS"

            elif high >= target:
                exit_raw = target
                outcome = "WIN"

        else:
            # Gap through stop: fill at the worse opening price.
            if open_price >= stop:
                exit_raw = open_price
                outcome = "LOSS"

            elif open_price <= target:
                exit_raw = target
                outcome = "WIN"

            # Intrabar stop has priority over target.
            elif high >= stop:
                exit_raw = stop
                outcome = "LOSS"

            elif low <= target:
                exit_raw = target
                outcome = "WIN"

        if exit_raw is not None:
            exit_timestamp = timestamp + base_ms
            break

    if exit_raw is None:
        last_bar = normalize_candle(candles[end_index - 1])

        if last_bar is None:
            raise ValueError("Invalid final candle")

        exit_raw = last_bar[4]
        exit_timestamp = last_bar[0] + base_ms
        outcome = "TIME_EXIT"

    if side == "LONG":
        exit_fill = exit_raw * (1 - slippage)
        gross = (exit_fill - fill) / fill

        stop_exit_fill = stop * (1 - slippage)

        # Absolute distance also handles entry gaps beyond the stop.
        stop_loss_fraction = abs(fill - stop_exit_fill) / fill

    else:
        exit_fill = exit_raw * (1 + slippage)
        gross = (fill - exit_fill) / fill

        stop_exit_fill = stop * (1 + slippage)

        stop_loss_fraction = abs(stop_exit_fill - fill) / fill

    net = gross - fee - fee * (exit_fill / fill)

    effective_risk = (
        stop_loss_fraction
        + fee
        + fee * (stop_exit_fill / fill)
    )

    if not math.isfinite(effective_risk) or effective_risk <= 0:
        raise ValueError("Invalid effective risk")

    r_multiple = net / effective_risk

    def iso_time(timestamp: int) -> str:
        return datetime.fromtimestamp(
            timestamp / 1000,
            timezone.utc,
        ).isoformat()

    headlines = signal.get("news_headlines", [])

    if isinstance(headlines, (list, tuple)):
        headlines = " | ".join(str(item) for item in headlines)
    else:
        headlines = str(headlines or "")

    multiplier = finite_float(
        signal.get("suggested_risk_multiplier", 1.0),
        1.0,
    )

    multiplier = min(1.0, max(0.0, multiplier))

    return {
        "symbol": symbol,
        "strategy": strategy,
        "side": side,
        "signal_time": iso_time(signal_candle[0]),
        "entry_time": iso_time(entry_bar[0]),
        "entry": round(fill, 12),
        "stop_loss": round(stop, 12),
        "take_profit": round(target, 12),
        "exit_time": iso_time(exit_timestamp),
        "exit": round(exit_fill, 12),
        "outcome": outcome,
        "gross_return_pct": gross * 100,
        "net_return_pct": net * 100,
        "risk_pct": effective_risk * 100,
        "risk_fraction": effective_risk,
        "r_multiple": r_multiple,
        "bars_held": max(
            1,
            (exit_timestamp - entry_bar[0]) // base_ms,
        ),
        "confidence_score": signal.get("confidence_score"),
        "quality": signal.get("quality", "HIGH"),
        "suggested_risk_multiplier": multiplier,
        "regime": signal.get("regime"),
        "rsi": signal.get("rsi"),
        "vol_ratio": signal.get("vol_ratio"),
        "news_sentiment_band": signal.get(
            "news_sentiment_band", "unknown"
        ),
        "news_sentiment_score": signal.get(
            "news_sentiment_score", 0
        ),
        "news_count": signal.get("news_count", 0),
        "news_headlines": headlines,
        "reason": str(signal.get("reason", "")),
    }
