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


def get_symbol_fa(symbol: str) -> str:
    clean = symbol.strip().upper().split(":")[0]
    mapping = {
        "BTC/USDT": "بیت کوین / تتر",
        "ETH/USDT": "اتریوم / تتر",
        "SOL/USDT": "سولانا / تتر",
    }
    return mapping.get(clean, symbol)


def send_telegram_message(text: str) -> bool:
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
    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.status_code == 200:
            logger.info("پیام تلگرام با موفقیت ارسال شد.")
            return True
        logger.error("خطای تلگرام %s: %s", resp.status_code, resp.text)
        return False
    except Exception as exc:
        logger.error("خطا در ارسال پیام تلگرام: %s", exc)
        return False


def format_signal_message(result: dict) -> str:
    return (
        f"🚨 سیگنال جدید ({result['symbol_fa']})\n"
        f"• زمان کندل: {result['timestamp']}\n"
        f"• نوع سیگنال: {result['signal_fa']}\n"
        f"• سطح اطمینان: {result['confidence']} (خرید/لانگ: {result['long_conf']} | فروش/شورت: {result['short_conf']})\n"
        f"• قیمت ورود: {result['entry']}\n"
        f"• حد ضرر: {result['stop_loss']}\n"
        f"• حد سود اول: {result['tp1']}\n"
        f"• حد سود دوم: {result['take_profit']}\n"
        f"• نسبت سود به ضرر: {result['actual_rr']}\n"
        f"• قدرت نسبی / درصد نوسان: {result['rsi']} / {result['atr_pct']}%\n"
        f"• نسبت حجم / فاندینگ: {result['vol_ratio']} / {result['funding_rate']}\n"
        f"• حمایت / مقاومت نزدیک: {result['nearest_support']} / {result['nearest_resistance']}\n"
        f"• دلایل و فیلترها: {result['reasons']}"
    )


def format_hold_message(result: dict) -> str:
    return (
        f"📊 گزارش بررسی بازار ({result['symbol_fa']})\n"
        f"• زمان کندل: {result['timestamp']}\n"
        f"• وضعیت فعلی: {result['signal_fa']}\n"
        f"• قیمت فعلی: {result['entry']}\n"
        f"• امتیاز خرید/لانگ و فروش/شورت: {result['long_conf']} / {result['short_conf']}\n"
        f"• قدرت نسبی / درصد نوسان: {result['rsi']} / {result['atr_pct']}%\n"
        f"• نسبت حجم: {result['vol_ratio']}\n"
        f"• مرجع خرید/لانگ (حد ضرر / سود ۱ / سود ۲ / نسبت): {result['ref_sl_long']} / {result['ref_tp1_long']} / {result['ref_tp2_long']} / {result['ref_rr_long']}\n"
        f"• مرجع فروش/شورت (حد ضرر / سود ۱ / سود ۲ / نسبت): {result['ref_sl_short']} / {result['ref_tp1_short']} / {result['ref_tp2_short']} / {result['ref_rr_short']}\n"
        f"• حمایت / مقاومت نزدیک: {result['nearest_support']} / {result['nearest_resistance']}\n"
        f"• نرخ فاندینگ / تغییر قراردادهای باز: {result['funding_rate']} / {result['oi_change_pct']}%\n"
        f"• دلایل و فیلترها: {result['reasons']}"
    )


def build_exchange() -> ccxt.Exchange:
    market_type = os.getenv("MARKET_TYPE", "swap").strip().lower()
    if market_type == "swap" and hasattr(ccxt, "kucoinfutures"):
        return ccxt.kucoinfutures({"enableRateLimit": True})
    return ccxt.kucoin({"enableRateLimit": True, "options": {"defaultType": market_type}})


def resolve_symbol(exchange: ccxt.Exchange, raw_symbol: str) -> str:
    clean_raw = raw_symbol.strip()
    if clean_raw in exchange.markets:
        return clean_raw
    if ":" not in clean_raw and f"{clean_raw}:USDT" in exchange.markets:
        return f"{clean_raw}:USDT"
    return clean_raw


def fetch_market_data(exchange: ccxt.Exchange, symbol: str, limit_15m: int = 240, limit_1h: int = 120):
    ohlcv_15m = exchange.fetch_ohlcv(symbol, timeframe="15m", limit=limit_15m)
    ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe="1h", limit=limit_1h)

    if not ohlcv_15m or not ohlcv_1h:
        raise ValueError(f"داده کندل برای نماد {symbol} دریافت نشد.")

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
    min_rr = float(os.getenv("MIN_RR", "1.3"))
    min_conf = float(os.getenv("MIN_CONFIDENCE", "0.65"))
    max_atr_pct = float(os.getenv("MAX_ATR_PCT", "3.0"))
    min_vol_ratio = float(os.getenv("MIN_VOL_RATIO", "0.75"))
    max_funding_abs = float(os.getenv("MAX_FUNDING_ABS", "0.0008"))
    max_ema20_stretch_atr = float(os.getenv("MAX_EMA20_STRETCH_ATR", "1.8"))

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

    htf_bullish = bool(candle_1h["close"] > candle_1h["ema50"])
    atr_pct = (atr / entry * 100.0) if entry > 0 else 0.0
    ema20_dist_atr = abs(entry - ema20) / atr

    window_15m = df_15m.iloc[: pos_15m + 1]
    nearest_support = float(window_15m["low"].tail(40).min())
    nearest_resistance = float(window_15m["high"].tail(40).max())

    long_score = 0.0
    short_score = 0.0
    reasons = [
        f"روند تایم فریم بالا: {'صعودی' if htf_bullish else 'نزولی'}",
        f"درصد نوسان: {round(atr_pct, 2)}%",
        f"نسبت حجم: {vol_ratio}",
    ]

    if entry > ema20 > ema50:
        long_score += 0.25
        reasons.append("روند صعودی ۱۵ دقیقه")
    elif entry > ema50 and entry >= ema20 * 0.998:
        long_score += 0.15
        reasons.append("تمایل صعودی ۱۵ دقیقه")
    elif entry < ema20 < ema50:
        short_score += 0.25
        reasons.append("روند نزولی ۱۵ دقیقه")
    elif entry < ema50 and entry <= ema20 * 1.002:
        short_score += 0.15
        reasons.append("تمایل نزولی ۱۵ دقیقه")

    if htf_bullish and entry > ema200:
        long_score += 0.20
        reasons.append("روند کلی صعودی")
    elif (not htf_bullish) and entry < ema200:
        short_score += 0.20
        reasons.append("روند کلی نزولی")
    else:
        reasons.append("روند کلی ناهماهنگ")

    bullish_candle = bool(candle_15m["close"] > candle_15m["open"])
    bearish_candle = bool(candle_15m["close"] < candle_15m["open"])
    prev_bullish = bool(prev_15m["close"] > prev_15m["open"])
    prev_bearish = bool(prev_15m["close"] < prev_15m["open"])

    if 36 <= rsi <= 68 and (bullish_candle or (prev_bullish and entry >= ema20)):
        long_score += 0.15
        reasons.append("مومنتوم صعودی مناسب")
    elif rsi > 70:
        long_score -= 0.15
        reasons.append("فیلتر اشباع خرید")

    if 32 <= rsi <= 64 and (bearish_candle or (prev_bearish and entry <= ema20)):
        short_score += 0.15
        reasons.append("مومنتوم نزولی مناسب")
    elif rsi < 30:
        short_score -= 0.15
        reasons.append("فیلتر اشباع فروش")

    if macd_above_sig and macd_hist_now >= macd_hist_prev:
        long_score += 0.15
        reasons.append("تایید مومنتوم MACD صعودی")
    elif (not macd_above_sig) and macd_hist_now <= macd_hist_prev:
        short_score += 0.15
        reasons.append("تایید مومنتوم MACD نزولی")

    if vol_ratio >= min_vol_ratio:
        if entry >= ema20 and (bullish_candle or htf_bullish):
            long_score += 0.15
            reasons.append("تایید حجم برای خرید/لانگ")
        elif entry <= ema20 and (bearish_candle or not htf_bullish):
            short_score += 0.15
            reasons.append("تایید حجم برای فروش/شورت")
    else:
        reasons.append("حجم معاملات پایین")

    if oi_change_pct > 0:
        if entry >= ema20:
            long_score += 0.10
        elif entry <= ema20:
            short_score += 0.10
        reasons.append(f"افزایش قراردادهای باز ({oi_change_pct}%)")

    if ema20_dist_atr > max_ema20_stretch_atr:
        if entry > ema20:
            long_score -= 0.15
            reasons.append("فاصله زیاد قیمت از EMA20 (ریسک اصلاح)")
        else:
            short_score -= 0.15
            reasons.append("فاصله زیاد قیمت از EMA20 (ریسک برگشت)")

    if funding_rate > max_funding_abs:
        long_score -= 0.10
        reasons.append("فاندینگ مثبت بالا (احتیاط در لانگ)")
    elif funding_rate < -max_funding_abs:
        short_score -= 0.10
        reasons.append("فاندینگ منفی شدید (احتیاط در شورت)")

    high_vol_blocked = atr_pct > max_atr_pct
    if high_vol_blocked:
        reasons.append(f"مسدود به دلیل نوسان بالا (بیش از {max_atr_pct}%)")

    long_score = max(0.0, round(long_score, 2))
    short_score = max(0.0, round(short_score, 2))

    sl_dist = max(atr * 1.3, entry * 0.004)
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
        if long_score >= min_conf and long_score > short_score and ref_rr_long >= min_rr and rsi <= 70:
            signal = "LONG"
            signal_fa = "خرید / لانگ"
            confidence = long_score
            stop_loss = round(ref_sl_long, 4)
            tp1 = round(ref_tp1_long, 4)
            take_profit = round(raw_tp2_long, 4)
            actual_rr = ref_rr_long
        elif short_score >= min_conf and short_score > long_score and ref_rr_short >= min_rr and rsi >= 30:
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
        "entry": round(entry, 4),
        "rsi": round(rsi, 2),
        "atr": round(atr, 4),
        "atr_pct": round(atr_pct, 2),
        "vol_ratio": vol_ratio,
        "stop_loss": stop_loss,
        "tp1": tp1,
        "take_profit": take_profit,
        "ref_sl_long": round(ref_sl_long, 4),
        "ref_tp1_long": round(ref_tp1_long, 4),
        "ref_tp2_long": round(raw_tp2_long, 4),
        "ref_rr_long": ref_rr_long,
        "ref_sl_short": round(ref_sl_short, 4),
        "ref_tp1_short": round(ref_tp1_short, 4),
        "ref_tp2_short": round(raw_tp2_short, 4),
        "ref_rr_short": ref_rr_short,
        "nearest_support": round(nearest_support, 4),
        "nearest_resistance": round(nearest_resistance, 4),
        "funding_rate": funding_rate,
        "oi_change_pct": oi_change_pct,
        "reasons": " | ".join(reasons),
        "data_source": "صرافی کوکوین",
    }


def evaluate_symbol_once(
    exchange: ccxt.Exchange,
    symbol: str,
    prev_oi: float | None,
    last_alert_key: tuple[str, str] | None,
):
    use_closed_candle = os.getenv("USE_CLOSED_CANDLE", "true").lower() == "true"
    df_15m_raw, df_1h_raw, funding_rate, oi_value = fetch_market_data(exchange, symbol)
    df_15m, df_1h = prepare_indicators(df_15m_raw, df_1h_raw)

    pos_15m = (len(df_15m) - 2) if (use_closed_candle and len(df_15m) >= 3) else (len(df_15m) - 1)

    oi_change_pct = 0.0
    if prev_oi and prev_oi > 0 and oi_value is not None:
        oi_change_pct = round(((oi_value - prev_oi) / prev_oi) * 100.0, 2)

    result = evaluate_row(
        symbol=symbol,
        df_15m=df_15m,
        df_1h=df_1h,
        pos_15m=pos_15m,
        funding_rate=funding_rate,
        oi_change_pct=oi_change_pct,
    )

    logger.info(
        "[%s] %s | %s | entry=%s | long=%s short=%s | rsi=%s | vol=%s",
        symbol,
        result["timestamp"],
        result["signal"],
        result["entry"],
        result["long_conf"],
        result["short_conf"],
        result["rsi"],
        result["vol_ratio"],
    )

    send_hold = os.getenv("SEND_HOLD_ALERTS", "false").lower() == "true"
    alert_key = (result["timestamp"], result["signal"])
    if result["signal"] in ("LONG", "SHORT") and alert_key != last_alert_key:
        if send_telegram_message(format_signal_message(result)):
            last_alert_key = alert_key
    elif send_hold and alert_key != last_alert_key:
        if send_telegram_message(format_hold_message(result)):
            last_alert_key = alert_key

    next_oi = oi_value if oi_value is not None else prev_oi
    return result, next_oi, last_alert_key


def run_backtest(exchange: ccxt.Exchange, symbols: list[str]):
    lookback_bars = int(os.getenv("BACKTEST_BARS", "120"))
    hold_bars = int(os.getenv("BACKTEST_HOLD_BARS", "8"))

    for raw_sym in symbols:
        symbol = resolve_symbol(exchange, raw_sym)
        df_15m_raw, df_1h_raw, _, _ = fetch_market_data(exchange, symbol, limit_15m=500, limit_1h=250)
        df_15m, df_1h = prepare_indicators(df_15m_raw, df_1h_raw)

        start_idx = max(50, len(df_15m) - lookback_bars - hold_bars - 1)
        end_idx = len(df_15m) - hold_bars - 1

        trades = []
        for idx in range(start_idx, end_idx):
            res = evaluate_row(symbol, df_15m, df_1h, idx)
            if res["signal"] not in ("LONG", "SHORT"):
                continue

            entry = res["entry"]
            sl = res["stop_loss"]
            tp1 = res["tp1"]
            risk = abs(entry - sl)
            if risk <= 0:
                continue

            future_slice = df_15m.iloc[idx + 1 : idx + 1 + hold_bars]
            outcome_r = None
            for _, f_row in future_slice.iterrows():
                high_p = float(f_row["high"])
                low_p = float(f_row["low"])
                if res["signal"] == "LONG":
                    if low_p <= sl:
                        outcome_r = -1.0
                        break
                    if high_p >= tp1:
                        outcome_r = round((tp1 - entry) / risk, 2)
                        break
                else:
                    if high_p >= sl:
                        outcome_r = -1.0
                        break
                    if low_p <= tp1:
                        outcome_r = round((entry - tp1) / risk, 2)
                        break

            if outcome_r is None:
                last_close = float(future_slice.iloc[-1]["close"])
                raw_pnl = (last_close - entry) if res["signal"] == "LONG" else (entry - last_close)
                outcome_r = round(raw_pnl / risk, 2)

            trades.append(outcome_r)

        total_trades = len(trades)
        wins = sum(1 for r in trades if r > 0)
        win_rate = round((wins / total_trades) * 100.0, 1) if total_trades > 0 else 0.0
        total_r = round(sum(trades), 2)
        avg_r = round(total_r / total_trades, 2) if total_trades > 0 else 0.0

        logger.info(
            "=== بک‌تست %s (%s کندل) === سیگنال‌ها: %s | برد: %s (%s%%) | مجموع R: %s | میانگین R: %s",
            symbol,
            lookback_bars,
            total_trades,
            wins,
            win_rate,
            total_r,
            avg_r,
        )


def main():
    run_mode = os.getenv("RUN_MODE", "continuous").strip().lower()
    interval = int(os.getenv("INTERVAL_SECONDS", "300"))
    raw_symbols = os.getenv("SYMBOLS", os.getenv("SYMBOL", "BTC/USDT,ETH/USDT,SOL/USDT"))
    symbols = [s.strip() for s in raw_symbols.split(",") if s.strip()]

    exchange = build_exchange()
    exchange.load_markets()
    resolved_symbols = [resolve_symbol(exchange, s) for s in symbols]

    if run_mode == "backtest":
        logger.info("شروع بک‌تست روی نمادها: %s", ", ".join(resolved_symbols))
        run_backtest(exchange, resolved_symbols)
        return

    prev_oi_map: dict[str, float | None] = {s: None for s in resolved_symbols}
    last_alert_map: dict[str, tuple[str, str] | None] = {s: None for s in resolved_symbols}

    if run_mode == "once":
        for sym in resolved_symbols:
            _, prev_oi_map[sym], last_alert_map[sym] = evaluate_symbol_once(
                exchange, sym, prev_oi_map[sym], last_alert_map[sym]
            )
        return

    logger.info(
        "شروع مانیتورینگ چند نمادی (%s) هر %s ثانیه",
        ", ".join(resolved_symbols),
        interval,
    )
    while True:
        for sym in resolved_symbols:
            try:
                _, prev_oi_map[sym], last_alert_map[sym] = evaluate_symbol_once(
                    exchange, sym, prev_oi_map[sym], last_alert_map[sym]
                )
            except Exception as exc:
                logger.error("خطا در بررسی نماد %s: %s", sym, exc)
        logger.info("انتظار به مدت %s ثانیه تا بررسی بعدی...", interval)
        time.sleep(interval)


if __name__ == "__main__":
    main()
