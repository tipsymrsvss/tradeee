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


def send_telegram_message(text: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        logger.warning("Telegram token or chat_id is missing; skipping Telegram notification.")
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
            logger.info("Telegram notification sent successfully.")
            return True
        logger.error("Telegram API error %s: %s", resp.status_code, resp.text)
        return False
    except Exception as exc:
        logger.error("Failed to send Telegram notification: %s", exc)
        return False


def format_signal_message(result: dict) -> str:
    return (
        f"🚨 سیگنال جدید فیوچرز ({result['symbol']})\n"
        f"• زمان کندل: {result['timestamp']}\n"
        f"• نوع سیگنال: {result['signal']}\n"
        f"• اعتماد (Confidence): {result['confidence']} (Long: {result['long_conf']} | Short: {result['short_conf']})\n"
        f"• قیمت ورود (Entry): {result['entry']}\n"
        f"• حد ضرر (SL): {result['stop_loss']}\n"
        f"• حد سود ۱ (TP1): {result['tp1']}\n"
        f"• حد سود ۲ (TP2): {result['take_profit']}\n"
        f"• نسبت سود به ضرر (R:R): {result['actual_rr']}\n"
        f"• اندیکاتورها (RSI / ATR / ATR%): {result['rsi']} / {result['atr']} / {result['atr_pct']}%\n"
        f"• حمایت / مقاومت نزدیک: {result['nearest_support']} / {result['nearest_resistance']}\n"
        f"• ریسک دلاری / حجم / مارجین: ${result['risk_amount_usdt']} / ${result['position_size_usdt']} / ${result['margin_required_usdt']}\n"
        f"• فاندینگ / تغییر OI: {result['funding_rate']} / {result['oi_change_pct']}%\n"
        f"• منبع داده: {result['data_source']}\n"
        f"• دلایل: {result['reasons']}"
    )


def format_hold_message(result: dict) -> str:
    return (
        f"📊 گزارش وضعیت بازار ({result['symbol']})\n"
        f"• زمان کندل: {result['timestamp']}\n"
        f"• وضعیت فعلی: {result['signal']}\n"
        f"• قیمت فعلی: {result['entry']}\n"
        f"• امتیاز Long / Short: {result['long_conf']} / {result['short_conf']}\n"
        f"• اندیکاتورها (RSI / ATR / ATR%): {result['rsi']} / {result['atr']} / {result['atr_pct']}%\n"
        f"• سطوح مرجع LONG (SL / TP1 / TP2 / RR): {result['ref_sl_long']} / {result['ref_tp1_long']} / {result['ref_tp2_long']} / {result['ref_rr_long']}\n"
        f"• سطوح مرجع SHORT (SL / TP1 / TP2 / RR): {result['ref_sl_short']} / {result['ref_tp1_short']} / {result['ref_tp2_short']} / {result['ref_rr_short']}\n"
        f"• حمایت / مقاومت نزدیک: {result['nearest_support']} / {result['nearest_resistance']}\n"
        f"• ریسک دلاری / حجم / مارجین: ${result['risk_amount_usdt']} / ${result['position_size_usdt']} / ${result['margin_required_usdt']}\n"
        f"• فاندینگ / تغییر OI: {result['funding_rate']} / {result['oi_change_pct']}%\n"
        f"• منبع داده: {result['data_source']}\n"
        f"• دلایل: {result['reasons']}"
    )


def fetch_kucoin_market_data(exchange: ccxt.Exchange, symbol: str = "BTC/USDT"):
    ohlcv_15m = exchange.fetch_ohlcv(symbol, timeframe="15m", limit=150)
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
        logger.warning("Funding rate fetch warning: %s", exc)

    try:
        oi = exchange.fetch_open_interest(symbol)
        if oi and oi.get("openInterestAmount") is not None:
            oi_value = float(oi["openInterestAmount"])
        elif oi and oi.get("openInterestValue") is not None:
            oi_value = float(oi["openInterestValue"])
    except Exception as exc:
        logger.warning("Open interest fetch warning: %s", exc)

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
    account_balance = float(os.getenv("ACCOUNT_BALANCE", "10.0"))
    risk_pct = float(os.getenv("RISK_PER_TRADE_PCT", "10.0"))
    leverage = float(os.getenv("LEVERAGE", "5.0"))
    min_rr = float(os.getenv("MIN_RR", "1.5"))
    min_conf = float(os.getenv("MIN_CONFIDENCE", "0.65"))

    df_15m, df_1h, funding_rate, oi_value = fetch_kucoin_market_data(exchange, symbol)

    df_15m["ema20"] = df_15m["close"].ewm(span=20, adjust=False).mean()
    df_15m["ema50"] = df_15m["close"].ewm(span=50, adjust=False).mean()
    df_15m["rsi"] = compute_rsi(df_15m["close"], 14)
    df_15m["atr"] = compute_atr(df_15m, 14)

    df_1h["ema50"] = df_1h["close"].ewm(span=50, adjust=False).mean()

    last_15m = df_15m.iloc[-1]
    last_1h = df_1h.iloc[-1]

    entry = float(last_15m["close"])
    atr = float(last_15m["atr"])
    rsi = float(last_15m["rsi"])
    ema20 = float(last_15m["ema20"])
    ema50 = float(last_15m["ema50"])
    htf_bullish = bool(last_1h["close"] > last_1h["ema50"])

    atr_pct = (atr / entry * 100.0) if entry > 0 else 0.0
    regime = "HIGH_VOLATILITY" if atr_pct >= 1.2 else "NORMAL"

    oi_change_pct = 0.0
    if prev_oi and prev_oi > 0 and oi_value is not None:
        oi_change_pct = round(((oi_value - prev_oi) / prev_oi) * 100.0, 2)

    nearest_support = float(df_15m["low"].tail(40).min())
    nearest_resistance = float(df_15m["high"].tail(40).max())

    long_score = 0.0
    short_score = 0.0
    reasons = [f"Regime={regime}", f"HTF={'BULLISH' if htf_bullish else 'BEARISH'}"]

    if entry > ema20 > ema50:
        long_score += 0.25
        reasons.append("Local uptrend")
    elif entry < ema20 < ema50:
        short_score += 0.25
        reasons.append("Local downtrend")

    if htf_bullish:
        long_score += 0.20
        reasons.append("HTF bullish")
    else:
        short_score += 0.20
        reasons.append("HTF bearish")

    if 40 <= rsi <= 58 and htf_bullish:
        long_score += 0.14
        reasons.append("Bullish RSI pullback zone")
    elif 42 <= rsi <= 60 and not htf_bullish:
        short_score += 0.14
        reasons.append("Bearish RSI pullback zone")

    if oi_change_pct > 0:
        if entry >= ema20:
            long_score += 0.10
        else:
            short_score += 0.10
        reasons.append(f"OI rising ({oi_change_pct}%)")

    sl_dist = max(atr * 1.5, entry * 0.004)
    ref_sl_long = round(entry - sl_dist, 4)
    ref_tp1_long = round(entry + sl_dist * 1.2, 4)
    ref_tp2_long = round(min(entry + sl_dist * 2.2, nearest_resistance * 0.999), 4)
    ref_rr_long = round(max(0.0, (ref_tp2_long - entry) / max(entry - ref_sl_long, 1e-6)), 2)

    ref_sl_short = round(entry + sl_dist, 4)
    ref_tp1_short = round(entry - sl_dist * 1.2, 4)
    ref_tp2_short = round(max(entry - sl_dist * 2.2, nearest_support * 1.001), 4)
    ref_rr_short = round(max(0.0, (entry - ref_tp2_short) / max(ref_sl_short - entry, 1e-6)), 2)

    if ref_tp2_long >= nearest_resistance * 0.999:
        reasons.append("Long TP2 capped below nearest resistance")
    if ref_tp2_short <= nearest_support * 1.001:
        reasons.append("Short TP2 capped above nearest support")

    signal = "HOLD"
    confidence = round(max(long_score, short_score), 2)
    stop_loss = None
    tp1 = None
    take_profit = None
    actual_rr = None

    if long_score >= min_conf and long_score > short_score and ref_rr_long >= min_rr:
        signal = "LONG"
        confidence = round(long_score, 2)
        stop_loss = ref_sl_long
        tp1 = ref_tp1_long
        take_profit = ref_tp2_long
        actual_rr = ref_rr_long
    elif short_score >= min_conf and short_score > long_score and ref_rr_short >= min_rr:
        signal = "SHORT"
        confidence = round(short_score, 2)
        stop_loss = ref_sl_short
        tp1 = ref_tp1_short
        take_profit = ref_tp2_short
        actual_rr = ref_rr_short

    risk_amount = round(account_balance * (risk_pct / 100.0), 2)
    sl_ratio = max(sl_dist / entry, 0.002) if entry > 0 else 0.01
    position_size = round(risk_amount / sl_ratio, 2)
    margin_required = round(position_size / max(leverage, 1.0), 2)

    result = {
        "timestamp": str(last_15m["timestamp"]),
        "symbol": symbol,
        "signal": signal,
        "confidence": confidence,
        "long_conf": round(long_score, 2),
        "short_conf": round(short_score, 2),
        "actual_rr": actual_rr,
        "entry": round(entry, 4),
        "rsi": round(rsi, 2),
        "atr": round(atr, 4),
        "atr_pct": round(atr_pct, 2),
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
        "risk_amount_usdt": risk_amount,
        "position_size_usdt": position_size,
        "margin_required_usdt": margin_required,
        "reasons": " | ".join(reasons),
        "data_source": "kucoin",
    }

    logger.info("=== Futures Signal Evaluation ===")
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
        logger.info("Running single signal evaluation for %s (mode=once).", symbol)
        evaluate_once(exchange, prev_oi)
        return

    logger.info("Starting continuous signal engine for %s (interval=%ss).", symbol, interval)
    while True:
        try:
            prev_oi = evaluate_once(exchange, prev_oi)
        except Exception as exc:
            logger.error("Evaluation error: %s", exc)
        logger.info("Sleeping %ss until next market check...", interval)
        time.sleep(interval)


if __name__ == "__main__":
    main()
