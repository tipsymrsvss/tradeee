import html
import math
import os
from typing import Any, Callable, Dict, List, Optional
import requests

# ==========================================
# 1. REGISTRY DEFINITIONS
# ==========================================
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


# ==========================================
# 2. TELEGRAM HELPERS
# ==========================================
def resolve_telegram_credentials(cfg: Optional[Dict[str, Any]] = None,
                                  bot_token_env: str = "TELEGRAM_BOT_TOKEN",
                                  chat_id_env: str = "TELEGRAM_CHAT_ID") -> tuple:
    cfg = cfg or {}
    token_env = cfg.get("bot_token_env", bot_token_env)
    chat_env = cfg.get("chat_id_env", chat_id_env)
    return os.getenv(token_env, "").strip(), os.getenv(chat_env, "").strip()


def send_telegram_text(text: str, bot_token_env: str = "TELEGRAM_BOT_TOKEN",
                       chat_id_env: str = "TELEGRAM_CHAT_ID",
                       cfg: Optional[Dict[str, Any]] = None) -> None:
    bot_token, chat_id = resolve_telegram_credentials(cfg=cfg, bot_token_env=bot_token_env, chat_id_env=chat_id_env)
    if not bot_token or not chat_id or not text:
        return
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for i in range(0, len(text), 3800):
        part = text[i:i + 3800]
        resp = requests.post(url, json={
            "chat_id": chat_id, "text": part,
            "parse_mode": "HTML", "disable_web_page_preview": True,
        }, timeout=15)
        resp.raise_for_status()


# ==========================================
# 3. MATH & INDICATOR HELPERS
# ==========================================
def compute_ema(values: List[float], period: int) -> List[float]:
    if len(values) < period or period <= 0:
        return []
    alpha = 2.0 / (period + 1.0)
    seed = sum(values[:period]) / float(period)
    emas = [seed]
    for price in values[period:]:
        emas.append((price - emas[-1]) * alpha + emas[-1])
    return emas


def compute_rsi(closes: List[float], period: int = 14) -> Optional[float]:
    if len(closes) <= period:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains[:period]) / float(period)
    avg_loss = sum(losses[:period]) / float(period)
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / float(period)
        avg_loss = (avg_loss * (period - 1) + losses[i]) / float(period)
    if avg_loss == 0.0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def compute_atr(ohlcv: List[list], period: int = 14) -> Optional[float]:
    if len(ohlcv) <= period:
        return None
    trs = []
    for i in range(1, len(ohlcv)):
        high, low = float(ohlcv[i][2]), float(ohlcv[i][3])
        prev_close = float(ohlcv[i - 1][4])
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    atr = sum(trs[:period]) / float(period)
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / float(period)
    return atr


def compute_macd(closes: List[float], fast=12, slow=26, signal=9):
    if len(closes) < slow + signal:
        return None, None, None
    ema_fast = compute_ema(closes, fast)
    ema_slow = compute_ema(closes, slow)
    if not ema_fast or not ema_slow:
        return None, None, None
    diff = len(ema_fast) - len(ema_slow)
    ema_fast = ema_fast[diff:]
    macd_line = [f - s for f, s in zip(ema_fast, ema_slow)]
    signal_line = compute_ema(macd_line, signal)
    if not signal_line:
        return None, None, None
    hist = [m - s for m, s in zip(macd_line[-len(signal_line):], signal_line)]
    return macd_line[-1], signal_line[-1], hist[-1]


def compute_bollinger(closes: List[float], period=20, std_dev=2.0):
    if len(closes) < period:
        return None, None, None
    window = closes[-period:]
    sma = sum(window) / period
    variance = sum((x - sma) ** 2 for x in window) / period
    std = math.sqrt(variance)
    return sma + (std * std_dev), sma, sma - (std * std_dev)


