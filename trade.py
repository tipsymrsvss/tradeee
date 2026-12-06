"""
Crypto signal engine — signal generation, backtest simulation, and paper-trade
simulation only. Does NOT place exchange orders.

Install:
    pip install ccxt pandas numpy requests

Important:
- Backtest and paper-trade before relying on signals.
- Exchange OHLCV cannot reveal intrabar price order. If SL and TP are both touched
  in one candle, this engine assumes the adverse SL happened first.
- Fees/slippage are configurable percentages of notional per side.
"""

import csv
import json
import logging
import math
import os
import tempfile
import time
from datetime import timedelta
from typing import Any

import ccxt
import numpy as np
import pandas as pd
import requests

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("signal_engine")

STATE_FILE = os.getenv("STATE_FILE", ".signal_state.json").strip()
SIGNALS_CSV = os.getenv("SIGNALS_CSV", "signals_history.csv").strip()
TRADES_CSV = os.getenv("TRADES_CSV", "trades_history.csv").strip()
COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]
TELEGRAM_MAX_LEN = 4000

SIGNAL_FIELDS = [
    "timestamp",
    "symbol",
    "signal",
    "regime",
    "confidence",
    "long_conf",
    "short_conf",
    "entry",
    "stop_loss",
    "tp1",
    "take_profit",
    "sl_pct",
    "net_rr_after_fee",
    "position_usdt",
    "risk_usdt",
    "rsi",
    "atr_pct",
    "vol_ratio",
    "funding_rate",
    "oi_change_pct",
    "reasons",
]

TRADE_FIELDS = [
    "symbol",
    "signal",
    "entry_timestamp",
    "exit_timestamp",
    "entry",
    "exit",
    "result",
    "gross_pnl_usdt",
    "fees_usdt",
    "net_pnl_usdt",
    "net_pnl_pct_account",
    "tp1_hit",
]


def env_float(name: str, default: float, minimum: float | None = None) -> float:
    raw_val = os.getenv(name)
    if raw_val is None or str(raw_val).strip() == "":
        value = float(default)
    else:
        try:
            value = float(raw_val)
        except (TypeError, ValueError):
            logger.warning("مقدار نامعتبر برای %s؛ مقدار پیش‌فرض %s استفاده شد.", name, default)
            value = float(default)
    if not math.isfinite(value):
        raise ValueError(f"{name} باید عدد معتبر باشد.")
    return max(value, minimum) if minimum is not None else value


def env_int(name: str, default: int, minimum: int | None = None) -> int:
    raw_val = os.getenv(name)
    if raw_val is None or str(raw_val).strip() == "":
        value = int(default)
    else:
        try:
            value = int(float(raw_val))
        except (TypeError, ValueError):
            logger.warning("مقدار نامعتبر برای %s؛ مقدار پیش‌فرض %s استفاده شد.", name, default)
            value = int(default)
    return max(value, minimum) if minimum is not None else value


def env_bool(name: str, default: bool = False) -> bool:
    raw_val = os.getenv(name)
    if raw_val is None or str(raw_val).strip() == "":
        return bool(default)
    return str(raw_val).strip().lower() in {"1", "true", "yes", "on"}


def utc_now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")


def get_symbol_fa(symbol: str) -> str:
    clean = symbol.strip().upper().split(":")[0]
    return {
        "BTC/USDT": "بیت کوین / تتر",
        "ETH/USDT": "اتریوم / تتر",
        "SOL/USDT": "سولانا / تتر",
    }.get(clean, symbol)


def load_state(path: str = STATE_FILE) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        logger.exception("خواندن فایل وضعیت ناموفق بود؛ وضعیت خالی بارگذاری شد.")
        return {}


def save_state(state: dict, path: str = STATE_FILE) -> None:
    """Atomic save: the previous state file survives an interrupted write."""
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(prefix=".state_", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)
    except Exception:
        logger.exception("ذخیره فایل وضعیت ناموفق بود.")
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        raise


def append_csv(path: str, fields: list[str], row: dict) -> None:
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    exists = os.path.exists(path) and os.path.getsize(path) > 0
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def _split_telegram_text(text: str, max_len: int = TELEGRAM_MAX_LEN) -> list[str]:
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0
    for line in text.splitlines():
        line_len = len(line) + (1 if current_lines else 0)
        if current_len + line_len > max_len and current_lines:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += line_len
    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks


def send_telegram_message(message: str, retries: int = 3) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        logger.warning("تنظیمات تلگرام کامل نیست؛ پیام ارسال نشد.")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    parts = _split_telegram_text(message)
    all_ok = True

    for part in parts:
        part_ok = False
        payload = {"chat_id": chat_id, "text": part, "disable_web_page_preview": True}
        for attempt in range(1, max(1, retries) + 1):
            try:
                response = requests.post(url, json=payload, timeout=20)
                response.raise_for_status()
                body = response.json()
                if body.get("ok"):
                    part_ok = True
                    break
                logger.warning("پاسخ تلگرام ناموفق بود: %s", body)
            except Exception as exc:
                logger.warning("ارسال تلگرام (%s/%s): %s", attempt, retries, exc)
            if attempt < retries:
                time.sleep(attempt * 2)
        if not part_ok:
            all_ok = False
    return all_ok


def _pct_diff(target: float | None, entry: float | None) -> str:
    if target is None or entry is None or entry <= 0:
        return "—"
    pct = (target - entry) / entry * 100.0
    return f"{pct:+.2f}%"


def format_signal_message(r: dict, active_trades_count: int = 0, open_risk: float = 0.0) -> str:
    entry = r.get("entry")
    sl = r.get("stop_loss")
    tp1 = r.get("tp1")
    tp2 = r.get("take_profit")
    direction_icon = "🟢" if r.get("signal") == "LONG" else "🔴"

    return (
        f"{direction_icon} سیگنال جدید ({r['symbol_fa']} | {r['symbol']})\n"
        f"• زمان کندل: {r['timestamp']}\n"
        f"• جهت: {r['signal_fa']} | رژیم بازار: {r['regime_fa']}\n"
        f"• امتیاز: {r['confidence']} (لانگ {r['long_conf']} / شورت {r['short_conf']})\n"
        f"• ورود: {entry}\n"
        f"• حد ضرر: {sl} ({_pct_diff(sl, entry)})\n"
        f"• تارگت ۱: {tp1} ({_pct_diff(tp1, entry)})\n"
        f"• تارگت ۲: {tp2} ({_pct_diff(tp2, entry)})\n"
        f"• نسبت خالص TP1 به ریسک: {r['net_rr_after_fee']}\n"
        f"• حجم اسمی: ${r['position_usdt']} | ریسک برنامه‌ریزی‌شده: ${r['risk_usdt']}\n"
        f"• اندیکاتورها: RSI {r['rsi']} | ATR {r['atr_pct']}% | حجم نسبی {r['vol_ratio']}\n"
        f"• مشتقات: Funding {r['funding_rate']} | تغییر OI {r['oi_change_pct']}%\n"
        f"• ساختار: حمایت {r['nearest_support']} | مقاومت {r['nearest_resistance']}\n"
        f"• معاملات فعال: {active_trades_count} | ریسک باز کل: {open_risk:.2f}%\n"
        f"• قانون مدیریت: پس از TP1، حد ضرر بخش باقی‌مانده به نقطه ورود منتقل می‌شود.\n"
        f"• دلایل: {r['reasons']}\n"
        f"⚠️ امتیاز سیگنال احتمال آماری برد نیست؛ قبل از معامله بررسی شود."
    )


