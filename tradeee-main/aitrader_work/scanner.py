import asyncio
import json
import math
import os
import time
from typing import Any, Dict, List, Optional, Set, Tuple
import ccxt.async_support as ccxt_async
import yaml

from registry import get_alert, get_strategy, send_telegram_text
from news_analysis import fetch_news, assess_symbol, apply_news_overlay


_TF_MS = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}
_MAX_LAST_FIRE = 20_000
_MAX_SEEN = 20_000


def _tf_ms(tf: str) -> int:
    try:
        return int(tf[:-1]) * _TF_MS[tf[-1]]
    except (ValueError, KeyError, IndexError):
        return 900_000


def load_config(path: str = "config.yaml") -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_seen_signals(path: str) -> Tuple[Set[str], Dict[str, int]]:
    if not path or not os.path.exists(path):
        return set(), {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return {str(item) for item in data}, {}
        if isinstance(data, dict):
            seen = {str(x) for x in data.get("seen", []) or []}
            last_fire: Dict[str, int] = {}
            for k, v in (data.get("last_fire") or {}).items():
                try:
                    last_fire[str(k)] = int(v)
                except (TypeError, ValueError):
                    continue
            return seen, last_fire
    except Exception as exc:
        print(f"[WARN] Failed loading state file {path}: {exc}")
    return set(), {}


def save_seen_signals(path: str, seen: Set[str], last_fire: Dict[str, int]) -> None:
    if not path:
        return
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    trimmed_seen = sorted(seen)[-_MAX_SEEN:]
    if len(last_fire) > _MAX_LAST_FIRE:
        items = sorted(last_fire.items(), key=lambda x: x[1])[-_MAX_LAST_FIRE:]
        last_fire = dict(items)
    payload = {"seen": trimmed_seen, "last_fire": dict(last_fire)}
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def build_exchange(exchange_cfg: Dict[str, Any], exchange_id: Optional[str] = None):
    exchange_id = exchange_id or exchange_cfg.get("id") or exchange_cfg.get("futures_id", "kucoinfutures")
    exchange_cls = getattr(ccxt_async, exchange_id)
    return exchange_cls({"enableRateLimit": True})


async def fetch_with_retry_async(coro_factory, retries: int = 3, retry_delay_sec: float = 0.6):
    last_exc: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            return await coro_factory()
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                await asyncio.sleep(retry_delay_sec * attempt)
    if last_exc is not None:
        raise last_exc
    return None


def _extract_quote_volume(ticker: Dict[str, Any], market: Dict[str, Any]) -> float:
    for key in ("quoteVolume", "turnover"):
        val = ticker.get(key)
        if val is not None:
            try:
                fval = float(val)
                if math.isfinite(fval) and fval > 0:
                    return fval
            except (TypeError, ValueError):
                pass
    last_price = ticker.get("last")
    base_vol = ticker.get("baseVolume")
    if last_price is not None and base_vol is not None:
        try:
            cs = float(market.get("contractSize") or 1.0)
            qvol = float(last_price) * float(base_vol) * cs
            if math.isfinite(qvol) and qvol > 0:
                return qvol
        except (TypeError, ValueError):
            pass
    return 0.0


async def get_candidate_symbols(exchange, exchange_cfg: Dict[str, Any], market_type: str = "swap") -> List[str]:
    quote = exchange_cfg.get("quote", "USDT")
    min_vol = float(exchange_cfg.get("min_quote_volume_24h", 0))
    only_swap = market_type == "swap"
    max_symbols = exchange_cfg.get("max_symbols")
    blacklist = {str(s).upper() for s in exchange_cfg.get("blacklist", [])}
    retries = int(exchange_cfg.get("retries", 3))
    retry_delay = float(exchange_cfg.get("retry_delay_sec", 0.6))

    markets = await fetch_with_retry_async(exchange.load_markets, retries=retries, retry_delay_sec=retry_delay)
    tickers: Dict[str, Any] = {}
    if exchange.has.get("fetchTickers"):
        try:
            tickers = await fetch_with_retry_async(exchange.fetch_tickers, retries=retries, retry_delay_sec=retry_delay) or {}
        except Exception as exc:
            print(f"[WARN] fetch_tickers failed, fallback to market volume: {exc}")
            tickers = {}

    ranked: List[Tuple[str, float]] = []
    for symbol, market in (markets or {}).items():
        if symbol.upper() in blacklist:
            continue
        if market.get("active") is False:
            continue
        if market.get("quote") != quote:
            continue
        if only_swap:
            if not market.get("swap") or not market.get("linear"):
                continue
            if market.get("settle") != quote:
                continue
        else:
            if not market.get("spot"):
                continue
        ticker = tickers.get(symbol) or {}
        vol_quote = _extract_quote_volume(ticker, market)
        if vol_quote >= min_vol:
            ranked.append((symbol, vol_quote))

    ranked.sort(key=lambda item: item[1], reverse=True)
    symbols = [symbol for symbol, _ in ranked]
    if max_symbols is not None:
        return symbols[: int(max_symbols)]
    return symbols


def dispatch_alerts(signals: List[Dict[str, Any]], alert_cfgs: List[Dict[str, Any]]) -> bool:
    if not signals:
        return True
    active = [a for a in alert_cfgs if a.get("enabled", True) and a.get("name")]
    if not active:
        print("[WARN] Signals found but no alert destination is enabled.")
        return False
    success = True
    for alert_cfg in active:
        name = alert_cfg["name"]
        try:
            get_alert(name)(signals, alert_cfg)
        except Exception as exc:
            success = False
            print(f"[WARN] Alert {name} failed: {exc}")
    return success


def send_execution_log(scanner_cfg, alert_cfgs, symbol_count, signal_count,
                       elapsed_sec, errors, high_quality_count=0, limited_count=0):
    send_heartbeat = bool(scanner_cfg.get("send_heartbeat", True))
    log_errors = bool(scanner_cfg.get("log_errors_to_telegram", True))
    if not send_heartbeat and not (log_errors and errors):
        return
    tg_cfg = next((a for a in alert_cfgs if a.get("name") == "telegram" and a.get("enabled", True)), None)
    if not tg_cfg:
        return
    token_env = tg_cfg.get("bot_token_env", "TELEGRAM_BOT_TOKEN")
    chat_env = tg_cfg.get("chat_id_env", "TELEGRAM_CHAT_ID")
    timeframe = scanner_cfg.get("timeframe", "15m")
    market_label = str(scanner_cfg.get("market_type", "MARKET")).upper()
    lines = [
        f"<b>{market_label} Scanner Log</b>",
        f"TF: <code>{timeframe}</code> | Symbols: <code>{symbol_count}</code>",
        f"Signals: <code>{signal_count}</code> | High: <code>{high_quality_count}</code> | Limited: <code>{limited_count}</code>",
        f"Duration: <code>{elapsed_sec:.2f}s</code>",
    ]
    if signal_count == 0:
        lines.append("No valid setups in this scan.")
    if log_errors and errors:
        lines.append(f"Errors: <code>{len(errors)}</code>")
        for err in errors[:5]:
            lines.append(f"• <code>{err[:140]}</code>")
    try:
        send_telegram_text("\n".join(lines), bot_token_env=token_env, chat_id_env=chat_env, cfg=tg_cfg)
    except Exception as exc:
        print(f"[WARN] Failed sending log to Telegram: {exc}")


async def run_from_config_async(config_path: str = "config.yaml") -> List[Dict[str, Any]]:
    started_at = time.perf_counter()
    cfg = load_config(config_path)
    exchange_cfg = cfg.get("exchange", {})
    scanner_cfg = cfg.get("scanner", {})
    scanner_cfg["market_type"] = str(exchange_cfg.get(
        "market_type",
        "FUTURES" if exchange_cfg.get("only_swap", True) else "SPOT"
    )).upper()
    alert_cfgs = cfg.get("alerts", [])
    news_cfg = cfg.get("news", {}) or {}

    exchange = build_exchange(exchange_cfg)
    emitted: List[Dict[str, Any]] = []
    errors: List[str] = []
    symbols: List[str] = []
    sem = asyncio.Semaphore(max(1, int(exchange_cfg.get("concurrency", 5))))

    try:
        news_items, news_status = fetch_news() if news_cfg.get("enabled", True) else ([], "disabled")
        print(f"[NEWS] status={news_status} items={len(news_items)}")

        timeframe = scanner_cfg.get("timeframe", "15m")
        htf_timeframe = scanner_cfg.get("htf_timeframe", "1h")
        ohlcv_limit = int(scanner_cfg.get("ohlcv_limit", 220))
        htf_limit = int(scanner_cfg.get("htf_limit", 120))
        state_file = scanner_cfg.get("state_file", "seen_signals.json")
        delay_sec = float(exchange_cfg.get("delay_sec", 0.12))
        retries = int(exchange_cfg.get("retries", 3))
        retry_delay = float(exchange_cfg.get("retry_delay_sec", 0.6))
        cooldown_ms = int(scanner_cfg.get("cooldown_bars", 8)) * _tf_ms(timeframe)

        seen_signals, last_fire = load_seen_signals(state_file)
        strategy_entries = []
        for entry in scanner_cfg.get("strategies", []):
            name = entry.get("name")
            if not name:
                continue
            params = entry.get("params", {}) or {}
            if not isinstance(params, dict):
                raise ValueError(f"Strategy params must be a mapping: {name}")
            strategy_entries.append((name, get_strategy(name), params))
        if not strategy_entries:
            raise ValueError("No valid strategies configured under scanner.strategies")

        symbols = await get_candidate_symbols(
            exchange, exchange_cfg,
            market_type="swap" if (scanner_cfg["market_type"] == "FUTURES" or exchange_cfg.get("only_swap")) else "spot",
        )

        async def process_symbol(symbol: str) -> None:
            async with sem:
                try:
                    ohlcv = await fetch_with_retry_async(
                        lambda s=symbol: exchange.fetch_ohlcv(s, timeframe=timeframe, limit=ohlcv_limit),
                        retries=retries, retry_delay_sec=retry_delay,
                    )
                    if not ohlcv:
                        return
                    htf_ohlcv = None
                    if htf_timeframe:
                        htf_ohlcv = await fetch_with_retry_async(
                            lambda s=symbol: exchange.fetch_ohlcv(s, timeframe=htf_timeframe, limit=htf_limit),
                            retries=retries, retry_delay_sec=retry_delay,
                        )
                    if len(ohlcv) < 10 or any(len(row) < 6 for row in ohlcv):
                        return
                    if any(float(row[2]) < float(row[3]) for row in ohlcv):
                        raise ValueError("Malformed OHLCV: high below low")

                    for strat_name, strat_fn, strat_params in strategy_entries:
                        sig = strat_fn(symbol, ohlcv, timeframe, htf_ohlcv, htf_timeframe, strat_params)
                        if not sig:
                            continue
                        news_assessment = assess_symbol(symbol, news_items, enabled=news_cfg.get("enabled", True))
                        sig = apply_news_overlay(sig, news_assessment, news_cfg)
                        if not sig:
                            continue
                        required = ("side", "price", "stop_loss", "take_profit", "timestamp")
                        if any(k not in sig for k in required):
                            raise ValueError(f"{strat_name} returned an incomplete signal")
                        if sig["side"] not in ("LONG", "SHORT"):
                            raise ValueError(f"{strat_name} returned invalid side: {sig['side']}")
                        price, stop, target = map(float, (sig["price"], sig["stop_loss"], sig["take_profit"]))
                        if not all(math.isfinite(x) and x > 0 for x in (price, stop, target)):
                            raise ValueError(f"{strat_name} returned invalid price levels")
                        if sig["side"] == "LONG" and not stop < price < target:
                            raise ValueError(f"{strat_name} returned invalid LONG SL/TP geometry")
                        if sig["side"] == "SHORT" and not target < price < stop:
                            raise ValueError(f"{strat_name} returned invalid SHORT SL/TP geometry")

                        candle_ts = int(sig.get("timestamp", ohlcv[-1][0]))
                        side = sig["side"]
                        dedup_key = f"{symbol}:{timeframe}:{strat_name}:{candle_ts}:{side}"
                        cooldown_key = f"{symbol}:{timeframe}:{strat_name}:{side}"

                        if candle_ts - last_fire.get(cooldown_key, 0) < cooldown_ms:
                            continue
                        if dedup_key in seen_signals:
                            continue

                        sig["_dedup_key"] = dedup_key
                        sig["_cooldown_key"] = cooldown_key
                        emitted.append(sig)
                except Exception as exc:
                    msg = f"{symbol}: {exc}"
                    errors.append(msg)
                    print(f"[WARN] {msg}")
                finally:
                    if delay_sec > 0:
                        await asyncio.sleep(delay_sec)

        await asyncio.gather(*(process_symbol(sym) for sym in symbols))

        high_quality = [x for x in emitted if x.get("quality", "HIGH") == "HIGH"]
        limited = [x for x in emitted if x.get("quality") == "LIMITED"]
        high_quality.sort(key=lambda x: float(x.get("confidence_score", 0)), reverse=True)
        limited.sort(key=lambda x: float(x.get("confidence_score", 0)), reverse=True)
        max_high = max(0, int(scanner_cfg.get("max_high_signals_per_run", 15)))
        max_limited = max(0, int(scanner_cfg.get("max_limited_signals_per_run", 3)))
        emitted = high_quality[:max_high] + limited[:max_limited]

        selected_keys = []
        selected_cooldowns = []
        for signal in emitted:
            key = signal.pop("_dedup_key", None)
            ck = signal.pop("_cooldown_key", None)
            if key:
                selected_keys.append(key)
            if ck:
                selected_cooldowns.append((ck, int(signal.get("timestamp", 0))))

        delivered = dispatch_alerts(emitted, alert_cfgs)
        if delivered:
            seen_signals.update(selected_keys)
            for ck, ts in selected_cooldowns:
                last_fire[ck] = ts
        else:
            print("[WARN] Selected signals not marked as seen because at least one alert destination failed.")
        save_seen_signals(state_file, seen_signals, last_fire)

    except Exception as exc:
        err_msg = f"scanner.py crashed: {exc}"
        print(f"[ERROR] {err_msg}")
        errors.append(err_msg)
        try:
            send_execution_log(
                scanner_cfg=scanner_cfg, alert_cfgs=alert_cfgs, symbol_count=len(symbols),
                signal_count=0, elapsed_sec=time.perf_counter() - started_at,
                errors=errors,
            )
        except Exception:
            pass
        raise
    finally:
        await exchange.close()

    elapsed = time.perf_counter() - started_at
    print(f"[INFO] Scanned {len(symbols)} symbols | Signals: {len(emitted)} | Errors: {len(errors)} | Time: {elapsed:.2f}s")
    send_execution_log(
        scanner_cfg=scanner_cfg, alert_cfgs=alert_cfgs, symbol_count=len(symbols),
        signal_count=len(emitted), elapsed_sec=elapsed,
        high_quality_count=sum(1 for x in emitted if x.get("quality", "HIGH") == "HIGH"),
        limited_count=sum(1 for x in emitted if x.get("quality") == "LIMITED"),
        errors=errors,
    )
    return emitted


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Scan all configured exchange markets")
    parser.add_argument("--config", default="config.yaml", help="YAML scanner configuration")
    args = parser.parse_args()
    asyncio.run(run_from_config_async(args.config))


if __name__ == "__main__":
    main()
