
import html
import math
import os
from typing import Any, Callable, Dict, List, Optional

import requests


StrategyFunc = Callable[
    [str, List[list], str, Optional[List[list]], str, Dict[str, Any]],
    Optional[Dict[str, Any]],
]
AlertSenderFunc = Callable[[List[Dict[str, Any]], Dict[str, Any]], None]

STRATEGY_REGISTRY: Dict[str, StrategyFunc] = {}
ALERT_REGISTRY: Dict[str, AlertSenderFunc] = {}


def register_strategy(name: str) -> Callable[[StrategyFunc], StrategyFunc]:
    def decorator(func: StrategyFunc) -> StrategyFunc:
        STRATEGY_REGISTRY[name] = func
        return func
    return decorator


def register_alert(name: str) -> Callable[[AlertSenderFunc], AlertSenderFunc]:
    def decorator(func: AlertSenderFunc) -> AlertSenderFunc:
        ALERT_REGISTRY[name] = func
        return func
    return decorator


def get_strategy(name: str) -> StrategyFunc:
    if name not in STRATEGY_REGISTRY:
        raise KeyError(f"Unknown strategy: {name}")
    return STRATEGY_REGISTRY[name]


def get_alert(name: str) -> AlertSenderFunc:
    if name not in ALERT_REGISTRY:
        raise KeyError(f"Unknown alert sender: {name}")
    return ALERT_REGISTRY[name]


def _finite_number(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _number(value: Any, default: float) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _positive_int(value: Any, default: int) -> int:
    try:
        result = int(value)
        return result if result > 0 else default
    except (TypeError, ValueError, OverflowError):
        return default


def _valid_ohlcv(rows: Optional[List[list]]) -> bool:
    if not isinstance(rows, (list, tuple)) or not rows:
        return False

    previous_timestamp = -1

    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            return False

        if not all(_finite_number(x) for x in row[:6]):
            return False

        timestamp = float(row[0])
        open_price = float(row[1])
        high = float(row[2])
        low = float(row[3])
        close = float(row[4])
        volume = float(row[5])

        if timestamp < 0 or timestamp <= previous_timestamp:
            return False

        if min(open_price, high, low, close) <= 0 or volume < 0:
            return False

        if high < max(open_price, close, low):
            return False

        if low > min(open_price, close, high):
            return False

        previous_timestamp = timestamp

    return True


def resolve_telegram_credentials(
    cfg: Optional[Dict[str, Any]] = None,
    bot_token_env: str = "TELEGRAM_BOT_TOKEN",
    chat_id_env: str = "TELEGRAM_CHAT_ID",
) -> tuple[str, str]:
    cfg = cfg if isinstance(cfg, dict) else {}

    token_env = cfg.get("bot_token_env", bot_token_env)
    chat_env = cfg.get("chat_id_env", chat_id_env)

    if not isinstance(token_env, str) or not token_env.strip():
        token_env = bot_token_env
    if not isinstance(chat_env, str) or not chat_env.strip():
        chat_env = chat_id_env

    return (
        os.getenv(token_env, "").strip(),
        os.getenv(chat_env, "").strip(),
    )


def _telegram_post(url: str, payload: Dict[str, Any]) -> None:
    response = requests.post(url, json=payload, timeout=15)
    response.raise_for_status()

    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(
            "Telegram returned a non-JSON response"
        ) from exc

    if not isinstance(data, dict) or data.get("ok") is not True:
        raise RuntimeError(f"Telegram rejected the message: {data}")


def send_telegram_text(
    text: str,
    bot_token_env: str = "TELEGRAM_BOT_TOKEN",
    chat_id_env: str = "TELEGRAM_CHAT_ID",
    cfg: Optional[Dict[str, Any]] = None,
) -> None:
    bot_token, chat_id = resolve_telegram_credentials(
        cfg=cfg,
        bot_token_env=bot_token_env,
        chat_id_env=chat_id_env,
    )

    if not bot_token or not chat_id or not isinstance(text, str) or not text:
        raise RuntimeError("Telegram credentials or message are missing")

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"

    # Plain text mode: splitting cannot break HTML tags.
    for start in range(0, len(text), 3800):
        part = text[start:start + 3800]
        _telegram_post(
            url,
            {
                "chat_id": chat_id,
                "text": part,
                "disable_web_page_preview": True,
            },
        )


def compute_ema(values: List[float], period: int) -> List[float]:
    if period <= 0 or not isinstance(values, (list, tuple)):
        return []

    if len(values) < period:
        return []

    if not all(_finite_number(x) for x in values):
        return []

    values = [float(x) for x in values]

    if any(x <= 0 for x in values):
        return []

    alpha = 2.0 / (period + 1.0)
    seed = sum(values[:period]) / float(period)
    emas = [seed]

    for price in values[period:]:
        emas.append((price - emas[-1]) * alpha + emas[-1])

    return emas


def compute_rsi(
    closes: List[float],
    period: int = 14,
) -> Optional[float]:
    if (
        period <= 0
        or not isinstance(closes, (list, tuple))
        or len(closes) <= period
        or not all(_finite_number(x) for x in closes)
    ):
        return None

    closes = [float(x) for x in closes]

    if any(x <= 0 for x in closes):
        return None

    gains: List[float] = []
    losses: List[float] = []

    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))

    avg_gain = sum(gains[:period]) / float(period)
    avg_loss = sum(losses[:period]) / float(period)

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / float(period)
        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / float(period)

    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0 else 50.0

    if avg_gain == 0.0:
        return 0.0

    rs = avg_gain / avg_loss
    result = 100.0 - (100.0 / (1.0 + rs))

    return result if math.isfinite(result) else None


