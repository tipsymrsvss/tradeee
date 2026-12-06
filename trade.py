import json
import os
import time
import logging
import requests
import ccxt
import numpy as np
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("signal_engine")

STATE_FILE = os.getenv("STATE_FILE", ".signal_state.json").strip()


def get_symbol_fa(symbol: str) -> str:
    clean = symbol.strip().upper().split(":")[0]
    mapping = {
        "BTC/USDT": "بیت کوین / تتر",
        "ETH/USDT": "اتریوم / تتر",
        "SOL/USDT": "سولانا / تتر",
    }
    return mapping.get(clean, symbol)


def load_state(path: str = STATE_FILE) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("خطا در خواندن فایل وضعیت %s: %s", path, exc)
        return {}


def save_state(state: dict, path: str = STATE_FILE) -> None:
    if not path:
        return
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        logger.warning("خطا در ذخیره فایل وضعیت %s: %s", path, exc)


def send_telegram_message(text: str, retries: int = 3) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        logger.warning("توکن یا شناسه چت تلگرام تنظیم نشده است؛ پیام ارسال نشد.")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(url, json=payload, timeout=20)
            if resp.status_code == 200:
                logger.info("پیام تلگرام با موفقیت ارسال شد.")
                return True
            logger.error("خطای تلگرام (تلاش %s/%s) %s: %s", attempt, retries, resp.status_code, resp.text)
        except Exception as exc:
            logger.error("خطا در ارسال پیام تلگرام (تلاش %s/%s): %s", attempt, retries, exc)
        if attempt < retries:
            time.sleep(2 * attempt)
    return False


def format_signal_message(result: dict) -> str:
    return (
        f"🚨 سیگنال جدید ({result['symbol_fa']})\n"
        f"• زمان کندل: {result['timestamp']}\n"
        f"• نوع سیگنال: {result['signal_fa']}\n"
        f"• سطح اطمینان: {result['confidence']} (خرید/لانگ: {result['long_conf']} | فروش/شورت: {result['short_conf']})\n"
        f"• قیمت ورود: {result['entry']}\n"
        f"• حد ضرر: {result['stop_loss']} ({result['sl_pct']}%)\n"
        f"• حد سود اول: {result['tp1']}\n"
        f"• حد سود دوم: {result['take_profit']}\n"
        f"• نسبت سود به ضرر: {result['actual_rr']}\n"
        f"• قدرت نسبی / درصد نوسان: {result['rsi']} / {result['atr_pct']}%\n"
        f"• نسبت حجم / فاندینگ: {result['vol_ratio']} / {result['funding_rate']}\n"
        f"• حمایت / مقاومت نزدیک: {result['nearest_support']} / {result['nearest_resistance']}\n"
        f"• دلایل و فیلترها: {result['reasons']}"
    )


def format_heartbeat_message(summaries: list[dict]) -> str:
    lines = ["🩺 گزارش ۱۵ دقیقه‌ای بازار (بدون سیگنال جدید)"]
    for item in summaries:
        lines.append(
            f"• {item['symbol_fa']}: قیمت {item['entry']} | "
            f"لانگ/شورت {item['long_conf']}/{item['short_conf']} | "
            f"RSI {item['rsi']} | حجم {item['vol_ratio']}"
        )
    return "\n".join(lines)


def build_exchange() -> ccxt.Exchange:
    market_type = os.getenv("MARKET_TYPE", "swap").strip().lower()
    params = {
        "enableRateLimit": True,
        "timeout": 20000,
    }
    if market_type == "swap" and hasattr(ccxt, "kucoinfutures"):
        return ccxt.kucoinfutures(params)
    params["options"] = {"defaultType": market_type}
    return ccxt.kucoin(params)


def resolve_symbol(exchange: ccxt.Exchange, raw_symbol: str) -> str:
    clean_raw = raw_symbol.strip()
    if clean_raw in exchange.markets:
        return clean_raw
    if ":" not in clean_raw and f"{clean_raw}:USDT" in exchange.markets:
        return f"{clean_raw}:USDT"
    return clean_raw