def format_heartbeat_message(
    items: list[dict],
    risk_status: str,
    active_trades_count: int = 0,
    open_risk: float = 0.0,
    closed_events: list[str] | None = None,
) -> str:
    lines = [
        "🩺 گزارش دوره‌ای بازار (بدون سیگنال جدید)",
        f"• وضعیت ریسک: {risk_status}",
        f"• پوزیشن‌های شبیه‌سازی‌شده باز: {active_trades_count} (ریسک باز: {open_risk:.2f}%)",
    ]
    if closed_events:
        lines.append("• تسویه در این چرخه:")
        for ev in closed_events:
            lines.append(f"   - {ev}")
    for x in items:
        lines.append(
            f"• {x['symbol_fa']} [{x['regime_fa']}]: قیمت {x['entry']} | "
            f"L/S {x['long_conf']}/{x['short_conf']} | "
            f"RSI {x['rsi']} | حجم {x['vol_ratio']}"
        )
    return "\n".join(lines)


def format_fallback_run_message(
    symbols: list[str],
    risk_status: str,
    active_trades_count: int,
    open_risk: float,
    notes: list[str],
    closed_events: list[str] | None = None,
) -> str:
    lines = [
        "ℹ️ گزارش وضعیت اجرا (بدون خلاصه کامل بازار)",
        f"• نمادهای درخواستی: {', '.join(symbols)}",
        f"• وضعیت ریسک: {risk_status}",
        f"• پوزیشن‌های شبیه‌سازی‌شده باز: {active_trades_count} (ریسک باز: {open_risk:.2f}%)",
    ]
    if closed_events:
        lines.append("• تسویه در این چرخه:")
        for ev in closed_events:
            lines.append(f"   - {ev}")
    if notes:
        lines.append("• جزئیات اجرا:")
        for note in notes:
            lines.append(f"   - {note}")
    return "\n".join(lines)


def build_exchange() -> ccxt.Exchange:
    market_type = os.getenv("MARKET_TYPE", "swap").strip().lower()
    params: dict[str, Any] = {"enableRateLimit": True, "timeout": 20000}
    if market_type in {"swap", "future", "futures"} and hasattr(ccxt, "kucoinfutures"):
        return ccxt.kucoinfutures(params)
    params["options"] = {"defaultType": market_type}
    return ccxt.kucoin(params)


def resolve_symbol(exchange: ccxt.Exchange, raw: str) -> str:
    raw = raw.strip()
    if raw in exchange.markets:
        return raw
    candidates = [raw, raw.replace("-", "/")]
    if ":" not in raw:
        candidates += [f"{raw}:USDT", f"{raw.replace('-', '/')}:USDT"]
    for candidate in candidates:
        if candidate in exchange.markets:
            return candidate
    raise ValueError(f"نماد {raw} در بازار صرافی پیدا نشد.")


def _ohlcv_frame(rows: list, symbol: str, timeframe: str) -> pd.DataFrame:
    if not rows:
        raise ValueError(f"داده {timeframe} برای {symbol} خالی است.")
    df = pd.DataFrame(rows, columns=COLUMNS)
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True, errors="coerce")
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=COLUMNS).sort_values("timestamp")
    df = df.drop_duplicates("timestamp", keep="last").reset_index(drop=True)
    valid = (
        (df["open"] > 0)
        & (df["high"] > 0)
        & (df["low"] > 0)
        & (df["close"] > 0)
        & (df["volume"] >= 0)
        & (df["high"] >= df[["open", "close", "low"]].max(axis=1))
        & (df["low"] <= df[["open", "close", "high"]].min(axis=1))
    )
    df = df.loc[valid].reset_index(drop=True)
    if df.empty:
        raise ValueError(f"تمام کندل‌های {timeframe} برای {symbol} نامعتبرند.")
    return df


def fetch_market_data(exchange: ccxt.Exchange, symbol: str):
    limit15 = env_int("OHLCV_LIMIT_15M", 200, 198)
    limit1h = env_int("OHLCV_LIMIT_1H", 200, 198)
    retries = env_int("FETCH_RETRIES", 3, 1)
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            rows15 = exchange.fetch_ohlcv(symbol, timeframe="15m", limit=limit15)
            rows1h = exchange.fetch_ohlcv(symbol, timeframe="1h", limit=limit1h)
            df15 = _ohlcv_frame(rows15, symbol, "15m")
            df1h = _ohlcv_frame(rows1h, symbol, "1h")
            break
        except Exception as exc:
            last_error = exc
            logger.warning("دریافت کندل %s، تلاش %s/%s: %s", symbol, attempt, retries, exc)
            if attempt < retries:
                time.sleep(attempt * 2)
            else:
                raise last_error

    funding_rate, oi_value = 0.0, None
    try:
        funding = exchange.fetch_funding_rate(symbol)
        if funding and funding.get("fundingRate") is not None:
            funding_rate = float(funding["fundingRate"])
            if not math.isfinite(funding_rate):
                funding_rate = 0.0
    except Exception as exc:
        logger.info("Funding در دسترس نیست (%s): %s", symbol, exc)

    try:
        oi = exchange.fetch_open_interest(symbol)
        if oi:
            raw_oi = oi.get("openInterestAmount")
            if raw_oi is None:
                raw_oi = oi.get("openInterestValue")
            if raw_oi is not None:
                val = float(raw_oi)
                if math.isfinite(val) and val > 0:
                    oi_value = val
    except Exception as exc:
        logger.info("Open interest در دسترس نیست (%s): %s", symbol, exc)

    return df15, df1h, funding_rate, oi_value


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=min(period, len(series))).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=min(period, len(series))).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss > 0), 0)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss == 0), 50)
    return rsi


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False, min_periods=min(period, len(df))).mean()


def compute_macd(series: pd.Series):
    n = max(1, len(series))
    fast = series.ewm(span=12, adjust=False, min_periods=min(12, n)).mean()
    slow = series.ewm(span=26, adjust=False, min_periods=min(26, n)).mean()
    line = fast - slow
    signal = line.ewm(span=9, adjust=False, min_periods=min(9, n)).mean()
    return line, signal, line - signal


