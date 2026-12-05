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
logger = logging.getLogger("موتور_سیگنال")


def فارسی_ساز_نماد(نماد: str) -> str:
    تبدیل‌ها = {
        "BTC/USDT": "بیت‌کوین / تتر",
        "ETH/USDT": "اتریوم / تتر",
        "SOL/USDT": "سولانا / تتر",
    }
    return تبدیل‌ها.get(نماد.strip().upper(), نماد)


def send_telegram_message(text: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        logger.warning("توکن یا شناسه چت تلگرام تنظیم نشده است؛ ارسال پیام انجام نشد.")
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
        logger.error("خطای سامانه تلگرام %s: %s", resp.status_code, resp.text)
        return False
    except Exception as exc:
        logger.error("خطا در ارسال پیام تلگرام: %s", exc)
        return False


def format_signal_message(result: dict) -> str:
    return (
        f"🚨 سیگنال معاملاتی جدید ({result['نماد_فارسی']})\n"
        f"• زمان کندل: {result['زمان_کندل']}\n"
        f"• نوع سیگنال: {result['وضعیت_فارسی']}\n"
        f"• سطح اطمینان: {result['اطمینان']} (خرید/لانگ: {result['امتیاز_لانگ']} | فروش/شورت: {result['امتیاز_شورت']})\n"
        f"• قیمت ورود: {result['نقطه_ورود']}\n"
        f"• حد ضرر: {result['حد_ضرر']}\n"
        f"• حد سود اول: {result['حد_سود_اول']}\n"
        f"• حد سود دوم: {result['حد_سود_دوم']}\n"
        f"• نسبت سود به ضرر: {result['نسبت_سود_به_ضرر']}\n"
        f"• شاخص قدرت نسبی / درصد نوسان: {result['شاخص_قدرت_نسبی']} / {result['درصد_نوسان']}%\n"
        f"• نسبت حجم معاملات: {result['نسبت_حجم']}\n"
        f"• حمایت / مقاومت نزدیک: {result['حمایت_نزدیک']} / {result['مقاومت_نزدیک']}\n"
        f"• دلایل و فیلترها: {result['دلایل']}"
    )


def format_hold_message(result: dict) -> str:
    return (
        f"📊 گزارش بررسی بازار ({result['نماد_فارسی']})\n"
        f"• زمان کندل: {result['زمان_کندل']}\n"
        f"• وضعیت فعلی: {result['وضعیت_فارسی']}\n"
        f"• قیمت فعلی: {result['نقطه_ورود']}\n"
        f"• امتیاز خرید/لانگ و فروش/شورت: {result['امتیاز_لانگ']} / {result['امتیاز_شورت']}\n"
        f"• شاخص قدرت نسبی / درصد نوسان: {result['شاخص_قدرت_نسبی']} / {result['درصد_نوسان']}%\n"
        f"• نسبت حجم معاملات: {result['نسبت_حجم']}\n"
        f"• سطوح مرجع خرید/لانگ (حد ضرر / سود ۱ / سود ۲ / نسبت): {result['مرجع_ضرر_لانگ']} / {result['مرجع_سود۱_لانگ']} / {result['مرجع_سود۲_لانگ']} / {result['مرجع_نسبت_لانگ']}\n"
        f"• سطوح مرجع فروش/شورت (حد ضرر / سود ۱ / سود ۲ / نسبت): {result['مرجع_ضرر_شورت']} / {result['مرجع_سود۱_شورت']} / {result['مرجع_سود۲_شورت']} / {result['مرجع_نسبت_شورت']}\n"
        f"• حمایت / مقاومت نزدیک: {result['حمایت_نزدیک']} / {result['مقاومت_نزدیک']}\n"
        f"• نرخ فاندینگ / تغییر پوزیشن‌های باز: {result['نرخ_فاندینگ']} / {result['تغییر_پوزیشن_باز']}%\n"
        f"• دلایل و فیلترها: {result['دلایل']}"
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
        logger.warning("هشدار در دریافت نرخ فاندینگ: %s", exc)

    try:
        oi = exchange.fetch_open_interest(symbol)
        if oi and oi.get("openInterestAmount") is not None:
            oi_value = float(oi["openInterestAmount"])
        elif oi and oi.get("openInterestValue") is not None:
            oi_value = float(oi["openInterestValue"])
    except Exception as exc:
        logger.warning("هشدار در دریافت حجم قراردادهای باز: %s", exc)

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
    نماد_فارسی = فارسی_ساز_نماد(symbol)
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
    ema20