def fetch_market_data(
    exchange: ccxt.Exchange,
    symbol: str,
    limit_15m: int = 240,
    limit_1h: int = 240,
    retries: int = 3,
):
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            ohlcv_15m = exchange.fetch_ohlcv(symbol, timeframe="15m", limit=limit_15m)
            ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe="1h", limit=limit_1h)
            if not ohlcv_15m or not ohlcv_1h:
                raise ValueError(f"داده کندل برای نماد {symbol} دریافت نشد.")
            break
        except Exception as exc:
            last_exc = exc
            logger.warning("تلاش %s/%s برای دریافت کندل %s ناموفق بود: %s", attempt, retries, symbol, exc)
            if attempt < retries:
                time.sleep(2 * attempt)
    else:
        raise last_exc

    df_15m = pd.DataFrame(
        ohlcv_15m, columns=["timestamp", "open", "high", "low", "close", "volume"]
    )
    df_15m["timestamp"] = pd.to_datetime(df_15m["timestamp"], unit="ms", utc=True)

    df_1h = pd.DataFrame(
        ohlcv_1h, columns=["timestamp", "open", "high", "low", "close", "volume"]
    )
    df_1h["timestamp"] = pd.to_datetime(df_1h["timestamp"], unit="ms", utc=True)

    funding_rate = 0.0
    oi_value = None
    try:
        funding = exchange.fetch_funding_rate(symbol)
        if funding and funding.get("fundingRate") is not None:
            funding_rate = float(funding["fundingRate"])
    except Exception as exc:
        logger.warning("هشدار دریافت نرخ فاندینگ (%s): %s", symbol, exc)

    try:
        oi = exchange.fetch_open_interest(symbol)
        if oi and oi.get("openInterestAmount") is not None:
            oi_value = float(oi["openInterestAmount"])
        elif oi and oi.get("openInterestValue") is not None:
            oi_value = float(oi["openInterestValue"])
    except Exception as exc:
        logger.warning("هشدار دریافت حجم قراردادهای باز (%s): %s", symbol, exc)

    return df_15m, df_1h, funding_rate, oi_value


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return (100 - (100 / (1 + rs))).fillna(50.0)


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high_low = df["high"] - df["low"]
    high_close = (df["high"] - df["close"].shift(1)).abs()
    low_close = (df["low"] - df["close"].shift(1)).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean().bfill()


