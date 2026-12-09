"""Causal historical market-state descriptors shared by backtest and learning."""

def historical_regime(candles: list[list], index: int, signal: dict) -> dict:
    """Describe the market state using only candles available at signal time."""
    window = candles[max(0, index - 100):index + 1]
    closes = [float(x[4]) for x in window]
    highs = [float(x[2]) for x in window]
    lows = [float(x[3]) for x in window]
    volumes = [float(x[5]) for x in window]
    price = closes[-1]
    ema = sum(closes[-min(50, len(closes)):]) / min(50, len(closes))
    lookback = closes[max(0, len(closes)-20)]
    change = ((price / lookback) - 1) * 100 if lookback else 0.0
    ranges = [h-l for h,l in zip(highs[-14:], lows[-14:])]
    atr_pct = (sum(ranges)/max(1,len(ranges))) / price * 100 if price else 0.0
    vol_avg = sum(volumes[-21:-1]) / max(1, len(volumes[-21:-1]))
    vol_ratio = volumes[-1] / vol_avg if vol_avg else 0.0
    if price > ema * 1.003 and change > 1.0: trend = "UPTREND"
    elif price < ema * 0.997 and change < -1.0: trend = "DOWNTREND"
    else: trend = "SIDEWAYS"
    volatility = "HIGH_VOL" if atr_pct >= 1.5 else ("LOW_VOL" if atr_pct < 0.45 else "NORMAL_VOL")
    rsi = signal.get("rsi")
    rsi_band = "unknown" if rsi is None else ("<30" if float(rsi)<30 else "30-40" if float(rsi)<40 else "40-50" if float(rsi)<50 else "50-60" if float(rsi)<60 else "60-70" if float(rsi)<70 else "70+")
    volume_band = "LOW" if vol_ratio < 0.8 else "NORMAL" if vol_ratio < 1.5 else "HIGH"
    return {"trend_regime":trend,"volatility_regime":volatility,"rsi_band":rsi_band,"volume_band":volume_band,"trend_change_20_pct":round(change,4),"atr_pct":round(atr_pct,4),"volume_ratio_context":round(vol_ratio,4)}