def _htf_bias(htf_ohlcv: Optional[List[list]], htf_ema_period: int) -> Optional[str]:
    if not htf_ohlcv or len(htf_ohlcv) < htf_ema_period + 2:
        return "NEUTRAL"
    closed_htf = htf_ohlcv[:-1]
    closes = [float(r[4]) for r in closed_htf]
    ema_series = compute_ema(closes, htf_ema_period)
    if not ema_series:
        return None
    last_close, last_ema = closes[-1], ema_series[-1]
    if last_close > last_ema:
        return "LONG"
    if last_close < last_ema:
        return "SHORT"
    return "NEUTRAL"


def _compute_adx(ohlcv: List[list], period: int = 14) -> Optional[float]:
    if period <= 1 or len(ohlcv) < period * 2 + 2:
        return None
    trs, plus_dms, minus_dms = [], [], []
    for i in range(1, len(ohlcv)):
        high, low = float(ohlcv[i][2]), float(ohlcv[i][3])
        prev_high, prev_low = float(ohlcv[i - 1][2]), float(ohlcv[i - 1][3])
        prev_close = float(ohlcv[i - 1][4])
        up, down = high - prev_high, prev_low - low
        plus_dms.append(up if up > down and up > 0 else 0.0)
        minus_dms.append(down if down > up and down > 0 else 0.0)
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    tr = sum(trs[:period])
    plus = sum(plus_dms[:period])
    minus = sum(minus_dms[:period])
    dxs = []
    for i in range(period, len(trs)):
        tr = tr - tr / period + trs[i]
        plus = plus - plus / period + plus_dms[i]
        minus = minus - minus / period + minus_dms[i]
        pdi = 100.0 * plus / tr if tr else 0.0
        mdi = 100.0 * minus / tr if tr else 0.0
        denom = pdi + mdi
        dxs.append(100.0 * abs(pdi - mdi) / denom if denom else 0.0)
    if len(dxs) < period:
        return None
    adx = sum(dxs[:period]) / period
    for dx in dxs[period:]:
        adx = (adx * (period - 1) + dx) / period
    return adx


# ==========================================
# 4. FORMATTERS
# ==========================================
def format_price(value: float) -> str:
    if value <= 0 or not math.isfinite(value):
        return "0"
    if value >= 100:
        return f"{value:.2f}"
    if value >= 1:
        return f"{value:.4f}"
    return f"{value:.6f}"


def format_signal_message(signal: Dict[str, Any]) -> str:
    symbol = signal.get("symbol", "UNKNOWN")
    side = signal.get("side", "SIGNAL")
    timeframe = signal.get("timeframe", "")
    htf = signal.get("htf_timeframe", "")
    lines = [f"<b>{html.escape(str(side))}</b> | <code>{html.escape(str(symbol))}</code>"]
    if timeframe:
        tf_label = f"{timeframe} (HTF: {htf})" if htf else timeframe
        lines.append(f"TF: <code>{html.escape(str(tf_label))}</code>")
    if isinstance(signal.get("price"), (int, float)):
        lines.append(f"Entry: <code>{format_price(float(signal['price']))}</code>")
    if isinstance(signal.get("stop_loss"), (int, float)):
        lines.append(f"SL: <code>{format_price(float(signal['stop_loss']))}</code>")
    if isinstance(signal.get("take_profit"), (int, float)):
        lines.append(f"TP: <code>{format_price(float(signal['take_profit']))}</code>")
    if isinstance(signal.get("rr"), (int, float)):
        lines.append(f"R:R: <code>1:{float(signal['rr']):.1f}</code>")
    if isinstance(signal.get("confidence_score"), (int, float)):
        lines.append(f"Score: <code>{float(signal['confidence_score']):.0f}/100</code> | Quality: <code>{html.escape(str(signal.get('quality', 'HIGH')))}</code>")
    if signal.get("quality") == "LIMITED":
        lines.append(f"Limited: <code>{float(signal.get('suggested_risk_multiplier', 0.25)):.2f}x normal risk</code>")
    if isinstance(signal.get("adx"), (int, float)):
        lines.append(f"ADX: <code>{float(signal['adx']):.1f}</code>")
    if isinstance(signal.get("rsi"), (int, float)):
        lines.append(f"RSI: <code>{float(signal['rsi']):.1f}</code>")
    if isinstance(signal.get("vol_ratio"), (int, float)):
        lines.append(f"Vol Ratio: <code>{float(signal['vol_ratio']):.2f}x</code>")
    sb = signal.get("score_breakdown")
    if isinstance(sb, dict) and sb:
        top = sorted(sb.items(), key=lambda kv: -float(kv[1]))[:3]
        lines.append("Top: " + " | ".join(f"{k}={int(v)}" for k, v in top))
    if signal.get("news_sentiment_band"):
        lines.append(f"News: <code>{html.escape(str(signal.get('news_sentiment_band')))} ({int(signal.get('news_sentiment_score', 0)):+d})</code>")
        for headline in signal.get("news_headlines", [])[:2]:
            lines.append(f"• {html.escape(str(headline)[:180])}")
    if signal.get("reason"):
        lines.append(f"Reason: {html.escape(str(signal['reason']))}")
    return "\n".join(lines)