def compute_atr(
    ohlcv: List[list],
    period: int = 14,
) -> Optional[float]:
    if (
        period <= 0
        or not isinstance(ohlcv, (list, tuple))
        or len(ohlcv) <= period
        or not _valid_ohlcv(ohlcv)
    ):
        return None

    trs: List[float] = []

    for i in range(1, len(ohlcv)):
        high = float(ohlcv[i][2])
        low = float(ohlcv[i][3])
        prev_close = float(ohlcv[i - 1][4])

        tr = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close),
        )
        trs.append(tr)

    atr = sum(trs[:period]) / float(period)

    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / float(period)

    return atr if math.isfinite(atr) and atr > 0 else None


def format_price(value: float) -> str:
    if not _finite_number(value) or float(value) <= 0:
        return "0"

    value = float(value)

    if value >= 100:
        return f"{value:.2f}"
    if value >= 1:
        return f"{value:.4f}"
    return f"{value:.6f}"


def format_signal_message(signal: Dict[str, Any]) -> str:
    if not isinstance(signal, dict):
        return "Invalid signal"

    symbol = signal.get("symbol", "UNKNOWN")
    side = signal.get("side", "SIGNAL")
    timeframe = signal.get("timeframe", "")
    htf = signal.get("htf_timeframe", "")
    price = signal.get("price")
    sl = signal.get("stop_loss")
    tp = signal.get("take_profit")
    rr = signal.get("rr")
    rsi = signal.get("rsi")
    vol_ratio = signal.get("vol_ratio")
    reason = signal.get("reason", "")

    lines = [
        f"<b>{html.escape(str(side))}</b> | "
        f"<code>{html.escape(str(symbol))}</code>"
    ]

    if timeframe:
        tf_label = f"{timeframe} (HTF: {htf})" if htf else timeframe
        lines.append(
            f"TF: <code>{html.escape(str(tf_label))}</code>"
        )

    if _finite_number(price) and float(price) > 0:
        lines.append(
            f"Entry: <code>{format_price(float(price))}</code>"
        )

    if _finite_number(sl) and float(sl) > 0:
        lines.append(
            f"SL: <code>{format_price(float(sl))}</code>"
        )

    if _finite_number(tp) and float(tp) > 0:
        lines.append(
            f"TP: <code>{format_price(float(tp))}</code>"
        )

    if _finite_number(rr) and float(rr) > 0:
        lines.append(f"R:R: <code>1:{float(rr):.1f}</code>")

    if _finite_number(signal.get("confidence_score")):
        lines.append(
            f"Score: <code>{float(signal['confidence_score']):.0f}/100</code> "
            f"| Quality: <code>{html.escape(str(signal.get('quality', 'HIGH')))}</code>"
        )

    if signal.get("quality") == "LIMITED":
        multiplier = signal.get("suggested_risk_multiplier", 0.25)
        if _finite_number(multiplier):
            lines.append(
                f"Limited entry: <code>{float(multiplier):.2f}x normal risk</code>"
            )

    if _finite_number(signal.get("adx")):
        lines.append(
            f"ADX: <code>{float(signal['adx']):.1f}</code>"
        )

    if _finite_number(rsi):
        lines.append(f"RSI: <code>{float(rsi):.1f}</code>")

    if _finite_number(vol_ratio):
        lines.append(
            f"Vol Ratio: <code>{float(vol_ratio):.2f}x</code>"
        )

    if signal.get("news_sentiment_band"):
        news_score = _number(
            signal.get("news_sentiment_score", 0), 0
        )
        lines.append(
            f"News: <code>{html.escape(str(signal.get('news_sentiment_band')))} "
            f"({news_score:+.0f})</code>"
        )

        headlines = signal.get("news_headlines", [])
        if isinstance(headlines, (list, tuple)):
            for headline in headlines[:2]:
                lines.append(
                    f"• {html.escape(str(headline)[:180])}"
                )

    if reason:
        lines.append(
            f"Reason: {html.escape(str(reason)[:1000])}"
        )

    return "\n".join(lines)