def prepare_indicators(df15: pd.DataFrame, df1h: pd.DataFrame):
    a, b = df15.copy(), df1h.copy()
    n15 = max(1, len(a))
    n1h = max(1, len(b))
    for span in (20, 50, 200):
        a[f"ema{span}"] = a["close"].ewm(span=span, adjust=False, min_periods=min(span, n15)).mean()
    a["rsi"] = compute_rsi(a["close"])
    a["atr"] = compute_atr(a)
    a["vol_sma20"] = a["volume"].rolling(20, min_periods=1).mean()
    macd, signal, hist = compute_macd(a["close"])
    a["macd_hist"] = hist
    a["macd_above_sig"] = macd > signal

    for span in (50, 200):
        b[f"ema{span}"] = b["close"].ewm(span=span, adjust=False, min_periods=min(span, n1h)).mean()
    return a, b


def side_fee_pct() -> float:
    raw_side = os.getenv("SIDE_FEE_SLIPPAGE_PCT")
    if raw_side is not None and str(raw_side).strip() != "":
        return env_float("SIDE_FEE_SLIPPAGE_PCT", 0.06, 0.0)
    return env_float("FEE_SLIPPAGE_PCT", 0.12, 0.0) / 2.0


def _closed_candles(df: pd.DataFrame, timeframe_minutes: int, now: pd.Timestamp | None = None) -> pd.DataFrame:
    now = now or utc_now()
    close_times = df["timestamp"] + pd.Timedelta(minutes=timeframe_minutes)
    return df.loc[close_times <= now].copy().reset_index(drop=True)


def detect_market_regime(ema20: float, ema50: float, atr_pct: float) -> tuple[str, str]:
    spread = abs(ema20 - ema50) / max(abs(ema50), 1e-12) * 100
    if spread >= env_float("TREND_EMA_SPREAD_PCT", 0.35, 0) and atr_pct >= 0.25:
        return "TREND", "رونددار"
    return "RANGE", "رنج / نوسانی"


def calculate_position_size(
    entry: float, sl_distance: float, balance: float, risk_pct: float, per_side_fee_pct: float
) -> tuple[float, float]:
    risk_cash = balance * risk_pct / 100.0
    stop_fraction = sl_distance / entry
    fee_fraction_roundtrip = 2 * per_side_fee_pct / 100.0
    notional = risk_cash / max(stop_fraction + fee_fraction_roundtrip, 1e-9)
    return notional, risk_cash


def open_risk_pct(state: dict) -> float:
    """برآورد درصد ریسک باز معاملات فعال و در انتظار بررسی."""
    risk_pct = max(0.0, env_float("RISK_PER_TRADE_PCT", 1.0, 0.0))
    total = 0.0
    for trade in state.get("active_trades", []):
        if not isinstance(trade, dict):
            continue
        try:
            weight = max(0.0, float(trade.get("remaining_weight", 1.0)))
            if bool(trade.get("history_gap", False)):
                total += risk_pct * weight
            elif bool(trade.get("tp1_hit", False)):
                total += risk_pct * weight * 0.25
            else:
                total += risk_pct * weight
        except (TypeError, ValueError):
            continue
    return round(total, 4)