# ==========================================
# 5. STRATEGIES
# ==========================================
@register_strategy("ai_market_analyst_v1")
def ai_market_analyst_v1(symbol: str, ohlcv: List[list], timeframe: str,
                          htf_ohlcv: Optional[List[list]], htf_timeframe: str,
                          params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    fast_n = int(params.get("fast_ema", 20))
    slow_n = int(params.get("slow_ema", 50))
    trend_n = int(params.get("trend_ema", 100))
    htf_n = int(params.get("htf_ema_period", 50))
    rsi_n = int(params.get("rsi_period", 14))
    atr_n = int(params.get("atr_period", 14))
    vol_n = int(params.get("vol_period", 20))
    swing_n = int(params.get("swing_lookback", 12))
    market_type = str(params.get("market_type", "FUTURES")).upper()
    min_score = float(params.get("min_score", 78))
    limited_min_score = float(params.get("limited_min_score", 68))
    min_atr_pct = float(params.get("min_atr_pct", 0.12))
    max_atr_pct = float(params.get("max_atr_pct", 2.5))
    min_vol_ratio = float(params.get("min_vol_ratio", 0.85))
    max_vol_ratio = float(params.get("max_vol_ratio", 6.0))
    min_adx = float(params.get("min_adx", 16.0))
    sl_atr = float(params.get("sl_atr_mult", 1.6))
    target_rr = float(params.get("target_rr", 2.2))

    need = max(trend_n, slow_n, rsi_n, atr_n * 2, vol_n, swing_n, 30) + 5
    if len(ohlcv) < need + 1 or not htf_ohlcv or len(htf_ohlcv) < htf_n + 3:
        return None
    bars = ohlcv[:-1]
    if len(bars) < need:
        return None
    closes = [float(x[4]) for x in bars]
    opens = [float(x[1]) for x in bars]
    highs = [float(x[2]) for x in bars]
    lows = [float(x[3]) for x in bars]
    volumes = [float(x[5]) for x in bars]
    price = closes[-1]
    if price <= 0:
        return None

    fast = compute_ema(closes, fast_n)
    slow = compute_ema(closes, slow_n)
    trend = compute_ema(closes, trend_n)
    rsi = compute_rsi(closes, rsi_n)
    atr = compute_atr(bars, atr_n)
    adx = _compute_adx(bars, int(params.get("adx_period", 14)))
    htf_bias = _htf_bias(htf_ohlcv, htf_n)
    if not fast or not slow or len(trend) < 2 or rsi is None or not atr or atr <= 0 or adx is None:
        return None
    if htf_bias not in ("LONG", "SHORT"):
        return None

    avg_vol = sum(volumes[-vol_n - 1:-1]) / float(vol_n)
    if avg_vol <= 0:
        return None
    vol_ratio = volumes[-1] / avg_vol
    atr_pct = atr / price * 100.0
    if not (min_atr_pct <= atr_pct <= max_atr_pct):
        return None
    if not (min_vol_ratio <= vol_ratio <= max_vol_ratio) or adx < min_adx:
        return None

    prev_fast, curr_fast = fast[-2], fast[-1]
    prev_slow, curr_slow = slow[-2], slow[-1]
    curr_trend = trend[-1]
    trend_up = curr_trend > trend[-2]
    trend_down = curr_trend < trend[-2]
    candle_range = max(highs[-1] - lows[-1], 1e-12)
    close_location = (price - lows[-1]) / candle_range
    body_ratio = abs(price - opens[-1]) / candle_range
    if candle_range > atr * float(params.get("max_candle_atr", 2.5)):
        return None

    recent_high = max(highs[-swing_n - 1:-1])
    recent_low = min(lows[-swing_n - 1:-1])
    long_break = price > recent_high
    short_break = price < recent_low
    long_reclaim = price > curr_fast and closes[-2] <= prev_fast and price > curr_slow
    short_reclaim = price < curr_fast and closes[-2] >= prev_fast and price < curr_slow

    candidates = []
    for side in ("LONG", "SHORT"):
        if market_type == "SPOT" and side == "SHORT":
            continue
        is_long = side == "LONG"
        aligned = (
            (curr_fast > curr_slow and curr_fast >= prev_fast and curr_slow >= prev_slow)
            if is_long else
            (curr_fast < curr_slow and curr_fast <= prev_fast and curr_slow <= prev_slow)
        )
        macro = (price > curr_trend and trend_up) if is_long else (price < curr_trend and trend_down)
        structure = (long_break or long_reclaim) if is_long else (short_break or short_reclaim)
        close_confirm = close_location >= 0.62 if is_long else close_location <= 0.38
        momentum = (52 <= rsi <= 68) if is_long else (32 <= rsi <= 48)
        parts = {
            "htf_trend": 12 if htf_bias == side else 0,
            "ema_alignment_slope": 8 if aligned else 0,
            "macro_trend": 10 if macro else 0,
            "market_structure": 15 if structure else 0,
            "candle_close_confirmation": 10 if close_confirm else 0,
            "momentum_rsi": 10 if momentum else (5 if ((45 <= rsi < 52) if is_long else (48 < rsi <= 55)) else 0),
            "volume_expansion": 10 if vol_ratio >= 1.50 else (7 if vol_ratio >= 1.20 else (4 if vol_ratio >= 1.0 else 0)),
            "adx_strength": 10 if adx >= 25 else (7 if adx >= 22 else (4 if adx >= 20 else 0)),
            "volatility_quality": 5 if min_atr_pct * 1.25 <= atr_pct <= min(max_atr_pct * 0.70, 1.5) else (2 if min_atr_pct <= atr_pct <= max_atr_pct else 0),
            "candle_body_quality": 5 if body_ratio >= 0.60 else (3 if body_ratio >= 0.45 else 0),
            "risk_reward": 5 if target_rr >= 2.2 else (2 if target_rr >= 2.0 else 0),
        }
        score = float(sum(parts.values()))
        if htf_bias != side or not macro or not aligned or not structure or not close_confirm:
            continue
        if target_rr < 2.0:
            continue
        if score < limited_min_score:
            continue
        swing_stop = min(lows[-swing_n:]) if is_long else max(highs[-swing_n:])
        raw_dist = max(atr * sl_atr, price - swing_stop if is_long else swing_stop - price)
        max_stop = atr * float(params.get("max_stop_atr", 2.8))
        stop_dist = min(raw_dist, max_stop)
        if stop_dist <= 0:
            continue
        stop = price - stop_dist if is_long else price + stop_dist
        target = price + stop_dist * target_rr if is_long else price - stop_dist * target_rr
        quality = "HIGH" if score >= min_score else "LIMITED"
        candidates.append({
            "symbol": symbol, "side": side, "timeframe": timeframe,
            "htf_timeframe": htf_timeframe, "price": price,
            "stop_loss": stop, "take_profit": target, "rr": target_rr,
            "rsi": rsi, "vol_ratio": vol_ratio, "adx": adx, "atr_pct": atr_pct,
            "timestamp": bars[-1][0], "confidence_score": score, "max_score": 100,
            "quality": quality,
            "suggested_risk_multiplier": 1.0 if quality == "HIGH" else float(params.get("limited_risk_multiplier", 0.25)),
            "score_breakdown": parts,
            "reason": f"Strict confluence {side}: {score:.0f}/100 ({quality}); ADX={adx:.1f}, ATR%={atr_pct:.2f}, Vol={vol_ratio:.2f}x",
        })
    if not candidates:
        return None
    return max(candidates, key=lambda item: item["confidence_score"])


@register_strategy("macro_trend_rider")
def macro_trend_rider(symbol: str, ohlcv: List[list], timeframe: str,
                      htf_ohlcv: Optional[List[list]], htf_timeframe: str,
                      params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    fast_n = int(params.get("fast_ema", 21))
    slow_n = int(params.get("slow_ema", 55))
    trend_n = int(params.get("trend_ema", 200))
    htf_n = int(params.get("htf_ema_period", 50))
    rsi_n = int(params.get("rsi_period", 14))
    atr_n = int(params.get("atr_period", 14))
    vol_n = int(params.get("vol_period", 20))
    swing_n = int(params.get("swing_lookback", 30))
    market_type = str(params.get("market_type", "SPOT")).upper()
    min_score = float(params.get("min_score", 65))
    limited_min_score = float(params.get("limited_min_score", 65))
    min_atr_pct = float(params.get("min_atr_pct", 0.5))
    max_atr_pct = float(params.get("max_atr_pct", 8.0))
    min_vol_ratio = float(params.get("min_vol_ratio", 1.0))
    max_vol_ratio = float(params.get("max_vol_ratio", 10.0))
    min_adx = float(params.get("min_adx", 18.0))
    sl_atr = float(params.get("sl_atr_mult", 3.0))
    target_rr = float(params.get("target_rr", 4.0))

    need = max(trend_n, slow_n, rsi_n, atr_n * 2, vol_n, swing_n, 30) + 5
    if len(ohlcv) < need + 1 or not htf_ohlcv or len(htf_ohlcv) < htf_n + 3:
        return None
    bars = ohlcv[:-1]
    if len(bars) < need:
        return None
    closes = [float(x[4]) for x in bars]
    opens = [float(x[1]) for x in bars]
    highs = [float(x[2]) for x in bars]
    lows = [float(x[3]) for x in bars]
    volumes = [float(x[5]) for x in bars]
    price = closes[-1]
    if price <= 0:
        return None

    fast = compute_ema(closes, fast_n)
    slow = compute_ema(closes, slow_n)
    trend = compute_ema(closes, trend_n)
    rsi = compute_rsi(closes, rsi_n)
    atr = compute_atr(bars, atr_n)
    adx = _compute_adx(bars, int(params.get("adx_period", 14)))
    htf_bias = _htf_bias(htf_ohlcv, htf_n)
    if not fast or not slow or len(trend) < 2 or rsi is None or not atr or atr <= 0 or adx is None:
        return None
    if htf_bias not in ("LONG", "SHORT"):
        return None

    avg_vol = sum(volumes[-vol_n - 1:-1]) / float(vol_n)
    if avg_vol <= 0:
        return None
    vol_ratio = volumes[-1] / avg_vol
    atr_pct = atr / price * 100.0
    if not (min_atr_pct <= atr_pct <= max_atr_pct):
        return None
    if not (min_vol_ratio <= vol_ratio <= max_vol_ratio) or adx < min_adx:
        return None

    prev_fast, curr_fast = fast[-2], fast[-1]
    prev_slow, curr_slow = slow[-2], slow[-1]
    curr_trend = trend[-1]
    trend_up = curr_trend > trend[-2]
    trend_down = curr_trend < trend[-2]
    candle_range = max(highs[-1] - lows[-1], 1e-12)
    close_location = (price - lows[-1]) / candle_range
    if candle_range > atr * float(params.get("max_candle_atr", 3.0)):
        return None

    recent_high = max(highs[-swing_n - 1:-1])
    recent_low = min(lows[-swing_n - 1:-1])
    long_break = price > recent_high
    short_break = price < recent_low

    candidates = []
    for side in ("LONG", "SHORT"):
        if market_type == "SPOT" and side == "SHORT":
            continue
        is_long = side == "LONG"
        aligned = (curr_fast > curr_slow and curr_fast >= prev_fast) if is_long else (curr_fast < curr_slow and curr_fast <= prev_fast)
        macro = (price > curr_trend and trend_up) if is_long else (price < curr_trend and trend_down)
        structure = long_break if is_long else short_break
        close_confirm = close_location >= 0.50 if is_long else close_location <= 0.50
        momentum = (50 <= rsi <= 75) if is_long else (25 <= rsi <= 50)
        parts = {
            "htf_trend": 15 if htf_bias == side else 0,
            "ema_alignment_slope": 15 if aligned else 0,
            "macro_trend": 15 if macro else 0,
            "market_structure": 20 if structure else 0,
            "candle_close_confirmation": 10 if close_confirm else 0,
            "momentum_rsi": 10 if momentum else 0,
            "volume_expansion": 10 if vol_ratio >= 1.5 else 5,
            "adx_strength": 5 if adx >= 25 else 0,
        }
        score = float(sum(parts.values()))
        if htf_bias != side or not macro or not aligned or not structure or not close_confirm or score < limited_min_score:
            continue
        swing_stop = min(lows[-swing_n:]) if is_long else max(highs[-swing_n:])
        raw_dist = max(atr * sl_atr, price - swing_stop if is_long else swing_stop - price)
        max_stop = atr * float(params.get("max_stop_atr", 4.0))
        stop_dist = min(raw_dist, max_stop)
        if stop_dist <= 0:
            continue
        stop = price - stop_dist if is_long else price + stop_dist
        target = price + stop_dist * target_rr if is_long else price - stop_dist * target_rr
        quality = "HIGH" if score >= min_score else "LIMITED"
        candidates.append({
            "symbol": symbol, "side": side, "timeframe": timeframe,
            "htf_timeframe": htf_timeframe, "price": price,
            "stop_loss": stop, "take_profit": target, "rr": target_rr,
            "rsi": rsi, "vol_ratio": vol_ratio, "adx": adx, "atr_pct": atr_pct,
            "timestamp": bars[-1][0], "confidence_score": score, "max_score": 100,
            "quality": quality,
            "suggested_risk_multiplier": 1.0 if quality == "HIGH" else 0.25,
            "score_breakdown": parts,
            "reason": f"Macro Trend {side}: {score:.0f}/100 ({quality}); ADX={adx:.1f}, ATR%={atr_pct:.2f}, Vol={vol_ratio:.2f}x",
        })
    if not candidates:
        return None
    return max(candidates, key=lambda item: item["confidence_score"])


@register_strategy("daily_pullback")
def daily_pullback(symbol: str, ohlcv: List[list], timeframe: str,
                   htf_ohlcv: Optional[List[list]], htf_timeframe: str,
                   params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    fast_n = int(params.get("fast_ema", 21))
    slow_n = int(params.get("slow_ema", 50))
    trend_n = int(params.get("trend_ema", 200))
    rsi_n = int(params.get("rsi_period", 14))
    atr_n = int(params.get("atr_period", 14))
    vol_n = int(params.get("vol_period", 20))
    market_type = str(params.get("market_type", "FUTURES")).upper()
    need = max(trend_n, slow_n, rsi_n, atr_n * 2, vol_n) + 5
    if len(ohlcv) < need + 1 or not htf_ohlcv or len(htf_ohlcv) < 50:
        return None
    bars = ohlcv[:-1]
    closes = [float(x[4]) for x in bars]
    volumes = [float(x[5]) for x in bars]
    price = closes[-1]
    fast = compute_ema(closes, fast_n)
    slow = compute_ema(closes, slow_n)
    trend = compute_ema(closes, trend_n)
    rsi = compute_rsi(closes, rsi_n)
    atr = compute_atr(bars, atr_n)
    if not fast or not slow or len(trend) < 2 or rsi is None or not atr or atr <= 0:
        return None
    if not (price > trend[-1] and fast[-1] > slow[-1]):
        return None
    if not (30 <= rsi <= 55):
        return None
    if price > (slow[-1] * 1.05):
        return None
    sl_atr = float(params.get("sl_atr_mult", 2.0))
    target_rr = float(params.get("target_rr", 3.0))
    stop_dist = atr * sl_atr
    if stop_dist <= 0:
        return None
    stop = price - stop_dist
    target = price + (stop_dist * target_rr)
    return {
        "symbol": symbol, "side": "LONG", "timeframe": timeframe,
        "htf_timeframe": htf_timeframe, "price": price,
        "stop_loss": stop, "take_profit": target, "rr": target_rr,
        "rsi": rsi, "vol_ratio": volumes[-1] / (sum(volumes[-vol_n-1:-1]) / vol_n) if sum(volumes[-vol_n-1:-1]) > 0 else 1.0,
        "timestamp": bars[-1][0], "confidence_score": 80, "max_score": 100,
        "quality": "HIGH", "suggested_risk_multiplier": 1.0,
        "score_breakdown": {"pullback_setup": 100},
        "reason": f"Daily Pullback: RSI {rsi:.1f} + Touch EMA50",
    }


@register_strategy("momentum_surfer")
def momentum_surfer(symbol: str, ohlcv: List[list], timeframe: str,
                    htf_ohlcv: Optional[List[list]], htf_timeframe: str,
                    params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rsi_n = int(params.get("rsi_period", 14))
    atr_n = int(params.get("atr_period", 14))
    vol_n = int(params.get("vol_period", 20))
    swing_n = int(params.get("swing_lookback", 10))
    need = max(rsi_n, atr_n, vol_n, swing_n) + 5
    if len(ohlcv) < need + 1:
        return None
    bars = ohlcv[:-1]
    closes = [float(x[4]) for x in bars]
    highs = [float(x[2]) for x in bars]
    lows = [float(x[3]) for x in bars]
    volumes = [float(x[5]) for x in bars]
    price = closes[-1]
    rsi = compute_rsi(closes, rsi_n)
    atr = compute_atr(bars, atr_n)
    if not rsi or not atr or atr <= 0:
        return None
    avg_vol = sum(volumes[-vol_n - 1:-1]) / float(vol_n)
    if avg_vol <= 0:
        return None
    vol_ratio = volumes[-1] / avg_vol
    if vol_ratio < 2.0:
        return None
    long_break = price > max(highs[-swing_n - 1:-1]) and rsi > 60
    short_break = price < min(lows[-swing_n - 1:-1]) and rsi < 40
    if not (long_break or short_break):
        return None
    side = "LONG" if long_break else "SHORT"
    stop_dist = atr * float(params.get("sl_atr_mult", 2.0))
    target_rr = float(params.get("target_rr", 2.0))
    stop = price - stop_dist if side == "LONG" else price + stop_dist
    target = price + stop_dist * target_rr if side == "LONG" else price - stop_dist * target_rr
    return {
        "symbol": symbol, "side": side, "timeframe": timeframe,
        "htf_timeframe": "momentum", "price": price,
        "stop_loss": stop, "take_profit": target, "rr": target_rr,
        "rsi": rsi, "vol_ratio": vol_ratio,
        "timestamp": bars[-1][0], "confidence_score": 90, "max_score": 100,
        "quality": "HIGH", "suggested_risk_multiplier": 1.0,
        "score_breakdown": {"momentum": 100},
        "reason": f"Momentum Breakout {side}: Vol={vol_ratio:.1f}x, RSI={rsi:.1f}",
    }


@register_strategy("elite_confluence")
def elite_confluence(symbol: str, ohlcv: List[list], timeframe: str,
                     htf_ohlcv: Optional[List[list]], htf_timeframe: str,
                     params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rsi_n = int(params.get("rsi_period", 14))
    atr_n = int(params.get("atr_period", 14))
    need = max(rsi_n, atr_n, 30, 26 + 9) + 5
    if len(ohlcv) < need + 1:
        return None
    bars = ohlcv[:-1]
    closes = [float(x[4]) for x in bars]
    price = closes[-1]
    rsi = compute_rsi(closes, rsi_n)
    atr = compute_atr(bars, atr_n)
    macd_line, signal_line, macd_hist = compute_macd(closes, 12, 26, 9)
    bb_upper, bb_middle, bb_lower = compute_bollinger(closes, 20, 2.0)
    if not rsi or not atr or not macd_line or not macd_hist or not bb_upper:
        return None
    long_signal = price < bb_lower and macd_hist > 0 and macd_line > signal_line and rsi < 45
    short_signal = price > bb_upper and macd_hist < 0 and macd_line < signal_line and rsi > 55
    if not (long_signal or short_signal):
        return None
    side = "LONG" if long_signal else "SHORT"
    stop_dist = atr * 2.5
    target_rr = 3.0
    stop = price - stop_dist if side == "LONG" else price + stop_dist
    target = price + stop_dist * target_rr if side == "LONG" else price - stop_dist * target_rr
    return {
        "symbol": symbol, "side": side, "timeframe": timeframe,
        "htf_timeframe": htf_timeframe, "price": price,
        "stop_loss": stop, "take_profit": target, "rr": target_rr,
        "rsi": rsi, "timestamp": bars[-1][0],
        "confidence_score": 95, "max_score": 100,
        "quality": "HIGH", "suggested_risk_multiplier": 1.0,
        "score_breakdown": {"elite_setup": 100},
        "reason": f"Elite Confluence {side}: MACD + BB + RSI",
    }


# ==========================================
# 6. ALERTS
# ==========================================
@register_alert("console")
def console_alert(signals: List[Dict[str, Any]], cfg: Dict[str, Any]) -> None:
    for sig in signals:
        print(format_signal_message(sig))
        print("-" * 32)


def _telegram_post(url: str, payload: Dict[str, Any]) -> None:
    response = requests.post(url, json=payload, timeout=15)
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("Telegram returned a non-JSON response") from exc
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise RuntimeError(f"Telegram rejected the message: {data}")


@register_alert("telegram")
def telegram_alert(signals: List[Dict[str, Any]], cfg: Dict[str, Any]) -> None:
    if not signals:
        return
    bot_token, chat_id = resolve_telegram_credentials(cfg=cfg)
    if not bot_token or not chat_id:
        raise RuntimeError("Telegram credentials are missing; set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    if bool(cfg.get("batch_messages", True)) and len(signals) > 1:
        chunk, current_len = [], 0
        for sig in signals:
            part = format_signal_message(sig)
            if current_len + len(part) + 8 > 3800 and chunk:
                _telegram_post(url, {"chat_id": chat_id, "text": "\n\n".join(chunk),
                                     "parse_mode": "HTML", "disable_web_page_preview": True})
                chunk, current_len = [], 0
            chunk.append(part)
            current_len += len(part) + 2
        if chunk:
            _telegram_post(url, {"chat_id": chat_id, "text": "\n\n".join(chunk),
                                 "parse_mode": "HTML", "disable_web_page_preview": True})
        return
    for sig in signals:
        _telegram_post(url, {"chat_id": chat_id, "text": format_signal_message(sig),
                             "parse_mode": "HTML", "disable_web_page_preview": True})