def _htf_bias(
    htf_ohlcv: Optional[List[list]],
    htf_ema_period: int,
) -> Optional[str]:
    if not _valid_ohlcv(htf_ohlcv):
        return "NEUTRAL"

    if len(htf_ohlcv) < htf_ema_period + 2:
        return "NEUTRAL"

    # The final candle is treated as potentially unfinished.
    closed_htf = htf_ohlcv[:-1]
    closes = [float(row[4]) for row in closed_htf]

    ema_series = compute_ema(closes, htf_ema_period)

    if not ema_series:
        return None

    last_close = closes[-1]
    last_ema = ema_series[-1]

    if last_close > last_ema:
        return "LONG"
    if last_close < last_ema:
        return "SHORT"

    return "NEUTRAL"


def _valid_market_type(params: Dict[str, Any]) -> Optional[str]:
    market_type = str(
        params.get("market_type", "FUTURES")
    ).upper()

    return market_type if market_type in ("SPOT", "FUTURES") else None


@register_strategy("htf_ema_rsi_atr")
def htf_ema_rsi_atr(
    symbol: str,
    ohlcv: List[list],
    timeframe: str,
    htf_ohlcv: Optional[List[list]],
    htf_timeframe: str,
    params: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    params = params if isinstance(params, dict) else {}

    fast_period = _positive_int(params.get("fast_ema", 12), 12)
    slow_period = _positive_int(params.get("slow_ema", 34), 34)
    trend_period = _positive_int(params.get("trend_ema", 100), 100)
    htf_ema_period = _positive_int(params.get("htf_ema_period", 50), 50)
    rsi_period = _positive_int(params.get("rsi_period", 14), 14)
    vol_period = _positive_int(params.get("vol_period", 20), 20)
    atr_period = _positive_int(params.get("atr_period", 14), 14)

    rsi_long_min = _number(params.get("rsi_long_min", 52), 52)
    rsi_long_max = _number(params.get("rsi_long_max", 72), 72)
    rsi_short_min = _number(params.get("rsi_short_min", 28), 28)
    rsi_short_max = _number(params.get("rsi_short_max", 48), 48)

    vol_mult = _number(params.get("vol_mult", 1.6), 1.6)
    sl_atr_mult = _number(params.get("sl_atr_mult", 1.5), 1.5)
    tp_atr_mult = _number(params.get("tp_atr_mult", 3.0), 3.0)
    min_atr_pct = _number(params.get("min_atr_pct", 0.15), 0.15)

    market_type = _valid_market_type(params)

    if (
        market_type is None
        or not _valid_ohlcv(ohlcv)
        or sl_atr_mult <= 0
        or tp_atr_mult <= 0
        or vol_mult < 0
        or min_atr_pct < 0
        or rsi_long_min > rsi_long_max
        or rsi_short_min > rsi_short_max
    ):
        return None

    min_candles = max(
        trend_period + 6,
        slow_period + 6,
        rsi_period + 6,
        atr_period + 6,
        vol_period + 6,
    )

    if len(ohlcv) < min_candles:
        return None

    closed_candles = ohlcv[:-1]
    closes = [float(row[4]) for row in closed_candles]
    volumes = [float(row[5]) for row in closed_candles]

    fast_series = compute_ema(closes, fast_period)
    slow_series = compute_ema(closes, slow_period)
    trend_series = compute_ema(closes, trend_period)

    if (
        len(fast_series) < 2
        or len(slow_series) < 2
        or not trend_series
    ):
        return None

    rsi_val = compute_rsi(closes, rsi_period)
    atr_val = compute_atr(closed_candles, atr_period)

    if rsi_val is None or atr_val is None or atr_val <= 0:
        return None

    avg_vol = sum(volumes[-vol_period - 1:-1]) / float(vol_period)
    curr_vol = volumes[-1]

    if avg_vol <= 0:
        return None

    vol_ratio = curr_vol / avg_vol

    if vol_ratio < vol_mult:
        return None

    entry_price = closes[-1]

    if entry_price <= 0:
        return None

    atr_pct = (atr_val / entry_price) * 100.0

    if atr_pct < min_atr_pct:
        return None

    bias = _htf_bias(htf_ohlcv, htf_ema_period)
    last_ts = closed_candles[-1][0]

    prev_fast, curr_fast = fast_series[-2], fast_series[-1]
    prev_slow, curr_slow = slow_series[-2], slow_series[-1]
    curr_trend = trend_series[-1]

    rr = tp_atr_mult / sl_atr_mult

    long_ok = (
        bias in ("LONG", "NEUTRAL")
        and prev_fast <= prev_slow
        and curr_fast > curr_slow
        and entry_price > curr_trend
        and curr_fast > curr_trend
        and rsi_long_min <= rsi_val <= rsi_long_max
    )

    if long_ok:
        return {
            "symbol": symbol,
            "side": "LONG",
            "timeframe": timeframe,
            "htf_timeframe": htf_timeframe,
            "price": entry_price,
            "stop_loss": entry_price - atr_val * sl_atr_mult,
            "take_profit": entry_price + atr_val * tp_atr_mult,
            "rr": rr,
            "rsi": rsi_val,
            "vol_ratio": vol_ratio,
            "timestamp": last_ts,
            "reason": (
                f"HTF {bias} + EMA {fast_period}/{slow_period} "
                f"cross + EMA {trend_period}"
            ),
        }

    if market_type == "SPOT":
        return None

    short_ok = (
        bias in ("SHORT", "NEUTRAL")
        and prev_fast >= prev_slow
        and curr_fast < curr_slow
        and entry_price < curr_trend
        and curr_fast < curr_trend
        and rsi_short_min <= rsi_val <= rsi_short_max
    )

    if short_ok:
        return {
            "symbol": symbol,
            "side": "SHORT",
            "timeframe": timeframe,
            "htf_timeframe": htf_timeframe,
            "price": entry_price,
            "stop_loss": entry_price + atr_val * sl_atr_mult,
            "take_profit": entry_price - atr_val * tp_atr_mult,
            "rr": rr,
            "rsi": rsi_val,
            "vol_ratio": vol_ratio,
            "timestamp": last_ts,
            "reason": (
                f"HTF {bias} + EMA {fast_period}/{slow_period} "
                f"cross + EMA {trend_period}"
            ),
        }

    return None


@register_strategy("htf_ema_rsi_atr_v2")
def htf_ema_rsi_atr_v2(
    symbol: str,
    ohlcv: List[list],
    timeframe: str,
    htf_ohlcv: Optional[List[list]],
    htf_timeframe: str,
    params: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    params = params if isinstance(params, dict) else {}

    fast_period = _positive_int(params.get("fast_ema", 9), 9)
    slow_period = _positive_int(params.get("slow_ema", 21), 21)
    trend_period = _positive_int(params.get("trend_ema", 100), 100)
    htf_ema_period = _positive_int(params.get("htf_ema_period", 50), 50)
    rsi_period = _positive_int(params.get("rsi_period", 14), 14)
    vol_period = _positive_int(params.get("vol_period", 20), 20)
    atr_period = _positive_int(params.get("atr_period", 14), 14)
    lookback_swings = _positive_int(params.get("lookback_swings", 10), 10)

    rsi_long_min = _number(params.get("rsi_long_min", 50), 50)
    rsi_long_max = _number(params.get("rsi_long_max", 70), 70)
    rsi_short_min = _number(params.get("rsi_short_min", 30), 30)
    rsi_short_max = _number(params.get("rsi_short_max", 50), 50)

    vol_mult = _number(params.get("vol_mult", 1.4), 1.4)
    sl_atr_mult = _number(params.get("sl_atr_mult", 1.5), 1.5)
    tp_atr_mult = _number(params.get("tp_atr_mult", 3.0), 3.0)
    min_atr_pct = _number(params.get("min_atr_pct", 0.18), 0.18)
    max_body_atr_mult = _number(params.get("max_body_atr_mult", 2.0), 2.0)
    max_ext_atr_mult = _number(params.get("max_ext_atr_mult", 2.2), 2.2)
    require_trend_slope = bool(params.get("require_trend_slope", True))
    min_close_location = _number(params.get("min_close_location", 0.65), 0.65)
    max_vol_ratio = _number(params.get("max_vol_ratio", 5.0), 5.0)

    market_type = _valid_market_type(params)

    if (
        market_type is None
        or not _valid_ohlcv(ohlcv)
        or sl_atr_mult <= 0
        or tp_atr_mult <= 0
        or max_body_atr_mult <= 0
        or max_ext_atr_mult <= 0
        or not 0 <= min_close_location <= 1
        or vol_mult < 0
        or max_vol_ratio < vol_mult
        or rsi_long_min > rsi_long_max
        or rsi_short_min > rsi_short_max
    ):
        return None

    min_candles = max(
        trend_period + 6,
        slow_period + 6,
        rsi_period + 6,
        atr_period + 6,
        vol_period + 6,
        lookback_swings + 4,
    )

    if len(ohlcv) < min_candles:
        return None

    closed_candles = ohlcv[:-1]

    opens = [float(row[1]) for row in closed_candles]
    highs = [float(row[2]) for row in closed_candles]
    lows = [float(row[3]) for row in closed_candles]
    closes = [float(row[4]) for row in closed_candles]
    volumes = [float(row[5]) for row in closed_candles]

    fast_series = compute_ema(closes, fast_period)
    slow_series = compute_ema(closes, slow_period)
    trend_series = compute_ema(closes, trend_period)

    if (
        len(fast_series) < 2
        or len(slow_series) < 2
        or len(trend_series) < 2
    ):
        return None

    rsi_val = compute_rsi(closes, rsi_period)
    atr_val = compute_atr(closed_candles, atr_period)

    if rsi_val is None or atr_val is None or atr_val <= 0:
        return None

    avg_vol = sum(volumes[-vol_period - 1:-1]) / float(vol_period)
    curr_vol = volumes[-1]

    if avg_vol <= 0:
        return None

    vol_ratio = curr_vol / avg_vol

    if vol_ratio < vol_mult or vol_ratio > max_vol_ratio:
        return None

    entry_price = closes[-1]
    open_price = opens[-1]

    if entry_price <= 0:
        return None

    atr_pct = (atr_val / entry_price) * 100.0

    if atr_pct < min_atr_pct:
        return None

    candle_body = abs(entry_price - open_price)

    if candle_body > atr_val * max_body_atr_mult:
        return None

    recent_high = max(highs[-lookback_swings - 1:-1])
    recent_low = min(lows[-lookback_swings - 1:-1])

    bias = _htf_bias(htf_ohlcv, htf_ema_period)
    last_ts = closed_candles[-1][0]

    prev_fast, curr_fast = fast_series[-2], fast_series[-1]
    prev_slow, curr_slow = slow_series[-2], slow_series[-1]
    curr_trend = trend_series[-1]

    max_ext_dist = atr_val * max_ext_atr_mult

    not_overextended_long = (entry_price - curr_slow) <= max_ext_dist
    not_overextended_short = (curr_slow - entry_price) <= max_ext_dist

    candle_range = max(highs[-1] - lows[-1], 1e-12)
    close_location = (entry_price - lows[-1]) / candle_range

    trend_slope_long = (
        not require_trend_slope or trend_series[-1] > trend_series[-2]
    )
    trend_slope_short = (
        not require_trend_slope or trend_series[-1] < trend_series[-2]
    )

    ema_bull_align = (
        (prev_fast <= prev_slow and curr_fast > curr_slow)
        or (
            curr_fast > curr_slow
            and closes[-2] <= slow_series[-2]
            and entry_price > curr_slow
        )
    )

    ema_bear_align = (
        (prev_fast >= prev_slow and curr_fast < curr_slow)
        or (
            curr_fast < curr_slow
            and closes[-2] >= slow_series[-2]
            and entry_price < curr_slow
        )
    )

    rr = tp_atr_mult / sl_atr_mult

    long_ok = (
        bias == "LONG"
        and ema_bull_align
        and not_overextended_long
        and entry_price > curr_trend
        and curr_fast > curr_trend
        and trend_slope_long
        and close_location >= min_close_location
        and entry_price > recent_high
        and rsi_long_min <= rsi_val <= rsi_long_max
    )

    if long_ok:
        return {
            "symbol": symbol,
            "side": "LONG",
            "timeframe": timeframe,
            "htf_timeframe": htf_timeframe,
            "price": entry_price,
            "stop_loss": entry_price - atr_val * sl_atr_mult,
            "take_profit": entry_price + atr_val * tp_atr_mult,
            "rr": rr,
            "rsi": rsi_val,
            "vol_ratio": vol_ratio,
            "timestamp": last_ts,
            "reason": (
                f"HTF LONG + EMA {fast_period}/{slow_period} "
                f"+ SwingHigh break + EMA {trend_period}"
            ),
        }

    if market_type == "SPOT":
        return None

    short_ok = (
        bias == "SHORT"
        and ema_bear_align
        and not_overextended_short
        and entry_price < curr_trend
        and curr_fast < curr_trend
        and trend_slope_short
        and close_location <= (1.0 - min_close_location)
        and entry_price < recent_low
        and rsi_short_min <= rsi_val <= rsi_short_max
    )

    if short_ok:
        return {
            "symbol": symbol,
            "side": "SHORT",
            "timeframe": timeframe,
            "htf_timeframe": htf_timeframe,
            "price": entry_price,
            "stop_loss": entry_price + atr_val * sl_atr_mult,
            "take_profit": entry_price - atr_val * tp_atr_mult,
            "rr": rr,
            "rsi": rsi_val,
            "vol_ratio": vol_ratio,
            "timestamp": last_ts,
            "reason": (
                f"HTF SHORT + EMA {fast_period}/{slow_period} "
                f"+ SwingLow break + EMA {trend_period}"
            ),
        }

    return None


def _compute_adx(
    ohlcv: List[list],
    period: int = 14,
) -> Optional[float]:
    """Wilder-style ADX estimate using the supplied OHLC candles."""
    if (
        period <= 1
        or not isinstance(ohlcv, (list, tuple))
        or len(ohlcv) < period * 2 + 2
        or not _valid_ohlcv(ohlcv)
    ):
        return None

    trs = []
    plus_dms = []
    minus_dms = []

    for i in range(1, len(ohlcv)):
        high = float(ohlcv[i][2])
        low = float(ohlcv[i][3])
        prev_high = float(ohlcv[i - 1][2])
        prev_low = float(ohlcv[i - 1][3])
        prev_close = float(ohlcv[i - 1][4])

        up = high - prev_high
        down = prev_low - low

        plus_dms.append(up if up > down and up > 0 else 0.0)
        minus_dms.append(down if down > up and down > 0 else 0.0)

        trs.append(
            max(
                high - low,
                abs(high - prev_close),
                abs(low - prev_close),
            )
        )

    tr = sum(trs[:period])
    plus = sum(plus_dms[:period])
    minus = sum(minus_dms[:period])

    dxs = []

    for i in range(period, len(trs)):
        if i > period:
            tr = tr - tr / period + trs[i]
            plus = plus - plus / period + plus_dms[i]
            minus = minus - minus / period + minus_dms[i]

        pdi = 100.0 * plus / tr if tr else 0.0
        mdi = 100.0 * minus / tr if tr else 0.0
        denom = pdi + mdi

        dxs.append(
            100.0 * abs(pdi - mdi) / denom if denom else 0.0
        )

    if len(dxs) < period:
        return None

    adx = sum(dxs[:period]) / period

    for dx in dxs[period:]:
        adx = (adx * (period - 1) + dx) / period

    return adx if math.isfinite(adx) else None


@register_strategy("ai_market_analyst_v1")
def ai_market_analyst_v1(
    symbol: str,
    ohlcv: List[list],
    timeframe: str,
    htf_ohlcv: Optional[List[list]],
    htf_timeframe: str,
    params: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Strict weighted confluence using closed candles only."""

    params = params if isinstance(params, dict) else {}

    fast_n = _positive_int(params.get("fast_ema", 20), 20)
    slow_n = _positive_int(params.get("slow_ema", 50), 50)
    trend_n = _positive_int(params.get("trend_ema", 100), 100)
    htf_n = _positive_int(params.get("htf_ema_period", 50), 50)
    rsi_n = _positive_int(params.get("rsi_period", 14), 14)
    atr_n = _positive_int(params.get("atr_period", 14), 14)
    vol_n = _positive_int(params.get("vol_period", 20), 20)
    swing_n = _positive_int(params.get("swing_lookback", 12), 12)
    adx_n = _positive_int(params.get("adx_period", 14), 14)

    market_type = _valid_market_type(params)

    # Hard minimums are intentionally enforced here, not only in YAML.
    min_score = max(80.0, _number(params.get("min_score", 80), 80))
    limited_min_score = max(
        70.0,
        _number(params.get("limited_min_score", 70), 70),
    )
    min_atr_pct = _number(params.get("min_atr_pct", 0.15), 0.15)
    max_atr_pct = _number(params.get("max_atr_pct", 2.0), 2.0)
    min_vol_ratio = max(
        1.0,
        _number(params.get("min_vol_ratio", 1.0), 1.0),
    )
    max_vol_ratio = _number(params.get("max_vol_ratio", 3.5), 3.5)
    min_adx = max(20.0, _number(params.get("min_adx", 20), 20))
    sl_atr = _number(params.get("sl_atr_mult", 1.6), 1.6)
    target_rr = max(2.0, _number(params.get("target_rr", 2.2), 2.2))
    max_candle_atr = _number(
        params.get("max_candle_atr", 1.8), 1.8
    )
    max_stop_atr = _number(params.get("max_stop_atr", 2.8), 2.8)
    limited_multiplier = _number(
        params.get("limited_risk_multiplier", 0.25), 0.25
    )

    if (
        market_type is None
        or not _valid_ohlcv(ohlcv)
        or not _valid_ohlcv(htf_ohlcv)
        or sl_atr <= 0
        or target_rr < 2.0
        or min_score > 100
        or limited_min_score > min_score
        or min_atr_pct < 0
        or max_atr_pct <= min_atr_pct
        or min_vol_ratio < 1.0
        or max_vol_ratio < min_vol_ratio
        or min_adx < 20
        or max_candle_atr <= 0
        or max_stop_atr <= 0
        or not 0 < limited_multiplier <= 1
    ):
        return None

    need = max(
        trend_n,
        slow_n,
        rsi_n,
        atr_n * 2,
        vol_n,
        swing_n,
        adx_n * 2 + 2,
        30,
    ) + 5

    if len(ohlcv) < need + 1 or len(htf_ohlcv) < htf_n + 3:
        return None

    bars = ohlcv[:-1]

    if len(bars) < need:
        return None

    closes = [float(row[4]) for row in bars]
    opens = [float(row[1]) for row in bars]
    highs = [float(row[2]) for row in bars]
    lows = [float(row[3]) for row in bars]
    volumes = [float(row[5]) for row in bars]

    price = closes[-1]

    if price <= 0:
        return None

    fast = compute_ema(closes, fast_n)
    slow = compute_ema(closes, slow_n)
    trend = compute_ema(closes, trend_n)

    rsi = compute_rsi(closes, rsi_n)
    atr = compute_atr(bars, atr_n)
    adx = _compute_adx(bars, adx_n)
    htf_bias = _htf_bias(htf_ohlcv, htf_n)

    if (
        not fast
        or not slow
        or len(trend) < 2
        or rsi is None
        or atr is None
        or atr <= 0
        or adx is None
    ):
        return None

    if htf_bias not in ("LONG", "SHORT"):
        return None

    avg_vol = sum(volumes[-vol_n - 1:-1]) / float(vol_n)

    if avg_vol <= 0:
        return None

    vol_ratio = volumes[-1] / avg_vol
    atr_pct = atr / price * 100.0

    # Hard filters: these cannot be bypassed by a high score.
    if not min_atr_pct <= atr_pct <= max_atr_pct:
        return None

    if not min_vol_ratio <= vol_ratio <= max_vol_ratio:
        return None

    if adx < min_adx:
        return None

    prev_fast, curr_fast = fast[-2], fast[-1]
    prev_slow, curr_slow = slow[-2], slow[-1]
    curr_trend = trend[-1]

    trend_up = curr_trend > trend[-2]
    trend_down = curr_trend < trend[-2]

    candle_range = highs[-1] - lows[-1]

    if candle_range <= 0:
        return None

    close_location = (price - lows[-1]) / candle_range
    body_ratio = abs(price - opens[-1]) / candle_range

    if candle_range > atr * max_candle_atr:
        return None

    recent_high = max(highs[-swing_n - 1:-1])
    recent_low = min(lows[-swing_n - 1:-1])

    long_break = price > recent_high
    short_break = price < recent_low

    long_reclaim = (
        price > curr_fast
        and closes[-2] <= prev_fast
        and price > curr_slow
    )

    short_reclaim = (
        price < curr_fast
        and closes[-2] >= prev_fast
        and price < curr_slow
    )

    candidates = []

    for side in ("LONG", "SHORT"):
        if market_type == "SPOT" and side == "SHORT":
            continue

        is_long = side == "LONG"

        aligned = (
            curr_fast > curr_slow
            and curr_fast >= prev_fast
            and curr_slow >= prev_slow
        ) if is_long else (
            curr_fast < curr_slow
            and curr_fast <= prev_fast
            and curr_slow <= prev_slow
        )

        macro = (
            price > curr_trend and trend_up
        ) if is_long else (
            price < curr_trend and trend_down
        )

        structure = (
            long_break or long_reclaim
        ) if is_long else (
            short_break or short_reclaim
        )

        close_confirm = (
            close_location >= 0.62
        ) if is_long else (
            close_location <= 0.38
        )

        momentum = (
            52 <= rsi <= 68
        ) if is_long else (
            32 <= rsi <= 48
        )

        parts = {
            "htf_trend": 12 if htf_bias == side else 0,
            "ema_alignment_slope": 8 if aligned else 0,
            "macro_trend": 10 if macro else 0,
            "market_structure": 15 if structure else 0,
            "candle_close_confirmation": 10 if close_confirm else 0,
            "momentum_rsi": 10 if momentum else (
                5 if (
                    (45 <= rsi < 52)
                    if is_long
                    else (48 < rsi <= 55)
                ) else 0
            ),
            "volume_expansion": (
                10 if vol_ratio >= 1.50
                else 7 if vol_ratio >= 1.20
                else 4 if vol_ratio >= 1.0
                else 0
            ),
            "adx_strength": (
                10 if adx >= 25
                else 7 if adx >= 22
                else 4 if adx >= 20
                else 0
            ),
            "volatility_quality": (
                5 if (
                    min_atr_pct * 1.25 <= atr_pct
                    <= min(max_atr_pct * 0.70, 1.5)
                )
                else 2 if min_atr_pct <= atr_pct <= max_atr_pct
                else 0
            ),
            "candle_body_quality": (
                5 if body_ratio >= 0.60
                else 3 if body_ratio >= 0.45
                else 0
            ),
            "risk_reward": (
                5 if target_rr >= 2.2
                else 2 if target_rr >= 2.0
                else 0
            ),
        }

        score = float(sum(parts.values()))

        # Mandatory confluence gates.
        if (
            htf_bias != side
            or not macro
            or not aligned
            or not structure
            or not close_confirm
            or adx < 20
            or vol_ratio < 1.0
            or not min_atr_pct <= atr_pct <= max_atr_pct
            or candle_range > atr * max_candle_atr
            or target_rr < 2.0
        ):
            continue

        if score < limited_min_score:
            continue

        swing_stop = (
            min(lows[-swing_n:])
            if is_long
            else max(highs[-swing_n:])
        )

        raw_dist = max(
            atr * sl_atr,
            price - swing_stop if is_long else swing_stop - price,
        )

        stop_dist = min(raw_dist, atr * max_stop_atr)

        if not math.isfinite(stop_dist) or stop_dist <= 0:
            continue

        stop = price - stop_dist if is_long else price + stop_dist
        target = (
            price + stop_dist * target_rr
            if is_long
            else price - stop_dist * target_rr
        )

        if (
            not _finite_number(stop)
            or not _finite_number(target)
            or stop <= 0
            or target <= 0
        ):
            continue

        quality = "HIGH" if score >= min_score else "LIMITED"

        candidates.append({
            "symbol": symbol,
            "side": side,
            "timeframe": timeframe,
            "htf_timeframe": htf_timeframe,
            "price": price,
            "stop_loss": stop,
            "take_profit": target,
            "rr": target_rr,
            "rsi": rsi,
            "vol_ratio": vol_ratio,
            "adx": adx,
            "atr_pct": atr_pct,
            "timestamp": bars[-1][0],
            "confidence_score": score,
            "max_score": 100,
            "quality": quality,
            "suggested_risk_multiplier": (
                1.0 if quality == "HIGH" else limited_multiplier
            ),
            "score_breakdown": parts,
            "reason": (
                f"Strict confluence {side}: {score:.0f}/100 "
                f"({quality}); ADX={adx:.1f}, "
                f"ATR%={atr_pct:.2f}, Vol={vol_ratio:.2f}x"
            ),
        })

    if not candidates:
        return None

    return max(
        candidates,
        key=lambda item: item["confidence_score"],
    )


@register_alert("console")
def console_alert(
    signals: List[Dict[str, Any]],
    cfg: Dict[str, Any],
) -> None:
    for sig in signals:
        print(format_signal_message(sig))
        print("-" * 32)


@register_alert("telegram")
def telegram_alert(
    signals: List[Dict[str, Any]],
    cfg: Dict[str, Any],
) -> None:
    if not signals:
        return

    cfg = cfg if isinstance(cfg, dict) else {}
    bot_token, chat_id = resolve_telegram_credentials(cfg=cfg)

    if not bot_token or not chat_id:
        raise RuntimeError(
            "Telegram credentials are missing; "
            "set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID"
        )

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    batch_messages = bool(cfg.get("batch_messages", True))

    if batch_messages and len(signals) > 1:
        chunk: List[str] = []
        current_len = 0

        for sig in signals:
            part = format_signal_message(sig)

            # Keep each Telegram message below its 4096-character limit.
            if len(part) > 3800:
                part = part[:3790] + "\n…"

            if current_len + len(part) + 2 > 3800 and chunk:
                _telegram_post(
                    url,
                    {
                        "chat_id": chat_id,
                        "text": "\n\n".join(chunk),
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                )
                chunk = []
                current_len = 0

            chunk.append(part)
            current_len += len(part) + 2

        if chunk:
            _telegram_post(
                url,
                {
                    "chat_id": chat_id,
                    "text": "\n\n".join(chunk),
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )

        return

    for sig in signals:
        message = format_signal_message(sig)

        if len(message) > 3800:
            message = message[:3790] + "\n…"

        _telegram_post(
            url,
            {
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )
