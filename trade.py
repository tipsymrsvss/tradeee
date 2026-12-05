import os
import time
import logging
import requests
import ccxt
import numpy as np
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger("signal_engine")


def get_symbol_fa(symbol: str) -> str:
    mapping = {
        "BTC/USDT": "بیت کوین / تتر",
        "ETH/USDT": "اتریوم / تتر",
        "SOL/USDT": "سولانا / تتر",
    }
    return mapping.get(symbol.strip().upper(), symbol)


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
        f"• نسبت حجم: {result['vol_ratio']}\n"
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


def fetch_kucoin_market_data(exchange: ccxt.Exchange, symbol: str = "BTC/USDT"):
    ohlcv_15m = exchange.fetch_ohlcv(symbol, timeframe="15m", limit=240)
    ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe="1h", limit=120)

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
        logger.warning("هشدار دریافت نرخ فاندینگ: %s", exc)

    try:
        oi = exchange.fetch_open_interest(symbol)
        if oi and oi.get("openInterestAmount") is not None:
            oi_value = float(oi["openInterestAmount"])
        elif oi and oi.get("openInterestValue") is not None:
            oi_value = float(oi["openInterestValue"])
    except Exception as exc:
        logger.warning("هشدار دریافت حجم قراردادهای باز: %s", exc)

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