def compute_macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = series.ewm(span=fast, adjust=False).mean()
    ema_slow = series.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def prepare_indicators(df_15m: pd.DataFrame, df_1h: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    df15 = df_15m.copy()
    df1h = df_1h.copy()

    df15["ema20"] = df15["close"].ewm(span=20, adjust=False).mean()
    df15["ema50"] = df15["close"].ewm(span=50, adjust=False).mean()
    df15["ema200"] = df15["close"].ewm(span=200, adjust=False).mean()
    df15["rsi"] = compute_rsi(df15["close"], 14)
    df15["atr"] = compute_atr(df15, 14)
    df15["vol_sma20"] = df15["volume"].rolling(20).mean().bfill()
    macd_line, signal_line, hist = compute_macd(df15["close"])
    df15["macd_hist"] = hist
    df15["macd_above_sig"] = macd_line > signal_line

    df1h["ema50"] = df1h["close"].ewm(span=50, adjust=False).mean()
    df1h["ema200"] = df1h["close"].ewm(span=200, adjust=False).mean()
    return df15, df1h


def evaluate_row(
    symbol: str,
    df_15m: pd.DataFrame,
    df_1h: pd.DataFrame,
    pos_15m: int,
    funding_rate: float = 0.0,
    oi_change_pct: float = 0.0,
) -> dict:
    symbol_fa = get_symbol_fa(symbol)
    min_rr = float(os.getenv("MIN_RR", "1.25"))
    min_conf = float(os.getenv("MIN_CONFIDENCE", "0.55"))
    max_atr_pct = float(os.getenv("MAX_ATR_PCT", "3.5"))
    min_vol_ratio = float(os.getenv("MIN_VOL_RATIO", "0.65"))
    max_funding_abs = float(os.getenv("MAX_FUNDING_ABS", "0.0010"))
    max_ema20_stretch_atr = float(os.getenv("MAX_EMA20_STRETCH_ATR", "2.0"))
    min_sl_pct = float(os.getenv("MIN_SL_PCT", "0.35"))
    max_sl_pct = float(os.getenv("MAX_SL_PCT", "3.0"))

    candle_15m = df_15m.iloc[pos_15m]
    prev_15m = df_15m.iloc[pos_15m - 1] if pos_15m > 0 else candle_15m

    ts_15m = candle_15m["timestamp"]
    htf_slice = df_1h[df_1h["timestamp"] <= ts_15m]
    candle_1h = htf_slice.iloc[-1] if not htf_slice.empty else df_1h.iloc[-1]

    entry = float(candle_15m["close"])
    atr = max(float(candle_15m["atr"]), 1e-9)
    rsi = float(candle_15m["rsi"])
    ema20 = float(candle_15m["ema20"])
    ema50 = float(candle_15m["ema50"])
    ema200 = float(candle_15m["ema200"])
    vol = float(candle_15m["volume"])
    vol_sma20 = max(float(candle_15m["vol_sma20"]), 1e-9)
    vol_ratio = round(vol / vol_sma20, 2)

    macd_hist_now = float(candle_15m["macd_hist"])
    macd_hist_prev = float(prev_15m["macd_hist"])
    macd_above_sig = bool(candle_15m["macd_above_sig"])

    htf_ema50_bull = bool(candle_1h["close"] > candle_1h["ema50"])
    htf_ema200_bull = bool(candle_1h["close"] > candle_1h["ema200"])
    htf_bullish = htf_ema50_bull
    atr_pct = (atr / entry * 100.0) if entry > 0 else 0.0
    ema20_dist_atr = abs(entry - ema20) / atr

    window_15m = df_15m.iloc[: pos_15m + 1]
    nearest_support = float(window_15m["low"].tail(40).min())
    nearest_resistance = float(window_15m["high"].tail(40).max())

    long_score = 0.0
    short_score = 0.0
    reasons = [
        f"روند ۱ساعته: {'صعودی' if htf_ema50_bull else 'نزولی'}",
        f"نوسان: {round(atr_pct, 2)}%",
        f"حجم: {vol_ratio}",
    ]

    if entry > ema20 > ema50:
        long_score += 0.25
        reasons.append("روند صعودی ۱۵ دقیقه")
    elif entry > ema50 and entry >= ema20 * 0.997:
        long_score += 0.15
        reasons.append("تمایل صعودی ۱۵ دقیقه")
    elif entry < ema20 < ema50:
        short_score += 0.25
        reasons.append("روند نزولی ۱۵ دقیقه")
    elif entry < ema50 and entry <= ema20 * 1.003:
        short_score += 0.15
        reasons.append("تمایل نزولی ۱۵ دقیقه")

    if htf_ema50_bull and entry > ema200:
        long_score += 0.20
        if htf_ema200_bull:
            long_score += 0.05
            reasons.append("هم‌راستایی کامل با روند ۱ساعته")
        else:
            reasons.append("روند کلی صعودی")
    elif (not htf_ema50_bull) and entry < ema200:
        short_score += 0.20
        if not htf_ema200_bull:
            short_score += 0.05
            reasons.append("هم‌راستایی کامل با روند نزولی ۱ساعته")
        else:
            reasons.append("روند کلی نزولی")
    else:
        reasons.append("روند کلی ناهماهنگ")

    c_open = float(candle_15m["open"])
    c_high = float(candle_15m["high"])
    c_low = float(candle_15m["low"])
    c_range = max(c_high - c_low, 1e-9)
    body_ratio = abs(entry - c_open) / c_range

    bullish_candle = bool(entry > c_open)
    bearish_candle = bool(entry < c_open)
    prev_bullish = bool(float(prev_15m["close"]) > float(prev_15m["open"]))
    prev_bearish = bool(float(prev_15m["close"]) < float(prev_15m["open"]))

    if 35 <= rsi <= 70 and (bullish_candle or (prev_bullish and entry >= ema20)):
        long_score += 0.15
        if body_ratio >= 0.45 and bullish_candle:
            long_score += 0.05
            reasons.append("کندل صعودی قدرتمند و RSI مناسب")
        else:
            reasons.append("مومنتوم صعودی مناسب")
    elif rsi > 72:
        long_score -= 0.15
        reasons.append("فیلتر اشباع خرید")

    if 30 <= rsi <= 65 and (bearish_candle or (prev_bearish and entry <= ema20)):
        short_score += 0.15
        if body_ratio >= 0.45 and bearish_candle:
            short_score += 0.05
            reasons.append("کندل نزولی قدرتمند و RSI مناسب")
        else:
            reasons.append("مومنتوم نزولی مناسب")
    elif rsi < 28:
        short_score -= 0.15
        reasons.append("فیلتر اشباع فروش")

    if macd_above_sig and macd_hist_now >= macd_hist_prev:
        long_score += 0.15
        reasons.append("تایید MACD صعودی")
    elif (not macd_above_sig) and macd_hist_now <= macd_hist_prev:
        short_score += 0.15
        reasons.append("تایید MACD نزولی")

    if vol_ratio >= min_vol_ratio:
        if entry >= ema20 and (bullish_candle or htf_bullish):
            long_score += 0.15
            reasons.append("تایید حجم لانگ")
        elif entry <= ema20 and (bearish_candle or not htf_bullish):
            short_score += 0.15
            reasons.append("تایید حجم شورت")
    else:
        reasons.append("حجم پایین")

    if oi_change_pct > 0:
        if entry >= ema20:
            long_score += 0.10
        elif entry <= ema20:
            short_score += 0.10
        reasons.append(f"رشد OI ({oi_change_pct}%)")

    if ema20_dist_atr > max_ema20_stretch_atr:
        if entry > ema20:
            long_score -= 0.15
            reasons.append("کشیدگی زیاد نسبت به EMA20")
        else:
            short_score -= 0.15
            reasons.append("کشیدگی زیاد نسبت به EMA20")

    if funding_rate > max_funding_abs:
        long_score -= 0.10
        reasons.append("فاندینگ مثبت بالا")
    elif funding_rate < -max_funding_abs:
        short_score -= 0.10
        reasons.append("فاندینگ منفی شدید")

    high_vol_blocked = atr_pct > max_atr_pct
    if high_vol_blocked:
        reasons.append(f"مسدود به دلیل نوسان > {max_atr_pct}%")

    long_score = max(0.0, round(long_score, 2))
    short_score = max(0.0, round(short_score, 2))

    raw_sl_dist = atr * 1.25
    min_sl_dist = entry * (min_sl_pct / 100.0)
    max_sl_dist = entry * (max_sl_pct / 100.0)
    sl_dist = min(max(raw_sl_dist, min_sl_dist), max_sl_dist)
    sl_pct = round((sl_dist / entry) * 100.0, 2) if entry > 0 else 0.0

    ref_sl_long = entry - sl_dist
    ref_tp1_long = entry + sl_dist * 1.35
    raw_tp2_long = entry + sl_dist * 2.2
    if nearest_resistance > ref_tp1_long:
        raw_tp2_long = min(raw_tp2_long, nearest_resistance * 0.999)
    ref_rr_long = round(max(0.0, (ref_tp1_long - entry) / max(entry - ref_sl_long, 1e-6)), 2)

    ref_sl_short = entry + sl_dist
    ref_tp1_short = entry - sl_dist * 1.35
    raw_tp2_short = entry - sl_dist * 2.2
    if nearest_support < ref_tp1_short:
        raw_tp2_short = max(raw_tp2_short, nearest_support * 1.001)
    ref_rr_short = round(max(0.0, (entry - ref_tp1_short) / max(ref_sl_short - entry, 1e-6)), 2)

    signal = "HOLD"
    signal_fa = "انتظار (بدون سیگنال)"
    confidence = round(max(long_score, short_score), 2)
    stop_loss = None
    tp1 = None
    take_profit = None
    actual_rr = None

    if not high_vol_blocked:
        if long_score >= min_conf and long_score > short_score and ref_rr_long >= min_rr and rsi <= 72:
            signal = "LONG"
            signal_fa = "خرید / لانگ"
            confidence = long_score
            stop_loss = round(ref_sl_long, 4)
            tp1 = round(ref_tp1_long, 4)
            take_profit = round(raw_tp2_long, 4)
            actual_rr = ref_rr_long
        elif short_score >= min_conf and short_score > long_score and ref_rr_short >= min_rr and rsi >= 28:
            signal = "SHORT"
            signal_fa = "فروش / شورت"
            confidence = short_score
            stop_loss = round(ref_sl_short, 4)
            tp1 = round(ref_tp1_short, 4)
            take_profit = round(raw_tp2_short, 4)
            actual_rr = ref_rr_short

    return {
        "timestamp": str(ts_15m),
        "symbol": symbol,
        "symbol_fa": symbol_fa,
        "signal": signal,
        "signal_fa": signal_fa,
        "confidence": confidence,
        "long_conf": long_score,
        "short_conf": short_score,
        "actual_rr": actual_rr,
        "sl_pct": sl_pct,
        "entry": round(entry, 4),
        "rsi": round(rsi, 2),
        "atr": round(atr, 4),
        "atr_pct": round(atr_pct, 2),
        "vol_ratio": vol_ratio,
        "stop_loss": stop_loss,
        "tp1": tp1,
        "take_profit": take_profit,
        "nearest_support": round(nearest_support, 4),
        "nearest_resistance": round(nearest_resistance, 4),
        "funding_rate": funding_rate,
        "oi_change_pct": oi_change_pct,
        "reasons": " | ".join(reasons),
    }


def main():
    raw_symbols = os.getenv("SYMBOLS", os.getenv("SYMBOL", "BTC/USDT,ETH/USDT"))
    symbols = [s.strip() for s in raw_symbols.split(",") if s.strip()]
    use_closed_candle = os.getenv("USE_CLOSED_CANDLE", "true").lower() == "true"
    heartbeat_every = int(os.getenv("HEARTBEAT_EVERY_RUNS", "1"))
    run_count = int(os.getenv("GITHUB_RUN_NUMBER", "0"))

    state = load_state(STATE_FILE)
    last_alerts = state.get("last_alerts", {})
    if not isinstance(last_alerts, dict):
        last_alerts = {}

    exchange = build_exchange()
    exchange.load_markets()

    summaries = []
    signals_sent = 0
    state_changed = False

    for raw_sym in symbols:
        symbol = resolve_symbol(exchange, raw_sym)
        try:
            df_15m_raw, df_1h_raw, funding_rate, _ = fetch_market_data(exchange, symbol)
            df_15m, df_1h = prepare_indicators(df_15m_raw, df_1h_raw)
            pos_15m = (len(df_15m) - 2) if (use_closed_candle and len(df_15m) >= 3) else (len(df_15m) - 1)
            res = evaluate_row(symbol, df_15m, df_1h, pos_15m, funding_rate=funding_rate)
            summaries.append(res)

            logger.info(
                "[%s] %s | %s | entry=%s | long=%s short=%s | rsi=%s | vol=%s",
                symbol,
                res["timestamp"],
                res["signal"],
                res["entry"],
                res["long_conf"],
                res["short_conf"],
                res["rsi"],
                res["vol_ratio"],
            )

            alert_key = f"{res['timestamp']}|{res['signal']}"
            if res["signal"] in ("LONG", "SHORT") and last_alerts.get(symbol) != alert_key:
                if send_telegram_message(format_signal_message(res)):
                    last_alerts[symbol] = alert_key
                    signals_sent += 1
                    state_changed = True
        except Exception as exc:
            logger.error("خطا در بررسی نماد %s: %s", symbol, exc)

    if state_changed:
        state["last_alerts"] = last_alerts
        save_state(state, STATE_FILE)

    if signals_sent == 0 and summaries and heartbeat_every > 0 and (run_count % heartbeat_every == 0):
        send_telegram_message(format_heartbeat_message(summaries))


if __name__ == "__main__":
    main()