def evaluate_row(
    symbol: str,
    df15: pd.DataFrame,
    df1h: pd.DataFrame,
    pos: int,
    funding_rate: float = 0.0,
    oi_change_pct: float = 0.0,
    trading_halted: bool = False,
    in_cooldown: bool = False,
    risk_capacity_ok: bool = True,
) -> dict:
    if pos < 1 or pos >= len(df15):
        raise ValueError("اندیس کندل ۱۵ دقیقه معتبر نیست.")
    candle, prev = df15.iloc[pos], df15.iloc[pos - 1]
    ts = pd.Timestamp(candle["timestamp"])
    decision_close = ts + pd.Timedelta(minutes=15)

    htf = _closed_candles(df1h, 60, decision_close)
    if htf.empty:
        htf = df1h.copy()
    if htf.empty:
        raise ValueError(f"داده یک‌ساعته برای {symbol} موجود نیست.")
    h = htf.iloc[-1]

    required = ["ema20", "ema50", "rsi", "atr", "vol_sma20"]
    if any(pd.isna(candle[x]) for x in required):
        raise ValueError("داده اندیکاتورها هنوز warm-up نشده است.")
    if candle["vol_sma20"] <= 0 or candle["close"] <= 0 or candle["atr"] <= 0:
        raise ValueError("قیمت، ATR یا میانگین حجم نامعتبر است.")

    entry = float(candle["close"])
    atr = float(candle["atr"])
    rsi = float(candle["rsi"])
    ema20 = float(candle["ema20"])
    ema50 = float(candle["ema50"])
    ema200 = float(candle["ema200"]) if "ema200" in candle and pd.notna(candle["ema200"]) else ema50
    vol_ratio = float(candle["volume"] / candle["vol_sma20"])
    macd_now = float(candle["macd_hist"]) if "macd_hist" in candle and pd.notna(candle["macd_hist"]) else 0.0
    macd_prev = float(prev["macd_hist"]) if "macd_hist" in prev and pd.notna(prev["macd_hist"]) else macd_now
    macd_bull = (
        bool(candle["macd_above_sig"])
        if "macd_above_sig" in candle and pd.notna(candle["macd_above_sig"])
        else (macd_now >= 0)
    )

    h_close = float(h["close"])
    h_ema50 = float(h["ema50"]) if "ema50" in h and pd.notna(h["ema50"]) else ema50
    h_ema200 = float(h["ema200"]) if "ema200" in h and pd.notna(h["ema200"]) else ema200
    htf_bull = h_close > h_ema50
    htf_ema200_bull = h_close > h_ema200

    atr_pct = atr / entry * 100
    stretch = abs(entry - ema20) / atr
    regime, regime_fa = detect_market_regime(ema20, ema50, atr_pct)

    window = df15.iloc[max(0, pos - 40) : pos]
    if window.empty:
        raise ValueError("برای محاسبه حمایت و مقاومت داده کافی نیست.")
    support, resistance = float(window["low"].min()), float(window["high"].max())

    long_score = short_score = 0.0
    reasons = [
        f"رژیم: {regime_fa}",
        f"روند ۱ساعته: {'صعودی' if htf_bull else 'نزولی'}",
        f"ATR: {atr_pct:.2f}%",
        f"حجم نسبی: {vol_ratio:.2f}",
    ]

    if entry > ema20 > ema50:
        long_score += 0.25
        reasons.append("چیدمان صعودی EMA در ۱۵ دقیقه")
    elif entry < ema20 < ema50:
        short_score += 0.25
        reasons.append("چیدمان نزولی EMA در ۱۵ دقیقه")
    elif entry > ema50:
        long_score += 0.12
    elif entry < ema50:
        short_score += 0.12

    if htf_bull:
        long_score += 0.20
        short_score -= 0.20
        if entry > ema200 and htf_ema200_bull:
            long_score += 0.05
    else:
        short_score += 0.20
        long_score -= 0.20
        if entry < ema200 and not htf_ema200_bull:
            short_score += 0.05

    op, high, low = map(float, (candle["open"], candle["high"], candle["low"]))
    candle_range = max(high - low, 1e-12)
    body_ratio = abs(entry - op) / candle_range
    upper_wick = (high - max(op, entry)) / candle_range
    lower_wick = (min(op, entry) - low) / candle_range
    bull_candle, bear_candle = entry > op, entry < op
    prev_bull = float(prev["close"]) > float(prev["open"])
    prev_bear = float(prev["close"]) < float(prev["open"])

    rsi_long_max = env_float("RSI_LONG_MAX", 68.0, 50.0)
    rsi_short_min = env_float("RSI_SHORT_MIN", 32.0, 10.0)

    if 35 <= rsi <= rsi_long_max and (bull_candle or (prev_bull and entry >= ema20)):
        long_score += 0.15
        if body_ratio >= 0.45 and bull_candle and upper_wick <= 0.35:
            long_score += 0.05
        reasons.append("مومنتوم صعودی")
    elif rsi > rsi_long_max:
        long_score -= 0.15

    if rsi_short_min <= rsi <= 65 and (bear_candle or (prev_bear and entry <= ema20)):
        short_score += 0.15
        if body_ratio >= 0.45 and bear_candle and lower_wick <= 0.35:
            short_score += 0.05
        reasons.append("مومنتوم نزولی")
    elif rsi < rsi_short_min:
        short_score -= 0.15

    dist_res, dist_sup = (resistance - entry) / atr, (entry - support) / atr
    if entry > resistance and bull_candle and vol_ratio >= 0.9:
        long_score += 0.08
        reasons.append("شکست مقاومت")
    elif (0 <= dist_res < 0.8) or upper_wick > 0.45:
        long_score -= 0.12
        reasons.append("مقاومت نزدیک/سایه بالایی")

    if entry < support and bear_candle and vol_ratio >= 0.9:
        short_score += 0.08
        reasons.append("شکست حمایت")
    elif (0 <= dist_sup < 0.8) or lower_wick > 0.45:
        short_score -= 0.12
        reasons.append("حمایت نزدیک/سایه پایینی")

    if macd_bull and macd_now >= macd_prev:
        long_score += 0.15
    elif not macd_bull and macd_now <= macd_prev:
        short_score += 0.15

    min_vol = env_float("MIN_VOL_RATIO", 0.75, 0)
    if vol_ratio >= min_vol:
        if entry >= ema20 and (bull_candle or htf_bull):
            long_score += 0.15
        elif entry <= ema20 and (bear_candle or not htf_bull):
            short_score += 0.15
    else:
        reasons.append("حجم پایین")

    oi_min_chg = env_float("OI_MIN_CHANGE_PCT", 0.5, 0)
    if oi_change_pct > oi_min_chg and entry > ema20:
        long_score += 0.05
        reasons.append(f"افزایش OI همراه با قیمت بالای EMA20 ({oi_change_pct:.2f}%)")
    elif oi_change_pct > oi_min_chg and entry < ema20:
        short_score += 0.05
        reasons.append(f"افزایش OI همراه با قیمت زیر EMA20 ({oi_change_pct:.2f}%)")

    if stretch > env_float("MAX_EMA20_STRETCH_ATR", 1.9, 0):
        if entry > ema20:
            long_score -= 0.15
        else:
            short_score -= 0.15
        reasons.append("فاصله زیاد از EMA20")

    max_funding = env_float("MAX_FUNDING_ABS", 0.001, 0)
    if funding_rate > max_funding:
        long_score -= 0.10
        reasons.append("فاندینگ مثبت بالا؛ احتیاط لانگ")
    elif funding_rate < -max_funding:
        short_score -= 0.10
        reasons.append("فاندینگ منفی شدید؛ احتیاط شورت")

    if regime == "RANGE":
        penalty = env_float("RANGE_CONF_PENALTY", 0.12, 0)
        long_score -= penalty
        short_score -= penalty
        reasons.append("جریمه بازار رنج")

    long_score = round(float(np.clip(long_score, 0.0, 1.0)), 2)
    short_score = round(float(np.clip(short_score, 0.0, 1.0)), 2)
    confidence = max(long_score, short_score)

    max_atr = env_float("MAX_ATR_PCT", 3.5, 0)
    blocked_range = env_bool("BLOCK_RANGE_SIGNALS", False) and regime == "RANGE"
    blocked = atr_pct > max_atr or blocked_range or trading_halted or in_cooldown or (not risk_capacity_ok)
    if atr_pct > max_atr:
        reasons.append("نوسان بیش از حد مجاز")
    if blocked_range:
        reasons.append("سیگنال در بازار رنج مسدود است")
    if trading_halted:
        reasons.append("توقف به دلیل محدودیت ریسک روزانه")
    if in_cooldown:
        reasons.append("دوره انتظار پس از سیگنال قبلی")
    if not risk_capacity_ok:
        reasons.append("توقف به دلیل سقف ریسک معاملات باز")

    min_sl_pct = env_float("MIN_SL_PCT", 0.40, 0)
    max_sl_pct = env_float("MAX_SL_PCT", 2.8, min_sl_pct)
    sl_mult = env_float("SL_ATR_MULT", 1.30, 0.1)
    tp1_mult = env_float("TP1_SL_MULT", 1.45, 0.2)
    tp2_mult = env_float("TP2_SL_MULT", 2.35, tp1_mult)

    sl_distance = min(max(atr * sl_mult, entry * min_sl_pct / 100), entry * max_sl_pct / 100)
    sl_pct = sl_distance / entry * 100

    balance = env_float("ACCOUNT_BALANCE_USDT", 1000, 0.01)
    risk_pct = env_float("RISK_PER_TRADE_PCT", 1.0, 0.01)
    per_side_fee = side_fee_pct()
    position, risk_cash = calculate_position_size(entry, sl_distance, balance, risk_pct, per_side_fee)

    long_sl, long_tp1 = entry - sl_distance, entry + sl_distance * tp1_mult
    short_sl, short_tp1 = entry + sl_distance, entry - sl_distance * tp1_mult
    long_tp2, short_tp2 = entry + sl_distance * tp2_mult, entry - sl_distance * tp2_mult

    min_tp_gap = sl_distance * env_float("MIN_TP2_GAP_R", 0.15, 0.01)
    if resistance > long_tp1:
        candidate = min(long_tp2, resistance * 0.999)
        if candidate >= long_tp1 + min_tp_gap:
            long_tp2 = candidate
    if support < short_tp1:
        candidate = max(short_tp2, support * 1.001)
        if candidate <= short_tp1 - min_tp_gap:
            short_tp2 = candidate

    fee_pct_price = 2 * per_side_fee
    net_rr_long = ((sl_distance * tp1_mult / entry * 100) - fee_pct_price) / max(sl_pct + fee_pct_price, 1e-9)
    net_rr_short = net_rr_long

    min_rr = env_float("MIN_RR", 1.30, 0)
    min_conf = env_float("MIN_CONFIDENCE", 0.60, 0)
    require_htf = env_bool("REQUIRE_HTF_ALIGNMENT", True)

    signal, signal_fa, stop, tp1, tp2, net_rr = "HOLD", "انتظار", None, None, None, None
    if not blocked:
        if (
            long_score >= min_conf
            and long_score > short_score
            and (not require_htf or htf_bull)
            and rsi <= 70
            and net_rr_long >= min_rr
            and long_tp2 > long_tp1
        ):
            signal, signal_fa = "LONG", "خرید / لانگ"
            stop, tp1, tp2, net_rr = long_sl, long_tp1, long_tp2, net_rr_long
        elif (
            short_score >= min_conf
            and short_score > long_score
            and (not require_htf or not htf_bull)
            and rsi >= 30
            and net_rr_short >= min_rr
            and short_tp2 < short_tp1
        ):
            signal, signal_fa = "SHORT", "فروش / شورت"
            stop, tp1, tp2, net_rr = short_sl, short_tp1, short_tp2, net_rr_short

    return {
        "timestamp": ts.isoformat(),
        "symbol": symbol,
        "symbol_fa": get_symbol_fa(symbol),
        "signal": signal,
        "signal_fa": signal_fa,
        "regime": regime,
        "regime_fa": regime_fa,
        "confidence": round(confidence, 2),
        "long_conf": long_score,
        "short_conf": short_score,
        "net_rr_after_fee": round(net_rr, 2) if net_rr is not None else None,
        "sl_pct": round(sl_pct, 3),
        "position_usdt": round(position, 2),
        "risk_usdt": round(risk_cash, 2),
        "entry": round(entry, 8),
        "rsi": round(rsi, 2),
        "atr": round(atr, 8),
        "atr_pct": round(atr_pct, 3),
        "vol_ratio": round(vol_ratio, 2),
        "stop_loss": round(stop, 8) if stop else None,
        "tp1": round(tp1, 8) if tp1 else None,
        "take_profit": round(tp2, 8) if tp2 else None,
        "nearest_support": round(support, 8),
        "nearest_resistance": round(resistance, 8),
        "funding_rate": funding_rate,
        "oi_change_pct": round(oi_change_pct, 3),
        "reasons": " | ".join(reasons),
    }