def evaluate_once(exchange: ccxt.Exchange, prev_oi: float | None):
    symbol = os.getenv("SYMBOL", "BTC/USDT")
    symbol_fa = get_symbol_fa(symbol)
    min_rr = float(os.getenv("MIN_RR", "1.6"))
    min_conf = float(os.getenv("MIN_CONFIDENCE", "0.70"))
    max_atr_pct = float(os.getenv("MAX_ATR_PCT", "2.5"))
    min_vol_ratio = float(os.getenv("MIN_VOL_RATIO", "1.0"))

    df_15m, df_1h, funding_rate, oi_value = fetch_kucoin_market_data(exchange, symbol)

    df_15m["ema20"] = df_15m["close"].ewm(span=20, adjust=False).mean()
    df_15m["ema50"] = df_15m["close"].ewm(span=50, adjust=False).mean()
    df_15m["ema200"] = df_15m["close"].ewm(span=200, adjust=False).mean()
    df_15m["rsi"] = compute_rsi(df_15m["close"], 14)
    df_15m["atr"] = compute_atr(df_15m, 14)
    df_15m["vol_sma20"] = df_15m["volume"].rolling(20).mean().bfill()

    df_1h["ema50"] = df_1h["close"].ewm(span=50, adjust=False).mean()

    last_15m = df_15m.iloc[-1]
    last_1h = df_1h.iloc[-1]

    entry = float(last_15m["close"])
    atr = float(last_15m["atr"])
    rsi = float(last_15m["rsi"])
    ema20 = float(last_15m["ema20"])
    ema50 = float(last_15m["ema50"])
    ema200 = float(last_15m["ema200"])
    vol = float(last_15m["volume"])
    vol_sma20 = max(float(last_15m["vol_sma20"]), 1e-9)
    vol_ratio = round(vol / vol_sma20, 2)

    htf_bullish = bool(last_1h["close"] > last_1h["ema50"])
    atr_pct = (atr / entry * 100.0) if entry > 0 else 0.0

    oi_change_pct = 0.0
    if prev_oi and prev_oi > 0 and oi_value is not None:
        oi_change_pct = round(((oi_value - prev_oi) / prev_oi) * 100.0, 2)

    nearest_support = float(df_15m["low"].tail(40).min())
    nearest_resistance = float(df_15m["high"].tail(40).max())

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
    elif entry < ema20 < ema50:
        short_score += 0.25
        reasons.append("روند نزولی ۱۵ دقیقه")

    if htf_bullish and entry > ema200:
        long_score += 0.25
        reasons.append("روند کلی صعودی")
    elif (not htf_bullish) and entry < ema200:
        short_score += 0.25
        reasons.append("روند کلی نزولی")
    else:
        reasons.append("روند کلی ناهماهنگ")

    bullish_candle = bool(last_15m["close"] > last_15m["open"])
    bearish_candle = bool(last_15m["close"] < last_15m["open"])

    if 38 <= rsi <= 65 and bullish_candle:
        long_score += 0.15
        reasons.append("مومنتوم و کندل صعودی مناسب")
    elif rsi > 68:
        long_score -= 0.15
        reasons.append("فیلتر اشباع خرید")

    if 35 <= rsi <= 62 and bearish_candle:
        short_score += 0.15
        reasons.append("مومنتوم و کندل نزولی مناسب")
    elif rsi < 32:
        short_score -= 0.15
        reasons.append("فیلتر اشباع فروش")

    if vol_ratio >= min_vol_ratio:
        if bullish_candle and entry >= ema20:
            long_score += 0.15
            reasons.append("تایید حجم برای خرید/لانگ")
        elif bearish_candle and entry <= ema20:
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

    high_vol_blocked = atr_pct > max_atr_pct
    if high_vol_blocked:
        reasons.append(f"مسدود به دلیل نوسان بالا (بیش از {max_atr_pct}%)")

    long_score = max(0.0, round(long_score, 2))
    short_score = max(0.0, round(short_score, 2))

    sl_dist = max(atr * 1.5, entry * 0.004)
    ref_sl_long = round(entry - sl_dist, 4)
    ref_tp1_long = round(entry + sl_dist * 1.2, 4)
    ref_tp2_long = round(min(entry + sl_dist * 2.2, nearest_resistance * 0.999), 4)
    ref_rr_long = round(max(0.0, (ref_tp2_long - entry) / max(entry - ref_sl_long, 1e-6)), 2)

    ref_sl_short = round(entry + sl_dist, 4)
    ref_tp1_short = round(entry - sl_dist * 1.2, 4)
    ref_tp2_short = round(max(entry - sl_dist * 2.2, nearest_support * 1.001), 4)
    ref_rr_short = round(max(0.0, (entry - ref_tp2_short) / max(ref_sl_short - entry, 1e-6)), 2)

    signal = "HOLD"
    signal_fa = "انتظار (بدون سیگنال)"
    confidence = round(max(long_score, short_score), 2)
    stop_loss = None
    tp1 = None
    take_profit = None
    actual_rr = None

    if not high_vol_blocked:
        if long_score >= min_conf and long_score > short_score and ref_rr_long >= min_rr and rsi <= 68:
            signal = "LONG"
            signal_fa = "خرید / لانگ"
            confidence = long_score
            stop_loss = ref_sl_long
            tp1 = ref_tp1_long
            take_profit = ref_tp2_long
            actual_rr = ref_rr_long
        elif short_score >= min_conf and short_score > long_score and ref_rr_short >= min_rr and rsi >= 32:
            signal = "SHORT"
            signal_fa = "فروش / شورت"
            confidence = short_score
            stop_loss = ref_sl_short
            tp1 = ref_tp1_short
            take_profit = ref_tp2_short
            actual_rr = ref_rr_short

    result = {
        "timestamp": str(last_15m["timestamp"]),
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
        "ref_sl_long": ref_sl_long,
        "ref_tp1_long": ref_tp1_long,
        "ref_tp2_long": ref_tp2_long,
        "ref_rr_long": ref_rr_long,
        "ref_sl_short": ref_sl_short,
        "ref_tp1_short": ref_tp1_short,
        "ref_tp2_short": ref_tp2_short,
        "ref_rr_short": ref_rr_short,
        "nearest_support": round(nearest_support, 4),
        "nearest_resistance": round(nearest_resistance, 4),
        "funding_rate": funding_rate,
        "oi_change_pct": oi_change_pct,
        "reasons": " | ".join(reasons),
        "data_source": "صرافی کوکوین",
    }

    logger.info("=== گزارش ارزیابی سیگنال ===")
    for k, v in result.items():
        logger.info("%s: %s", k, v)

    send_hold = os.getenv("SEND_HOLD_ALERTS", "false").lower() == "true"
    if signal in ("LONG", "SHORT"):
        send_telegram_message(format_signal_message(result))
    elif send_hold:
        send_telegram_message(format_hold_message(result))

    return oi_value if oi_value is not None else prev_oi


def main():
    run_mode = os.getenv("RUN_MODE", "continuous").strip().lower()
    interval = int(os.getenv("INTERVAL_SECONDS", "300"))
    symbol = os.getenv("SYMBOL", "BTC/USDT")

    exchange = ccxt.kucoin({"enableRateLimit": True})
    prev_oi = None

    if run_mode == "once":
        logger.info("اجرای تک مرحله ای بررسی سیگنال برای %s", symbol)
        evaluate_once(exchange, prev_oi)
        return

    logger.info("شروع اجرای مداوم موتور سیگنال برای %s با فاصله %s ثانیه", symbol, interval)
    while True:
        try:
            prev_oi = evaluate_once(exchange, prev_oi)
        except Exception as exc:
            logger.error("خطا در بررسی سیگنال: %s", exc)
        logger.info("انتظار به مدت %s ثانیه تا بررسی بعدی...", interval)
        time.sleep(interval)


if __name__ == "__main__":
    main()
