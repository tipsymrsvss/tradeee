import json
import os
from typing import Any, Dict, List, Optional
import ccxt
import requests

EXCHANGE_ID = os.getenv("EXCHANGE_ID", "kucoinfutures").strip()
SYMBOL = os.getenv("SYMBOL", "BTC/USDT:USDT").strip()
TIMEFRAME = os.getenv("TIMEFRAME", "15m").strip()
HTF_TIMEFRAME = os.getenv("HTF_TIMEFRAME", "1h").strip()
STATE_FILE = os.getenv("TRADE_STATE_FILE", "trade_state.json").strip()

BOT_TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    or "9053292070:AAEUe8Y2-LDOCct2TIS8KLLMHvpi88pTpVA"
)
CHAT_ID = (
    os.getenv("TELEGRAM_CHAT_ID", "").strip()
    or "1948007904"
)

PARAMS: Dict[str, Any] = {
    "fast_ema": 9,
    "slow_ema": 21,
    "trend_ema": 100,
    "htf_ema_period": 50,
    "rsi_period": 14,
    "rsi_long_min": 48.0,
    "rsi_long_max": 74.0,
    "rsi_short_min": 26.0,
    "rsi_short_max": 52.0,
    "vol_period": 20,
    "vol_mult": 1.08,
    "atr_period": 14,
    "sl_atr_mult": 1.4,
    "tp_atr_mult": 2.2,
    "min_atr_pct": 0.11,
    "max_body_atr_mult": 2.4,
    "max_ext_atr_mult": 2.1,
    "lookback_swings": 5,
    "lookback_levels": 14,
    "wave_bars": 6,
    "max_move_atr_mult": 4.2,
    "min_room_atr_mult": 0.55,
}


def send_telegram(text: str) -> None:
    if not BOT_TOKEN or not CHAT_ID or not text:
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for i in range(0, len(text), 3800):
        part = text[i : i + 3800]
        resp = requests.post(
            url,
            json={
                "chat_id": CHAT_ID,
                "text": part,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        resp.raise_for_status()


def load_state() -> Dict[str, Any]:
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state: Dict[str, Any]) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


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
    gains: List[float] = []
    losses: List[float] = []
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
    trs: List[float] = []
    for i in range(1, len(ohlcv)):
        high = float(ohlcv[i][2])
        low = float(ohlcv[i][3])
        prev_close = float(ohlcv[i - 1][4])
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)

    atr = sum(trs[:period]) / float(period)
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / float(period)
    return atr


def get_htf_bias(htf_closed: List[list], htf_ema_period: int) -> str:
    if len(htf_closed) < htf_ema_period + 2:
        return "NEUTRAL"
    closes = [float(r[4]) for r in htf_closed]
    ema_series = compute_ema(closes, htf_ema_period)
    if not ema_series:
        return "NEUTRAL"
    if closes[-1] > ema_series[-1]:
        return "LONG"
    if closes[-1] < ema_series[-1]:
        return "SHORT"
    return "NEUTRAL"


