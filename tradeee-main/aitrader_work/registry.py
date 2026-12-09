@register_strategy("daily_pullback")
def daily_pullback(symbol: str, ohlcv: List[list], timeframe: str,
                   htf_ohlcv: Optional[List[list]], htf_timeframe: str,
                   params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Buy the dip strategy for Daily timeframe in a strong bull market."""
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
    highs = [float(x[2]) for x in bars]
    lows = [float(x[3]) for x in bars]
    volumes = [float(x[5]) for x in bars]
    price = closes[-1]
    
    fast = compute_ema(closes, fast_n)
    slow = compute_ema(closes, slow_n)
    trend = compute_ema(closes, trend_n)
    rsi = compute_rsi(closes, rsi_n)
    atr = compute_atr(bars, atr_n)
    
    if not fast or not slow or len(trend) < 2 or rsi is None or not atr or atr <= 0:
        return None

    # فیلتر روند صعودی بزرگ
    if not (price > trend[-1] and fast[-1] > slow[-1] > trend[-1]):
        return None

    # فیلتر اصلاح (RSI باید بین 35 تا 50 باشه که یعنی سکه خسته شده)
    if not (35 <= rsi <= 50):
        return None
        
    # فیلتر برخورد به حمایت (قیمت باید به EMA50 نزدیک باشه)
    if price > (slow[-1] * 1.03): # حداکثر 3% بالاتر از EMA50
        return None
        
    # کندل تاییدیه صعودی (کندل سبز)
    if closes[-1] <= bars[-1][1]: # open price
        return None

    # تعریف حد ضرر و هدف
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
        "timestamp": bars[-1][0], "confidence_score": 85, "max_score": 100,
        "quality": "HIGH", "suggested_risk_multiplier": 1.0,
        "score_breakdown": {"pullback_setup": 100},
        "reason": f"Daily Pullback: Trend Up + RSI {rsi:.1f} + Touch EMA50",
    }