def _fee_usdt(notional: float, weight: float, per_side_fee_pct: float) -> float:
    return max(0.0, notional * max(0.0, weight) * per_side_fee_pct / 100.0)


def _trade_gross_and_exit_fee(
    entry: float, exit_price: float, side: str, notional: float, weight: float, per_side_fee_pct: float
) -> tuple[float, float]:
    direction = 1.0 if side == "LONG" else -1.0
    gross = direction * (exit_price - entry) / entry * notional * weight
    fee = _fee_usdt(notional, weight, per_side_fee_pct)
    return gross, fee


def _daily_default(date_str: str | None = None) -> dict:
    return {
        "date": date_str or utc_now().strftime("%Y-%m-%d"),
        "loss_pct": 0.0,
        "consecutive_losses": 0,
        "realized_pnl_pct": 0.0,
    }


def get_daily_risk_state(state: dict, current_date: str | None = None) -> tuple[bool, str, bool]:
    today = current_date or utc_now().strftime("%Y-%m-%d")
    daily = state.get("daily_risk")
    rolled = not isinstance(daily, dict) or daily.get("date") != today
    if rolled:
        state["daily_risk"] = _daily_default(today)
        daily = state["daily_risk"]

    loss = max(0.0, float(daily.get("loss_pct", 0.0)))
    streak = max(0, int(daily.get("consecutive_losses", 0)))
    max_loss = env_float("MAX_DAILY_LOSS_PCT", 3.0, 0)
    max_streak = env_int("MAX_CONSECUTIVE_LOSSES", 3, 1)

    if loss >= max_loss:
        return True, f"توقف روزانه؛ افت ناخالص {loss:.2f}% از سقف {max_loss:.2f}%", rolled
    if streak >= max_streak:
        return True, f"توقف روزانه؛ {streak} ضرر متوالی", rolled
    return (
        False,
        f"فعال | افت ناخالص {loss:.2f}% | PnL خالص {daily.get('realized_pnl_pct', 0):+.2f}% | ضرر پیاپی {streak}",
        rolled,
    )


def _record_close_event(
    state: dict,
    trade: dict,
    exit_ts: str,
    exit_price: float,
    result: str,
    gross: float,
    exit_fee: float,
    entry_fee_alloc: float,
    balance: float,
    count_gross_loss: bool = False,
    update_streak: bool = False,
    events_out: list[str] | None = None,
    write_csv: bool = True,
    event_date: str | None = None,
) -> None:
    total_fee = exit_fee + entry_fee_alloc
    net = gross - total_fee
    row = {
        "symbol": trade["symbol"],
        "signal": trade["signal"],
        "entry_timestamp": trade["timestamp"],
        "exit_timestamp": exit_ts,
        "entry": trade["entry"],
        "exit": exit_price,
        "result": result,
        "gross_pnl_usdt": round(gross, 6),
        "fees_usdt": round(total_fee, 6),
        "net_pnl_usdt": round(net, 6),
        "net_pnl_pct_account": round(net / max(balance, 1e-9) * 100, 4),
        "tp1_hit": bool(trade.get("tp1_hit", False)),
    }
    daily = state.setdefault("daily_risk", _daily_default(event_date))
    daily["realized_pnl_pct"] = round(float(daily.get("realized_pnl_pct", 0.0)) + net / balance * 100, 4)
    if count_gross_loss and gross < 0:
        daily["loss_pct"] = round(float(daily.get("loss_pct", 0.0)) + abs(gross) / balance * 100.0, 4)
    if update_streak:
        if net < 0:
            daily["consecutive_losses"] = int(daily.get("consecutive_losses", 0)) + 1
        elif net > 0:
            daily["consecutive_losses"] = 0

    state.setdefault("closed_trades", []).append(row)
    if events_out is not None:
        events_out.append(
            f"{get_symbol_fa(trade['symbol'])} ({trade['signal']}) -> {result} | خالص: {net:+.2f}$ ({row['net_pnl_pct_account']:+.2f}%)"
        )
    if write_csv:
        try:
            append_csv(TRADES_CSV, TRADE_FIELDS, row)
        except Exception:
            logger.exception("ثبت CSV معامله بسته‌شده ناموفق بود.")