def evaluate_signal(
    closed: List[list],
    htf_closed: List[list],
    params: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    fast_period = int(params["fast_ema"])
    slow_period = int(params["slow_ema"])
    trend_period = int(params["trend_ema"])
    htf_ema_period = int(params["htf_ema_period"])
    rsi_period = int(params["rsi_period"])
    rsi_long_min = float(params["rsi_long_min"])
    rsi_long_max = float(params["rsi_long_max"])
    rsi_short_min = float(params["rsi_short_min"])
    rsi_short_max = float(params["rsi_short_max"])
    vol_period = int(params["vol_period"])
    vol_mult = float(params["vol_mult"])
    atr_period = int(params["atr_period"])
    sl_atr_mult = float(params["sl_atr_mult"])
    tp_atr_mult = float(params["tp_atr_mult"])
    min_atr_pct = float(params["min_atr_pct"])
    max_body_atr_mult = float(params["max_body_atr_mult"])
    max_ext_atr_mult = float(params["max_ext_atr_mult"])
    lookback_swings = int(params["lookback_swings"])
    lookback_levels = int(params["lookback_levels"])
    wave_bars = int(params["wave_bars"])
    max_move_atr_mult = float(params["max_move_atr_mult"])
    min_room_atr_mult = float(params["min_room_atr_mult"])

    opens = [float(r[1]) for r in closed]
    highs = [float(r[2]) for r in closed]
    lows = [float(r[3]) for r in closed]
    closes = [float(r[4]) for r in closed]
    volumes = [float(r[5]) for r in closed]

    fast_series = compute_ema(closes, fast_period)
    slow_series = compute_ema(closes, slow_period)
    trend_series = compute_ema(closes, trend_period)
    if len(fast_series) < 2 or len(slow_series) < 2 or not trend_series:
        return None

    rsi_val = compute_rsi(closes, rsi_period)
    atr_val = compute_atr(closed, atr_period)
    if rsi_val is None or atr_val is None or atr_val <= 0:
        return None

    avg_vol = sum(volumes[-vol_period - 1 : -1]) / float(vol_period)
    curr_vol = volumes[-1]
    if avg_vol <= 0 or (curr_vol / avg_vol) < vol_mult:
        return None

    entry_price = closes[-1]
    open_price = opens[-1]
    if entry_price <= 0:
        return None

    if ((atr_val / entry_price) * 100.0) < min_atr_pct:
        return None

    if abs(entry_price - open_price) > (atr_val * max_body_atr_mult):
        return None

    recent_high = max(highs[-lookback_swings - 1 : -1])
    recent_low = min(lows[-lookback_swings - 1 : -1])
    key_high = max(highs[-lookback_levels - 1 : -1])
    key_low = min(lows[-lookback_levels - 1 : -1])

    wave_start_low = min(lows[-wave_bars - 1 : -1])
    wave_start_high = max(highs[-wave_bars - 1 : -1])
    up_wave_atr = (entry_price - wave_start_low) / atr_val
    down_wave_atr = (wave_start_high - entry_price) / atr_val

    room_to_high_atr = (key_high - entry_price) / atr_val
    room_to_low_atr = (entry_price - key_low) / atr_val

    bias = get_htf_bias(htf_closed, htf_ema_period)

    prev_fast, curr_fast = fast_series[-2], fast_series[-1]
    prev_slow, curr_slow = slow_series[-2], slow_series[-1]
    curr_trend = trend_series[-1]

    max_ext_dist = atr_val * max_ext_atr_mult
    not_overextended_long = (entry_price - curr_slow) <= max_ext_dist
    not_overextended_short = (curr_slow - entry_price) <= max_ext_dist

    bull_momentum = (
        (prev_fast <= prev_slow and curr_fast > curr_slow)
        or (curr_fast > curr_slow and entry_price > curr_slow and entry_price > recent_high)
        or (curr_fast > curr_slow and closes[-2] < curr_slow and entry_price > curr_fast)
    )
    bear_momentum = (
        (prev_fast >= prev_slow and curr_fast < curr_slow)
        or (curr_fast < curr_slow and entry_price < curr_slow and entry_price < recent_low)
        or (curr_fast < curr_slow and closes[-2] > curr_slow and entry_price < curr_fast)
    )

    if (
        bias in ("LONG", "NEUTRAL")
        and bull_momentum
        and not_overextended_long
        and up_wave_atr <= max_move_atr_mult
        and room_to_high_atr >= min_room_atr_mult
        and entry_price > curr_trend
        and curr_fast > curr_trend
        and (rsi_long_min <= rsi_val <= rsi_long_max)
    ):
        sl = entry_price - (atr_val * sl_atr_mult)
        tp = entry_price + (atr_val * tp_atr_mult)
        rr = tp_atr_mult / sl_atr_mult
        return {
            "side": "LONG",
            "entry": entry_price,
            "sl": sl,
            "tp": tp,
            "rr": rr,
            "rsi": rsi_val,
            "vol_ratio": curr_vol / avg_vol,
            "timestamp": closed[-1][0],
        }

    if (
        bias in ("SHORT", "NEUTRAL")
        and bear_momentum
        and not_overextended_short
        and down_wave_atr <= max_move_atr_mult
        and room_to_low_atr >= min_room_atr_mult
        and entry_price < curr_trend
        and curr_fast < curr_trend
        and (rsi_short_min <= rsi_val <= rsi_short_max)
    ):
        sl = entry_price + (atr_val * sl_atr_mult)
        tp = entry_price - (atr_val * tp_atr_mult)
        rr = tp_atr_mult / sl_atr_mult
        return {
            "side": "SHORT",
            "entry": entry_price,
            "sl": sl,
            "tp": tp,
            "rr": rr,
            "rsi": rsi_val,
            "vol_ratio": curr_vol / avg_vol,
            "timestamp": closed[-1][0],
        }

    return None


def main() -> None:
    try:
        exchange_cls = getattr(ccxt, EXCHANGE_ID)
        exchange = exchange_cls({"enableRateLimit": True})
        exchange.load_markets()

        raw_ohlcv = exchange.fetch_ohlcv(SYMBOL, timeframe=TIMEFRAME, limit=260)
        raw_htf = exchange.fetch_ohlcv(SYMBOL, timeframe=HTF_TIMEFRAME, limit=150)

        if len(raw_ohlcv) < 140 or len(raw_htf) < 60:
            print("Insufficient OHLCV candles.")
            return

        closed = raw_ohlcv[:-1]
        htf_closed = raw_htf[:-1]

        sig = evaluate_signal(closed, htf_closed, PARAMS)
        if not sig:
            print(f"No signal for {SYMBOL} ({TIMEFRAME}) | HTF={get_htf_bias(htf_closed, PARAMS['htf_ema_period'])}")
            return

        state = load_state()
        signal_key = f"{SYMBOL}_{TIMEFRAME}_{sig['side']}_{sig['timestamp']}"
        if state.get("last_signal_key") == signal_key:
            print(f"Duplicate signal skipped: {signal_key}")
            return

        msg = "\n".join([
            f"<b>SIGNAL: {sig['side']}</b> | <code>{SYMBOL}</code>",
            f"Timeframe: <code>{TIMEFRAME}</code> (HTF: <code>{HTF_TIMEFRAME}</code>)",
            f"Entry: <code>{sig['entry']:.2f}</code>",
            f"Stop Loss: <code>{sig['sl']:.2f}</code>",
            f"Take Profit: <code>{sig['tp']:.2f}</code> (R:R ~<code>1:{sig['rr']:.2f}</code>)",
            f"RSI: <code>{sig['rsi']:.1f}</code> | Vol: <code>{sig['vol_ratio']:.2f}x</code>",
        ])

        send_telegram(msg)
        state["last_signal_key"] = signal_key
        state["last_signal_ts"] = sig["timestamp"]
        save_state(state)
        print(f"Signal sent: {signal_key}")
    except Exception as exc:
        print(f"trade.py error: {exc}")


if __name__ == "__main__":
    main()
