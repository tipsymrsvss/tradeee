import os
import time
from typing import Any, Dict, List, Optional
import ccxt
import requests

EXCHANGE_ID = os.getenv("EXCHANGE_ID", "kucoinfutures").strip()
SYMBOL = os.getenv("SYMBOL", "BTC/USDT:USDT").strip()
TIMEFRAME = os.getenv("TIMEFRAME", "15m").strip()
HTF_TIMEFRAME = os.getenv("HTF_TIMEFRAME", "1h").strip()
CANDLE_LIMIT = int(os.getenv("BT_LIMIT", "1500"))
HTF_LIMIT = int(os.getenv("BT_HTF_LIMIT", "500"))
FEE_PCT_ROUNDTRIP = float(os.getenv("FEE_PCT", "0.08"))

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
    "rsi_long_max": 75.0,
    "rsi_short_min": 25.0,
    "rsi_short_max": 52.0,
    "vol_period": 20,
    "vol_mult": 1.12,
    "atr_period": 14,
    "sl_atr_mult": 1.5,
    "tp_atr_mult": 2.2,
    "min_atr_pct": 0.12,
    "max_body_atr_mult": 2.4,
    "max_ext_atr_mult": 2.2,
    "lookback_swings": 6,
    "lookback_levels": 16,
    "wave_bars": 6,
    "max_move_atr_mult": 4.2,
    "min_room_atr_mult": 0.6,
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