def settle_active_trades(
    state: dict,
    symbol: str,
    closed15: pd.DataFrame,
    events_out: list[str] | None = None,
    write_csv: bool = True,
) -> bool:
    trades = state.get("active_trades", [])
    if not isinstance(trades, list) or not trades:
        return False

    balance = env_float("ACCOUNT_BALANCE_USDT", 1000, 0.01)
    fee = side_fee_pct()
    tp1_fraction = min(1.0, max(0.0, env_float("TP1_CLOSE_PCT", 50, 0) / 100))

    changed, keep = False, []
    for trade in trades:
        if not isinstance(trade, dict) or trade.get("symbol") != symbol:
            keep.append(trade)
            continue
        if trade.get("history_gap"):
            keep.append(trade)
            continue

        try:
            side = trade["signal"]
            if side not in {"LONG", "SHORT"}:
                raise ValueError("جهت معامله نامعتبر")
            entry = float(trade["entry"])
            sl = float(trade["stop_loss"])
            initial_sl = float(trade["initial_sl"])
            tp1, tp2 = float(trade["tp1"]), float(trade["take_profit"])
            notional = float(trade["position_usdt"])
            remaining = float(trade.get("remaining_weight", 1.0))
            if min(entry, initial_sl, tp1, tp2, notional) <= 0 or not 0 <= remaining <= 1:
                raise ValueError("پارامترهای معامله نامعتبر")
            if side == "LONG" and not (initial_sl < entry < tp1 < tp2):
                raise ValueError("ترتیب SL/Entry/TP در معامله LONG نامعتبر است")
            if side == "SHORT" and not (initial_sl > entry > tp1 > tp2):
                raise ValueError("ترتیب SL/Entry/TP در معامله SHORT نامعتبر است")
            start_ts = pd.to_datetime(trade["timestamp"], utc=True)
            last_ts = pd.to_datetime(trade.get("last_processed_candle", trade["timestamp"]), utc=True)
            if pd.isna(start_ts) or pd.isna(last_ts) or last_ts < start_ts:
                raise ValueError("زمان معامله نامعتبر است")
        except Exception:
            logger.exception("معامله خراب در state پیدا شد؛ برای جلوگیری از خطا قرنطینه شد: %s", trade)
            state.setdefault("invalid_trades", []).append(trade)
            changed = True
            continue

        candles = closed15.copy()
        candles["_ts"] = pd.to_datetime(candles["timestamp"], utc=True, errors="coerce")
        candles = candles.dropna(subset=["_ts"])
        candles = candles[(candles["_ts"] > start_ts) & (candles["_ts"] > last_ts)].sort_values("_ts")

        expected = last_ts + pd.Timedelta(minutes=15)
        if not candles.empty and candles.iloc[0]["_ts"] > expected:
            trade["history_gap"] = True
            trade["last_processed_candle"] = candles.iloc[0]["_ts"].isoformat()
            keep.append(trade)
            changed = True
            logger.error("شکاف تاریخچه برای %s؛ معامله برای بررسی دستی علامت‌گذاری شد.", symbol)
            continue

        resolved = False
        expected_ts = last_ts + pd.Timedelta(minutes=15)
        for _, row in candles.iterrows():
            candle_ts = row["_ts"]
            if candle_ts > expected_ts:
                trade["history_gap"] = True
                trade["history_gap_after"] = expected_ts.isoformat()
                trade["last_processed_candle"] = (candle_ts - pd.Timedelta(minutes=15)).isoformat()
                keep.append(trade)
                changed = True
                logger.error("شکاف داخلی تاریخچه برای %s؛ معامله برای بررسی دستی علامت‌گذاری شد.", symbol)
                resolved = True
                break

            high, low = float(row["high"]), float(row["low"])
            ts = candle_ts.isoformat()
            c_date = candle_ts.strftime("%Y-%m-%d")
            expected_ts = candle_ts + pd.Timedelta(minutes=15)

            stop_hit = low <= sl if side == "LONG" else high >= sl
            target1_hit = (high >= tp1) if side == "LONG" else (low <= tp1)
            target2_hit = (high >= tp2) if side == "LONG" else (low <= tp2)

            if stop_hit:
                gross, exit_fee = _trade_gross_and_exit_fee(entry, sl, side, notional, remaining, fee)
                entry_fee_alloc = float(trade.get("entry_fee_remaining", 0.0))
                trade["entry_fee_remaining"] = 0.0
                is_be = bool(trade.get("tp1_hit", False))
                _record_close_event(
                    state,
                    trade,
                    ts,
                    sl,
                    "BREAKEVEN_STOP" if is_be else "STOP",
                    gross,
                    exit_fee,
                    entry_fee_alloc,
                    balance,
                    count_gross_loss=not is_be,
                    update_streak=not is_be,
                    events_out=events_out,
                    write_csv=write_csv,
                    event_date=c_date,
                )
                resolved = changed = True
                break

            if not trade.get("tp1_hit", False) and target1_hit:
                closed_weight = remaining * tp1_fraction
                entry_fee_total = float(trade.get("entry_fee_remaining", 0.0))
                entry_fee_alloc = entry_fee_total * (closed_weight / max(remaining, 1e-12))
                trade["entry_fee_remaining"] = max(0.0, entry_fee_total - entry_fee_alloc)

                if closed_weight > 0:
                    gross, exit_fee = _trade_gross_and_exit_fee(entry, tp1, side, notional, closed_weight, fee)
                    partial_net = gross - exit_fee - entry_fee_alloc
                    _record_close_event(
                        state,
                        trade,
                        ts,
                        tp1,
                        "TP1_FULL" if remaining - closed_weight <= 1e-8 else "TP1_PARTIAL",
                        gross,
                        exit_fee,
                        entry_fee_alloc,
                        balance,
                        count_gross_loss=False,
                        update_streak=(partial_net > 0),
                        events_out=events_out,
                        write_csv=write_csv,
                        event_date=c_date,
                    )
                else:
                    daily = state.setdefault("daily_risk", _daily_default(c_date))
                    daily["consecutive_losses"] = 0

                trade["tp1_hit"] = True
                remaining = max(0.0, remaining - closed_weight)
                trade["remaining_weight"] = remaining
                sl = entry
                trade["stop_loss"] = entry
                changed = True

                if remaining <= 1e-8:
                    resolved = True
                    break

                breakeven_touched = low <= entry if side == "LONG" else high >= entry
                if breakeven_touched:
                    rem_entry_fee = float(trade.get("entry_fee_remaining", 0.0))
                    trade["entry_fee_remaining"] = 0.0
                    gross_be, exit_fee_be = _trade_gross_and_exit_fee(entry, entry, side, notional, remaining, fee)
                    _record_close_event(
                        state,
                        trade,
                        ts,
                        entry,
                        "BREAKEVEN_SAME_CANDLE",
                        gross_be,
                        exit_fee_be,
                        rem_entry_fee,
                        balance,
                        events_out=events_out,
                        write_csv=write_csv,
                        event_date=c_date,
                    )
                    resolved = True
                    break

                trade["last_processed_candle"] = ts
                continue

            if trade.get("tp1_hit", False) and remaining > 0 and target2_hit:
                gross, exit_fee = _trade_gross_and_exit_fee(entry, tp2, side, notional, remaining, fee)
                rem_entry_fee = float(trade.get("entry_fee_remaining", 0.0))
                trade["entry_fee_remaining"] = 0.0
                _record_close_event(
                    state,
                    trade,
                    ts,
                    tp2,
                    "TP2",
                    gross,
                    exit_fee,
                    rem_entry_fee,
                    balance,
                    update_streak=True,
                    events_out=events_out,
                    write_csv=write_csv,
                    event_date=c_date,
                )
                resolved = changed = True
                break

            trade["last_processed_candle"] = ts
            changed = True

        if not resolved:
            trade["remaining_weight"] = remaining
            trade["stop_loss"] = sl
            keep.append(trade)

    if changed:
        state["active_trades"] = keep
    return changed


def simulate_history(symbol: str, raw15: pd.DataFrame, raw1h: pd.DataFrame) -> dict[str, Any]:
    """شبیه‌سازی تاریخی بدون سفارش واقعی برای ارزیابی استراتژی روی داده‌های گذشته."""
    df15, df1h = prepare_indicators(raw15, raw1h)
    sim_state: dict[str, Any] = {"active_trades": [], "closed_trades": []}
    cooldown = env_int("COOLDOWN_CANDLES", 3, 0)
    max_open_risk = env_float("MAX_OPEN_RISK_PCT", 3.0, 0.0)
    per_trade_risk = env_float("RISK_PER_TRADE_PCT", 1.0, 0.01)
    balance = env_float("ACCOUNT_BALANCE_USDT", 1000.0, 0.01)
    fee = side_fee_pct()

    equity_curve = [0.0]
    for idx in range(1, len(df15)):
        sub_closed = df15.iloc[: idx + 1]
        settle_active_trades(sim_state, symbol, sub_closed, write_csv=False)
        candle_ts = pd.Timestamp(df15.iloc[idx]["timestamp"]).isoformat()
        candle_date = pd.Timestamp(df15.iloc[idx]["timestamp"]).strftime("%Y-%m-%d")

        if sim_state.get("daily_risk", {}).get("date") != candle_date:
            sim_state["daily_risk"] = _daily_default(candle_date)

        halted, _, _ = get_daily_risk_state(sim_state, current_date=candle_date)
        cooldown_on = is_symbol_in_cooldown(sim_state, symbol, candle_ts, cooldown)
        capacity_ok = (open_risk_pct(sim_state) + per_trade_risk) <= (max_open_risk + 1e-9)

        try:
            row_eval = evaluate_row(
                symbol,
                df15,
                df1h,
                idx,
                trading_halted=halted,
                in_cooldown=cooldown_on,
                risk_capacity_ok=capacity_ok,
            )
        except ValueError:
            continue

        if row_eval["signal"] in {"LONG", "SHORT"}:
            notional = float(row_eval["position_usdt"])
            entry_fee = _fee_usdt(notional, 1.0, fee)
            sim_state["active_trades"].append(
                {
                    "symbol": symbol,
                    "timestamp": row_eval["timestamp"],
                    "signal": row_eval["signal"],
                    "entry": row_eval["entry"],
                    "stop_loss": row_eval["stop_loss"],
                    "initial_sl": row_eval["stop_loss"],
                    "tp1": row_eval["tp1"],
                    "take_profit": row_eval["take_profit"],
                    "position_usdt": notional,
                    "tp1_hit": False,
                    "remaining_weight": 1.0,
                    "entry_fee_remaining": entry_fee,
                    "last_processed_candle": row_eval["timestamp"],
                }
            )
            sim_state.setdefault("last_signal_ts", {})[symbol] = row_eval["timestamp"]
            sim_state["daily_risk"]["realized_pnl_pct"] = round(
                float(sim_state["daily_risk"].get("realized_pnl_pct", 0.0)) - entry_fee / balance * 100.0,
                4,
            )

        closed_list = sim_state.get("closed_trades", [])
        cum_pct = sum(float(t.get("net_pnl_pct_account", 0.0)) for t in closed_list) - (
            sum(float(t.get("entry_fee_remaining", 0.0)) for t in sim_state.get("active_trades", []))
            / balance
            * 100.0
        )
        equity_curve.append(round(cum_pct, 4))

    closed_trades = sim_state.get("closed_trades", [])
    net_pnls = [float(t.get("net_pnl_usdt", 0.0)) for t in closed_trades]
    wins = [x for x in net_pnls if x > 0]
    losses = [abs(x) for x in net_pnls if x < 0]

    peak = equity_curve[0]
    max_dd = 0.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd

    gross_profit = sum(wins)
    gross_loss = sum(losses)
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
    win_rate = round((len(wins) / len(net_pnls) * 100.0), 2) if net_pnls else 0.0
    net_pnl_usdt = round(sum(net_pnls), 2)
    net_pnl_pct = round(net_pnl_usdt / balance * 100.0, 2)

    return {
        "symbol": symbol,
        "closed_events": len(net_pnls),
        "win_rate_pct": win_rate,
        "profit_factor": profit_factor,
        "net_pnl_usdt": net_pnl_usdt,
        "net_pnl_pct": net_pnl_pct,
        "max_drawdown_pct": round(max_dd, 2),
        "remaining_open_trades": len(sim_state.get("active_trades", [])),
    }


def is_symbol_in_cooldown(state: dict, symbol: str, candle_ts: str, cooldown: int) -> bool:
    last = state.get("last_signal_ts", {})
    if cooldown <= 0 or not isinstance(last, dict) or symbol not in last:
        return False
    previous = pd.to_datetime(last[symbol], utc=True, errors="coerce")
    current = pd.to_datetime(candle_ts, utc=True, errors="coerce")
    if pd.isna(previous) or pd.isna(current):
        return False
    return (current - previous).total_seconds() < cooldown * 900


def _oi_change(state: dict, symbol: str, oi_value: float | None) -> tuple[float, bool]:
    if oi_value is None or oi_value <= 0:
        return 0.0, False
    now = utc_now()
    oi_map = state.setdefault("prev_oi", {})
    ts_map = state.setdefault("prev_oi_ts", {})
    old = oi_map.get(symbol)
    old_ts = pd.to_datetime(ts_map.get(symbol), utc=True, errors="coerce")
    min_minutes = env_int("OI_COMPARE_MIN_MINUTES", 30, 1)

    if old is None or pd.isna(old_ts):
        oi_map[symbol], ts_map[symbol] = oi_value, now.isoformat()
        return 0.0, True

    elapsed = (now - old_ts).total_seconds() / 60
    if elapsed < min_minutes:
        return 0.0, False

    change = ((oi_value - float(old)) / float(old) * 100) if float(old) > 0 else 0.0
    oi_map[symbol], ts_map[symbol] = oi_value, now.isoformat()
    return round(change, 3), True