def evaluate_at_bar(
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

    ema_bull_align = (
        (prev_fast <= prev_slow and curr_fast > curr_slow)
        or (curr_fast > curr_slow and closes[-2] <= slow_series[-2] and entry_price > curr_slow)
    )
    ema_bear_align = (
        (prev_fast >= prev_slow and curr_fast < curr_slow)
        or (curr_fast < curr_slow and closes[-2] >= slow_series[-2] and entry_price < curr_slow)
    )

    if (
        bias in ("LONG", "NEUTRAL")
        and ema_bull_align
        and not_overextended_long
        and up_wave_atr <= max_move_atr_mult
        and room_to_high_atr >= min_room_atr_mult
        and entry_price > curr_trend
        and curr_fast > curr_trend
        and entry_price > recent_high
        and (rsi_long_min <= rsi_val <= rsi_long_max)
    ):
        return {
            "side": "LONG",
            "entry": entry_price,
            "sl": entry_price - (atr_val * sl_atr_mult),
            "tp": entry_price + (atr_val * tp_atr_mult),
            "timestamp": closed[-1][0],
        }

    if (
        bias in ("SHORT", "NEUTRAL")
        and ema_bear_align
        and not_overextended_short
        and down_wave_atr <= max_move_atr_mult
        and room_to_low_atr >= min_room_atr_mult
        and entry_price < curr_trend
        and curr_fast < curr_trend
        and entry_price < recent_low
        and (rsi_short_min <= rsi_val <= rsi_short_max)
    ):
        return {
            "side": "SHORT",
            "entry": entry_price,
            "sl": entry_price + (atr_val * sl_atr_mult),
            "tp": entry_price - (atr_val * tp_atr_mult),
            "timestamp": closed[-1][0],
        }

    return None


def fetch_ohlcv_paginated(exchange, symbol: str, timeframe: str, total_limit: int) -> List[list]:
    tf_ms = exchange.parse_timeframe(timeframe) * 1000
    now_ms = exchange.milliseconds()
    since = now_ms - (total_limit * tf_ms)
    all_rows: List[list] = []

    while len(all_rows) < total_limit:
        batch = exchange.fetch_ohlcv(symbol, timeframe=timeframe, since=since, limit=500)
        if not batch:
            break
        if all_rows:
            last_ts = all_rows[-1][0]
            batch = [r for r in batch if r[0] > last_ts]
        if not batch:
            break
        all_rows.extend(batch)
        since = batch[-1][0] + tf_ms
        time.sleep(0.25)

    return all_rows[-total_limit:]


def run_backtest() -> None:
    exchange_cls = getattr(ccxt, EXCHANGE_ID)
    exchange = exchange_cls({"enableRateLimit": True})
    exchange.load_markets()

    ohlcv = fetch_ohlcv_paginated(exchange, SYMBOL, TIMEFRAME, CANDLE_LIMIT)
    htf_ohlcv = fetch_ohlcv_paginated(exchange, SYMBOL, HTF_TIMEFRAME, HTF_LIMIT)

    if len(ohlcv) < 160:
        msg = f"Backtest aborted: not enough candles for {SYMBOL}"
        print(msg)
        send_telegram(msg)
        return

    htf_tf_ms = exchange.parse_timeframe(HTF_TIMEFRAME) * 1000
    tf_ms = exchange.parse_timeframe(TIMEFRAME) * 1000
    warmup = 130
    trades: List[Dict[str, Any]] = []
    open_trade: Optional[Dict[str, Any]] = None

    for i in range(warmup, len(ohlcv) - 1):
        bar = ohlcv[i]
        bar_ts = bar[0]
        bar_high = float(bar[2])
        bar_low = float(bar[3])

        if open_trade is not None:
            if open_trade["side"] == "LONG":
                hit_sl = bar_low <= open_trade["sl"]
                hit_tp = bar_high >= open_trade["tp"]
            else:
                hit_sl = bar_high >= open_trade["sl"]
                hit_tp = bar_low <= open_trade["tp"]

            if hit_sl or hit_tp:
                entry = float(open_trade["entry"])
                sl = float(open_trade["sl"])
                tp = float(open_trade["tp"])
                risk_dist = abs(entry - sl)
                fee_r = ((entry * (FEE_PCT_ROUNDTRIP / 100.0)) / risk_dist) if risk_dist > 0 else 0.0

                if hit_sl:
                    r_pnl = -1.0 - fee_r
                    outcome = "LOSS"
                    raw_pct = ((sl - entry) / entry * 100.0) if open_trade["side"] == "LONG" else ((entry - sl) / entry * 100.0)
                else:
                    r_pnl = (PARAMS["tp_atr_mult"] / PARAMS["sl_atr_mult"]) - fee_r
                    outcome = "WIN"
                    raw_pct = ((tp - entry) / entry * 100.0) if open_trade["side"] == "LONG" else ((entry - tp) / entry * 100.0)

                pct_pnl = raw_pct - FEE_PCT_ROUNDTRIP
                open_trade["exit_ts"] = bar_ts
                open_trade["outcome"] = outcome
                open_trade["r_pnl"] = r_pnl
                open_trade["pct_pnl"] = pct_pnl
                trades.append(open_trade)
                open_trade = None
            continue

        closed_slice = ohlcv[max(0, i - 220) : i + 1]
        htf_closed_slice = [r for r in htf_ohlcv if (r[0] + htf_tf_ms) <= (bar_ts + tf_ms)]
        sig = evaluate_at_bar(closed_slice, htf_closed_slice[-120:], PARAMS)
        if sig:
            open_trade = sig

    total = len(trades)
    if total == 0:
        msg = f"<b>Backtest Result</b> | <code>{SYMBOL}</code> ({TIMEFRAME})\nNo completed trades in {len(ohlcv)} candles."
        print(msg)
        send_telegram(msg)
        return

    wins = sum(1 for t in trades if t["outcome"] == "WIN")
    losses = total - wins
    win_rate = (wins / total) * 100.0
    net_r = sum(t["r_pnl"] for t in trades)
    total_pct = sum(t["pct_pnl"] for t in trades)
    gross_profit = sum(t["r_pnl"] for t in trades if t["r_pnl"] > 0)
    gross_loss = abs(sum(t["r_pnl"] for t in trades if t["r_pnl"] < 0))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else float("inf")

    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in trades:
        equity += t["r_pnl"]
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)

    trade_lines = []
    for idx, t in enumerate(trades, start=1):
        trade_lines.append(
            f"#{idx} {t['side']} | {t['outcome']} | <code>{t['pct_pnl']:+.2f}%</code> (<code>{t['r_pnl']:+.2f}R</code>)"
        )

    pf_str = f"{profit_factor:.2f}" if profit_factor != float("inf") else "INF"
    report = "\n".join([
        f"<b>BACKTEST REPORT</b> | <code>{SYMBOL}</code>",
        f"TF: <code>{TIMEFRAME} (HTF: {HTF_TIMEFRAME})</code> | Bars: <code>{len(ohlcv)}</code>",
        f"<b>Win Rate: <code>{win_rate:.2f}%</code></b> ({wins}W / {losses}L | Total: {total})",
        f"Net PnL: <code>{total_pct:+.2f}%</code> (<code>{net_r:+.2f}R</code>)",
        f"Profit Factor: <code>{pf_str}</code> | Max DD: <code>{max_dd:.2f}R</code>",
        "<b>Trades:</b>",
        *trade_lines,
    ])

    print(report)
    send_telegram(report)


if __name__ == "__main__":
    run_backtest()