def run_once(exchange: ccxt.Exchange, symbols: list[str], state: dict, run_idx: int) -> dict:
    for key in ("active_trades", "closed_trades", "invalid_trades"):
        if not isinstance(state.get(key), list):
            logger.warning("فیلد state.%s نامعتبر بود؛ به لیست خالی تبدیل شد.", key)
            state[key] = []
    for key in ("last_alerts", "last_signal_ts", "prev_oi", "prev_oi_ts"):
        if not isinstance(state.get(key), dict):
            logger.warning("فیلد state.%s نامعتبر بود؛ به دیکشنری خالی تبدیل شد.", key)
            state[key] = {}

    _, _, rolled = get_daily_risk_state(state)
    state_changed = rolled
    summaries, sent = [], 0
    closed_events: list[str] = []
    run_notes: list[str] = []
    cooldown = env_int("COOLDOWN_CANDLES", 3, 0)
    max_open_risk = env_float("MAX_OPEN_RISK_PCT", 3.0, 0.0)
    per_trade_risk = env_float("RISK_PER_TRADE_PCT", 1.0, 0.01)

    for symbol in symbols:
        try:
            raw15, raw1h, funding, oi = fetch_market_data(exchange, symbol)
            now = utc_now()
            closed15 = _closed_candles(raw15, 15, now)
            closed1h = _closed_candles(raw1h, 60, now)
            if len(closed15) < 198 or len(closed1h) < 198:
                msg = (
                    f"{symbol}: تاریخچه بسته‌شده برای EMA200 کافی نیست "
                    f"(15m={len(closed15)}/198، 1h={len(closed1h)}/198)."
                )
                logger.warning(msg)
                run_notes.append(msg)
                continue

            df15, df1h = prepare_indicators(raw15, raw1h)
            closed15_ind = _closed_candles(df15, 15, now)
            if len(closed15_ind) < 2:
                msg = f"{symbol}: کندل بسته‌شده کافی پس از محاسبه اندیکاتور وجود ندارد."
                logger.warning(msg)
                run_notes.append(msg)
                continue

            if settle_active_trades(state, symbol, closed15, events_out=closed_events, write_csv=True):
                state_changed = True

            pos = len(closed15_ind) - 1
            candle_ts = closed15_ind.iloc[pos]["timestamp"].isoformat()
            halted, _, _ = get_daily_risk_state(state)
            cooldown_on = is_symbol_in_cooldown(state, symbol, candle_ts, cooldown)
            capacity_ok = (open_risk_pct(state) + per_trade_risk) <= (max_open_risk + 1e-9)

            oi_change, oi_updated = _oi_change(state, symbol, oi)
            if oi_updated:
                state_changed = True

            df15_idx = int(df15.index[df15["timestamp"] == closed15_ind.iloc[pos]["timestamp"]][0])
            result = evaluate_row(
                symbol,
                df15,
                df1h,
                df15_idx,
                funding_rate=funding,
                oi_change_pct=oi_change,
                trading_halted=halted,
                in_cooldown=cooldown_on,
                risk_capacity_ok=capacity_ok,
            )
            summaries.append(result)
            logger.info(
                "%s %s %s | entry=%s | L/S=%s/%s",
                symbol,
                result["timestamp"],
                result["signal"],
                result["entry"],
                result["long_conf"],
                result["short_conf"],
            )

            key = f"{result['timestamp']}|{result['signal']}"
            if result["signal"] in {"LONG", "SHORT"} and state["last_alerts"].get(symbol) != key:
                notional = float(result["position_usdt"])
                entry_fee = _fee_usdt(notional, 1.0, side_fee_pct())
                state["active_trades"].append(
                    {
                        "symbol": symbol,
                        "timestamp": result["timestamp"],
                        "signal": result["signal"],
                        "entry": result["entry"],
                        "stop_loss": result["stop_loss"],
                        "initial_sl": result["stop_loss"],
                        "tp1": result["tp1"],
                        "take_profit": result["take_profit"],
                        "position_usdt": notional,
                        "tp1_hit": False,
                        "remaining_weight": 1.0,
                        "entry_fee_remaining": entry_fee,
                        "last_processed_candle": result["timestamp"],
                    }
                )
                state["last_alerts"][symbol] = key
                state["last_signal_ts"][symbol] = result["timestamp"]
                try:
                    append_csv(SIGNALS_CSV, SIGNAL_FIELDS, result)
                except Exception:
                    logger.exception("ثبت CSV سیگنال ناموفق بود.")
                state_changed = True

                active_count = len(state.get("active_trades", []))
                curr_open_risk = open_risk_pct(state)
                if send_telegram_message(
                    format_signal_message(result, active_trades_count=active_count, open_risk=curr_open_risk)
                ):
                    sent += 1
        except Exception as exc:
            logger.exception("خطا در پردازش نماد %s: %s", symbol, exc)
            run_notes.append(f"{symbol}: خطا در پردازش ({exc})")

    _, risk_text, _ = get_daily_risk_state(state)
    heartbeat_every = env_int("HEARTBEAT_EVERY_RUNS", 1, 0)
    active_count_now = len(state.get("active_trades", []))
    open_risk_now = open_risk_pct(state)

    if sent == 0 and summaries and heartbeat_every and run_idx % heartbeat_every == 0:
        send_telegram_message(
            format_heartbeat_message(
                summaries,
                risk_text,
                active_trades_count=active_count_now,
                open_risk=open_risk_now,
                closed_events=closed_events,
            )
        )
    elif sent == 0 and not summaries:
        send_telegram_message(
            format_fallback_run_message(
                symbols,
                risk_text,
                active_trades_count=active_count_now,
                open_risk=open_risk_now,
                notes=run_notes or ["هیچ نمادی برای خلاصه‌سازی باقی نماند."],
                closed_events=closed_events,
            )
        )

    if state_changed:
        save_state(state)
    return state


def seconds_until_next_15m(buffer_seconds: int = 10) -> float:
    now = utc_now().to_pydatetime()
    minute = ((now.minute // 15) + 1) * 15
    target = (
        now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        if minute >= 60
        else now.replace(minute=minute, second=0, microsecond=0)
    ) + timedelta(seconds=buffer_seconds)
    return max(1.0, (target - now).total_seconds())


def main() -> None:
    mode = os.getenv("RUN_MODE", "continuous").strip().lower()
    raw_symbols = os.getenv("SYMBOLS", os.getenv("SYMBOL", "BTC/USDT"))
    requested = [x.strip() for x in raw_symbols.split(",") if x.strip()]
    if not requested:
        raise ValueError("حداقل یک نماد در SYMBOLS تعریف کن.")

    align = env_bool("ALIGN_TO_15M", True)
    sleep_seconds = env_int("SLEEP_SECONDS", 900, 5)
    run_number = env_int("GITHUB_RUN_NUMBER", 1, 1)

    state = load_state()
    exchange = build_exchange()
    exchange.load_markets()
    symbols = [resolve_symbol(exchange, x) for x in requested]
    logger.info("ربات سیگنال/شبیه‌ساز شروع شد؛ سفارش واقعی ارسال نمی‌کند. نمادها: %s", ", ".join(symbols))

    if mode == "once":
        run_once(exchange, symbols, state, run_number)
        return

    step = 0
    while True:
        step += 1
        try:
            state = run_once(exchange, symbols, state, run_number + step - 1)
        except KeyboardInterrupt:
            logger.info("توقف توسط کاربر.")
            break
        except Exception:
            logger.exception("خطای پیش‌بینی‌نشده در چرخه اصلی.")
        wait = seconds_until_next_15m() if align else float(sleep_seconds)
        time.sleep(wait)


if __name__ == "__main__":
    main()
