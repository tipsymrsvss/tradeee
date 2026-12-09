import asyncio
import json
import math
import os
import re
import time
from typing import Any, Dict, List, Optional, Set

import ccxt.async_support as ccxt_async
import yaml

from registry import get_alert, get_strategy, send_telegram_text
from news_analysis import fetch_news, assess_symbol, apply_news_overlay


def load_config(path: str = "config.yaml") -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    if not isinstance(cfg, dict):
        raise ValueError("Configuration root must be a YAML mapping")

    return cfg


def load_seen_signals(path: str) -> Set[str]:
    if not path or not os.path.exists(path):
        return set()

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, list):
            return {str(item) for item in data if item}

        print(f"[WARN] Invalid state format in {path}")

    except Exception as exc:
        print(f"[WARN] Failed loading state file {path}: {exc}")

    return set()


def _state_timestamp(key: str) -> int:
    """
    Extract candle timestamp from a deduplication key.
    Supports the existing symbol:timeframe:strategy:timestamp:side format.
    """
    parts = str(key).rsplit(":", 2)

    if len(parts) >= 3:
        try:
            return int(parts[-2])
        except (TypeError, ValueError):
            pass

    match = re.search(r"(\d{10,})", str(key))
    return int(match.group(1)) if match else 0


def save_seen_signals(
    path: str,
    seen: Set[str],
    max_items: int = 8000,
) -> None:
    if not path:
        return

    try:
        max_items = max(1, int(max_items))
    except (TypeError, ValueError, OverflowError):
        max_items = 8000

    parent = os.path.dirname(path)

    if parent:
        os.makedirs(parent, exist_ok=True)

    # Keep the newest candle timestamps, not lexicographically newest keys.
    trimmed = sorted(
        {str(item) for item in seen},
        key=lambda item: (_state_timestamp(item), item),
    )[-max_items:]

    tmp_path = f"{path}.tmp"

    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(trimmed, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())

        os.replace(tmp_path, path)

    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def resolve_market_type(exchange_cfg: Dict[str, Any]) -> str:
    configured = str(exchange_cfg.get("market_type", "")).strip().upper()

    if configured:
        if configured not in ("SPOT", "FUTURES"):
            raise ValueError(
                f"Unsupported market_type: {configured}. Use SPOT or FUTURES."
            )
        return configured

    return "FUTURES" if exchange_cfg.get("only_swap", True) else "SPOT"


def build_exchange(
    exchange_cfg: Dict[str, Any],
    exchange_id: Optional[str] = None,
):
    market_type = resolve_market_type(exchange_cfg)

    exchange_id = (
        exchange_id
        or exchange_cfg.get("id")
        or (
            exchange_cfg.get("futures_id", "kucoinfutures")
            if market_type == "FUTURES"
            else "kucoin"
        )
    )

    if not hasattr(ccxt_async, exchange_id):
        raise ValueError(f"Unknown CCXT exchange: {exchange_id}")

    exchange_cls = getattr(ccxt_async, exchange_id)

    default_type = "swap" if market_type == "FUTURES" else "spot"

    return exchange_cls({
        "enableRateLimit": True,
        "options": {
            "defaultType": default_type,
        },
    })


async def fetch_with_retry_async(
    coro_factory,
    retries: int = 3,
    retry_delay_sec: float = 0.6,
):
    try:
        retries = max(1, int(retries))
    except (TypeError, ValueError, OverflowError):
        retries = 3

    try:
        retry_delay_sec = max(0.0, float(retry_delay_sec))
    except (TypeError, ValueError, OverflowError):
        retry_delay_sec = 0.6

    last_exc: Optional[Exception] = None

    for attempt in range(1, retries + 1):
        try:
            return await coro_factory()

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            last_exc = exc

            if attempt < retries:
                await asyncio.sleep(retry_delay_sec * attempt)

    if last_exc is not None:
        raise last_exc

    return None


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _extract_quote_volume(
    ticker: Dict[str, Any],
    market: Dict[str, Any],
) -> float:
    for key in ("quoteVolume", "turnover"):
        value = _safe_float(ticker.get(key))

        if value > 0:
            return value

    last_price = _safe_float(ticker.get("last"))
    base_volume = _safe_float(ticker.get("baseVolume"))
    contract_size = _safe_float(market.get("contractSize"), 1.0)

    if contract_size <= 0:
        contract_size = 1.0

    quote_volume = last_price * base_volume * contract_size

    if math.isfinite(quote_volume) and quote_volume > 0:
        return quote_volume

    return 0.0


async def get_candidate_symbols(
    exchange,
    exchange_cfg: Dict[str, Any],
    market_type: str = "swap",
) -> List[str]:

    quote = str(exchange_cfg.get("quote", "USDT")).upper()
    min_volume = _safe_float(
        exchange_cfg.get("min_quote_volume_24h", 0)
    )

    if min_volume < 0:
        raise ValueError("min_quote_volume_24h cannot be negative")

    market_type = str(market_type).lower()
    only_swap = market_type in ("swap", "futures")

    if market_type not in ("swap", "futures", "spot"):
        raise ValueError(f"Unsupported market type: {market_type}")

    max_symbols = exchange_cfg.get("max_symbols")

    if max_symbols is not None:
        max_symbols = _safe_int(max_symbols, -1)

        if max_symbols < 0:
            raise ValueError("max_symbols must be null or a non-negative integer")

    blacklist_cfg = exchange_cfg.get("blacklist", [])

    if not isinstance(blacklist_cfg, list):
        raise ValueError("exchange.blacklist must be a list")

    blacklist = {
        str(symbol).upper()
        for symbol in blacklist_cfg
    }

    retries = max(1, _safe_int(exchange_cfg.get("retries", 3), 3))
    retry_delay = max(
        0.0,
        _safe_float(exchange_cfg.get("retry_delay_sec", 0.6)),
    )

    markets = await fetch_with_retry_async(
        exchange.load_markets,
        retries=retries,
        retry_delay_sec=retry_delay,
    )

    if not isinstance(markets, dict):
        raise RuntimeError("Exchange returned an invalid market list")

    tickers: Dict[str, Any] = {}

    if exchange.has.get("fetchTickers"):
        try:
            result = await fetch_with_retry_async(
                exchange.fetch_tickers,
                retries=retries,
                retry_delay_sec=retry_delay,
            )

            if isinstance(result, dict):
                tickers = result

        except Exception as exc:
            print(
                "[WARN] fetch_tickers failed; "
                f"volume filtering may be incomplete: {exc}"
            )

    ranked: List[tuple[str, float]] = []
    seen_symbols: Set[str] = set()

    for symbol, market in markets.items():
        if not isinstance(market, dict):
            continue

        normalized_symbol = str(symbol).upper()

        if normalized_symbol in seen_symbols:
            continue

        if normalized_symbol in blacklist:
            continue

        if market.get("active") is False:
            continue

        if str(market.get("quote", "")).upper() != quote:
            continue

        if only_swap:
            if not market.get("swap"):
                continue

            if not market.get("linear"):
                continue

            if str(market.get("settle", "")).upper() != quote:
                continue

        else:
            if not market.get("spot"):
                continue

        ticker = tickers.get(symbol) or {}

        if not isinstance(ticker, dict):
            ticker = {}

        volume = _extract_quote_volume(ticker, market)

        if volume < min_volume:
            continue

        seen_symbols.add(normalized_symbol)
        ranked.append((str(symbol), volume))

    ranked.sort(key=lambda item: item[1], reverse=True)

    symbols = [symbol for symbol, _ in ranked]

    if max_symbols is not None:
        symbols = symbols[:max_symbols]

    return symbols


def dispatch_alerts(
    signals: List[Dict[str, Any]],
    alert_cfgs: List[Dict[str, Any]],
) -> bool:

    if not signals:
        return True

    active = [
        alert
        for alert in alert_cfgs
        if isinstance(alert, dict)
        and alert.get("enabled", True)
        and alert.get("name")
    ]

    if not active:
        print("[WARN] Signals found but no alert destination is enabled.")
        return False

    success = True

    for alert_cfg in active:
        name = str(alert_cfg["name"])

        try:
            sender = get_alert(name)
            sender(signals, alert_cfg)

        except Exception as exc:
            success = False
            print(f"[WARN] Alert {name} failed: {exc}")

    return success


def send_execution_log(
    scanner_cfg: Dict[str, Any],
    alert_cfgs: List[Dict[str, Any]],
    symbol_count: int,
    signal_count: int,
    elapsed_sec: float,
    errors: List[str],
    high_quality_count: int = 0,
    limited_count: int = 0,
) -> None:

    send_heartbeat = bool(scanner_cfg.get("send_heartbeat", True))
    log_errors = bool(scanner_cfg.get("log_errors_to_telegram", True))

    if not send_heartbeat and not (log_errors and errors):
        return

    tg_cfg = next(
        (
            alert
            for alert in alert_cfgs
            if isinstance(alert, dict)
            and alert.get("name") == "telegram"
            and alert.get("enabled", True)
        ),
        None,
    )

    if not tg_cfg:
        return

    token_env = tg_cfg.get("bot_token_env", "TELEGRAM_BOT_TOKEN")
    chat_env = tg_cfg.get("chat_id_env", "TELEGRAM_CHAT_ID")

    timeframe = scanner_cfg.get("timeframe", "15m")
    market_label = str(scanner_cfg.get("market_type", "MARKET")).upper()

    lines = [
        f"<b>{market_label} Scanner Log</b>",
        f"TF: <code>{timeframe}</code> | Symbols: <code>{symbol_count}</code>",
        (
            f"Signals: <code>{signal_count}</code> | "
            f"High: <code>{high_quality_count}</code> | "
            f"Limited: <code>{limited_count}</code>"
        ),
        f"Duration: <code>{elapsed_sec:.2f}s</code>",
    ]

    if signal_count == 0:
        lines.append("No valid setups in this scan.")

    if log_errors and errors:
        lines.append(f"Errors: <code>{len(errors)}</code>")

        for error in errors[:5]:
            safe_error = (
                str(error)
                .replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
            )
            lines.append(f"• <code>{safe_error[:140]}</code>")

    try:
        send_telegram_text(
            "\n".join(lines),
            bot_token_env=token_env,
            chat_id_env=chat_env,
            cfg=tg_cfg,
        )

    except Exception as exc:
        print(f"[WARN] Failed sending log to Telegram: {exc}")


def validate_ohlcv(ohlcv: List[list]) -> None:
    if not isinstance(ohlcv, list) or len(ohlcv) < 10:
        raise ValueError("Insufficient OHLCV data")

    previous_timestamp = -1

    for row in ohlcv:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            raise ValueError("Malformed OHLCV row")

        values = []

        for item in row[:6]:
            try:
                number = float(item)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("OHLCV contains a non-numeric value")

            if not math.isfinite(number):
                raise ValueError("OHLCV contains non-finite values")

            values.append(number)

        timestamp, open_price, high, low, close, volume = values

        if timestamp < 0 or not timestamp.is_integer():
            raise ValueError("OHLCV timestamp must be a non-negative integer")

        timestamp = int(timestamp)

        if timestamp <= previous_timestamp:
            raise ValueError("OHLCV timestamps are not strictly increasing")

        if min(open_price, high, low, close) <= 0:
            raise ValueError("OHLCV contains non-positive prices")

        if volume < 0:
            raise ValueError("OHLCV contains negative volume")

        if high < max(open_price, close, low):
            raise ValueError("OHLCV high is inconsistent")

        if low > min(open_price, close, high):
            raise ValueError("OHLCV low is inconsistent")

        previous_timestamp = timestamp


def _validate_signal(
    signal: Dict[str, Any],
    symbol: str,
    timeframe: str,
    strategy_name: str,
    market_type: str,
    closed_timestamps: Set[int],
) -> Dict[str, Any]:
    if not isinstance(signal, dict):
        raise ValueError(
            f"{strategy_name} returned a non-dictionary signal"
        )

    sig = dict(signal)

    required = (
        "side",
        "price",
        "stop_loss",
        "take_profit",
        "timestamp",
    )

    missing = [
        key for key in required
        if key not in sig or sig[key] is None
    ]

    if missing:
        raise ValueError(
            f"{strategy_name} returned incomplete signal: "
            f"{', '.join(missing)}"
        )

    side = str(sig["side"]).upper()

    if side not in ("LONG", "SHORT"):
        raise ValueError(
            f"{strategy_name} returned invalid side: {side}"
        )

    if market_type == "SPOT" and side == "SHORT":
        raise ValueError(
            f"{strategy_name} returned SHORT for a Spot market"
        )

    price, stop, target = (
        _safe_float(sig["price"], float("nan")),
        _safe_float(sig["stop_loss"], float("nan")),
        _safe_float(sig["take_profit"], float("nan")),
    )

    if not all(
        math.isfinite(value) and value > 0
        for value in (price, stop, target)
    ):
        raise ValueError(
            f"{strategy_name} returned invalid price levels"
        )

    if side == "LONG" and not stop < price < target:
        raise ValueError(
            f"{strategy_name} returned invalid LONG SL/TP geometry"
        )

    if side == "SHORT" and not target < price < stop:
        raise ValueError(
            f"{strategy_name} returned invalid SHORT SL/TP geometry"
        )

    raw_timestamp = _safe_float(sig["timestamp"], float("nan"))

    if (
        not math.isfinite(raw_timestamp)
        or raw_timestamp <= 0
        or not raw_timestamp.is_integer()
    ):
        raise ValueError(
            f"{strategy_name} returned an invalid signal timestamp"
        )

    candle_ts = int(raw_timestamp)

    if candle_ts not in closed_timestamps:
        raise ValueError(
            f"{strategy_name} signal timestamp does not match "
            "a closed candle"
        )

    sig.update({
        "side": side,
        "price": price,
        "stop_loss": stop,
        "take_profit": target,
        "timestamp": candle_ts,
        "market_type": market_type,
        "symbol": symbol,
        "timeframe": timeframe,
        "strategy": strategy_name,
    })

    return sig


async def run_from_config_async(
    config_path: str = "config.yaml",
) -> List[Dict[str, Any]]:

    started_at = time.perf_counter()

    cfg = load_config(config_path)

    exchange_cfg = cfg.get("exchange", {}) or {}
    scanner_cfg = cfg.get("scanner", {}) or {}
    alert_cfgs = cfg.get("alerts", []) or []
    news_cfg = cfg.get("news", {}) or {}

    if not isinstance(exchange_cfg, dict):
        raise ValueError("exchange configuration must be a mapping")

    if not isinstance(scanner_cfg, dict):
        raise ValueError("scanner configuration must be a mapping")

    if not isinstance(alert_cfgs, list):
        raise ValueError("alerts configuration must be a list")

    if not isinstance(news_cfg, dict):
        raise ValueError("news configuration must be a mapping")

    market_type = resolve_market_type(exchange_cfg)
    scanner_cfg = dict(scanner_cfg)
    scanner_cfg["market_type"] = market_type

    timeframe = str(scanner_cfg.get("timeframe", "15m"))
    htf_timeframe = str(scanner_cfg.get("htf_timeframe", "1h") or "")

    if not timeframe:
        raise ValueError("scanner.timeframe cannot be empty")

    if htf_timeframe == timeframe:
        raise ValueError("HTF timeframe must differ from the base timeframe")

    ohlcv_limit = _safe_int(scanner_cfg.get("ohlcv_limit", 220), 220)
    htf_limit = _safe_int(scanner_cfg.get("htf_limit", 120), 120)

    if ohlcv_limit < 110:
        raise ValueError("ohlcv_limit must be at least 110")

    if htf_timeframe and htf_limit < 55:
        raise ValueError("htf_limit must be at least 55")

    state_file = str(
        scanner_cfg.get("state_file", "seen_signals.json")
    )

    concurrency = max(
        1,
        _safe_int(exchange_cfg.get("concurrency", 5), 5),
    )

    delay_sec = max(
        0.0,
        _safe_float(exchange_cfg.get("delay_sec", 0.12)),
    )

    retries = max(
        1,
        _safe_int(exchange_cfg.get("retries", 3), 3),
    )

    retry_delay = max(
        0.0,
        _safe_float(exchange_cfg.get("retry_delay_sec", 0.6)),
    )

    max_limited = max(
        0,
        _safe_int(scanner_cfg.get("max_limited_signals_per_run", 3), 3),
    )

    max_seen = max(
        1,
        _safe_int(scanner_cfg.get("max_seen_signals", 8000), 8000),
    )

    seen_signals = load_seen_signals(state_file)

    strategy_entries = []

    strategies_cfg = scanner_cfg.get("strategies", [])

    if not isinstance(strategies_cfg, list):
        raise ValueError("scanner.strategies must be a list")

    for entry in strategies_cfg:
        if not isinstance(entry, dict):
            continue

        name = entry.get("name")

        if not name:
            continue

        params = entry.get("params", {}) or {}

        if not isinstance(params, dict):
            raise ValueError(
                f"Strategy params must be a mapping: {name}"
            )

        # The exchange configuration is authoritative.
        params = dict(params)
        params["market_type"] = market_type

        strategy_entries.append(
            (str(name), get_strategy(str(name)), params)
        )

    if not strategy_entries:
        raise ValueError(
            "No valid strategies configured under scanner.strategies"
        )

    news_enabled = bool(news_cfg.get("enabled", True))

    if news_enabled:
        try:
            news_items, news_status = fetch_news()
            if not isinstance(news_items, list):
                news_items = []
        except Exception as exc:
            news_items, news_status = [], f"error: {exc}"
            print(f"[WARN] News fetch failed: {exc}")
    else:
        news_items, news_status = [], "disabled"

    print(f"[NEWS] status={news_status} items={len(news_items)}")

    exchange = build_exchange(exchange_cfg)

    emitted: List[Dict[str, Any]] = []
    errors: List[str] = []
    symbols: List[str] = []
    processed_count = 0

    sem = asyncio.Semaphore(concurrency)

    try:
        symbols = await get_candidate_symbols(
            exchange,
            exchange_cfg,
            market_type=(
                "swap" if market_type == "FUTURES" else "spot"
            ),
        )

        if not symbols:
            raise RuntimeError(
                f"No eligible {market_type} markets found. "
                "Check exchange, quote, market filters and volume settings."
            )

        print(
            f"[INFO] Loaded {len(symbols)} eligible "
            f"{market_type} symbols."
        )

        async def process_symbol(symbol: str) -> None:
            nonlocal processed_count

            try:
                async with sem:
                    ohlcv = await fetch_with_retry_async(
                        lambda s=symbol: exchange.fetch_ohlcv(
                            s,
                            timeframe=timeframe,
                            limit=ohlcv_limit,
                        ),
                        retries=retries,
                        retry_delay_sec=retry_delay,
                    )

                    if not ohlcv:
                        raise ValueError("No base timeframe OHLCV data")

                    validate_ohlcv(ohlcv)

                    # Strategies use ohlcv[:-1], so the final row is
                    # deliberately treated as the currently forming candle.
                    closed_timestamps = {
                        int(float(row[0]))
                        for row in ohlcv[:-1]
                    }

                    htf_ohlcv: Optional[List[list]] = None

                    if htf_timeframe:
                        htf_ohlcv = await fetch_with_retry_async(
                            lambda s=symbol: exchange.fetch_ohlcv(
                                s,
                                timeframe=htf_timeframe,
                                limit=htf_limit,
                            ),
                            retries=retries,
                            retry_delay_sec=retry_delay,
                        )

                        if not htf_ohlcv:
                            raise ValueError("No HTF OHLCV data")

                        validate_ohlcv(htf_ohlcv)

                    try:
                        news_assessment = assess_symbol(
                            symbol,
                            news_items,
                            enabled=news_enabled,
                        )
                    except Exception as exc:
                        raise RuntimeError(
                            f"News assessment failed: {exc}"
                        ) from exc

                    for strat_name, strat_fn, strat_params in strategy_entries:
                        try:
                            raw_signal = strat_fn(
                                symbol,
                                ohlcv,
                                timeframe,
                                htf_ohlcv,
                                htf_timeframe,
                                strat_params,
                            )

                            if not raw_signal:
                                continue

                            sig = _validate_signal(
                                raw_signal,
                                symbol,
                                timeframe,
                                strat_name,
                                market_type,
                                closed_timestamps,
                            )

                            overlaid = apply_news_overlay(
                                sig,
                                news_assessment,
                                news_cfg,
                            )

                            if not overlaid:
                                continue

                            if not isinstance(overlaid, dict):
                                raise ValueError(
                                    "News overlay returned an invalid signal"
                                )

                            sig = overlaid

                            # Revalidate critical fields after the news overlay.
                            sig = _validate_signal(
                                sig,
                                symbol,
                                timeframe,
                                strat_name,
                                market_type,
                                closed_timestamps,
                            )

                            side = sig["side"]
                            candle_ts = sig["timestamp"]

                            dedup_key = (
                                f"{symbol}:{timeframe}:"
                                f"{strat_name}:{candle_ts}:{side}"
                            )

                            if dedup_key in seen_signals:
                                continue

                            sig["_dedup_key"] = dedup_key
                            emitted.append(sig)

                        except Exception as exc:
                            msg = f"{symbol}/{strat_name}: {exc}"
                            errors.append(msg)
                            print(f"[WARN] {msg}")

                    processed_count += 1

            except asyncio.CancelledError:
                raise

            except Exception as exc:
                msg = f"{symbol}: {exc}"
                errors.append(msg)
                print(f"[WARN] {msg}")

            # Delay after releasing the semaphore so one sleeping task
            # does not occupy a network-concurrency slot.
            if delay_sec > 0:
                await asyncio.sleep(delay_sec)

        await asyncio.gather(
            *(process_symbol(symbol) for symbol in symbols)
        )

        high_quality = [
            signal
            for signal in emitted
            if str(signal.get("quality", "HIGH")).upper() == "HIGH"
        ]

        limited = [
            signal
            for signal in emitted
            if str(signal.get("quality", "")).upper() == "LIMITED"
        ]

        # Keep the strongest LIMITED signals only.
        limited.sort(
            key=lambda signal: _safe_float(
                signal.get("confidence_score")
            ),
            reverse=True,
        )

        selected = high_quality + limited[:max_limited]

        # Remove internal fields before sending notifications.
        selected_keys = []

        for signal in selected:
            key = signal.pop("_dedup_key", None)

            if key:
                selected_keys.append(key)

        emitted = selected

        delivered = dispatch_alerts(
            emitted,
            alert_cfgs,
        )

        # Mark signals as seen only after all enabled destinations succeed.
        if delivered:
            seen_signals.update(selected_keys)
        elif emitted:
            print(
                "[WARN] At least one alert destination failed. "
                "Selected signals were not marked as seen."
            )

        save_seen_signals(
            state_file,
            seen_signals,
            max_items=max_seen,
        )

    finally:
        try:
            await exchange.close()
        except Exception as exc:
            print(f"[WARN] Exchange close failed: {exc}")

    elapsed = time.perf_counter() - started_at

    high_count = sum(
        1 for signal in emitted
        if str(signal.get("quality", "HIGH")).upper() == "HIGH"
    )

    limited_count = sum(
        1 for signal in emitted
        if str(signal.get("quality", "")).upper() == "LIMITED"
    )

    print(
        f"[INFO] Scanned {processed_count}/{len(symbols)} symbols | "
        f"Signals: {len(emitted)} | "
        f"Errors: {len(errors)} | "
        f"Time: {elapsed:.2f}s"
    )

    send_execution_log(
        scanner_cfg=scanner_cfg,
        alert_cfgs=alert_cfgs,
        symbol_count=processed_count,
        signal_count=len(emitted),
        elapsed_sec=elapsed,
        high_quality_count=high_count,
        limited_count=limited_count,
        errors=errors,
    )

    return emitted


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Scan all configured exchange markets"
    )

    parser.add_argument(
        "--config",
        default="config.yaml",
        help="YAML scanner configuration",
    )

    args = parser.parse_args()

    asyncio.run(run_from_config_async(args.config))


if __name__ == "__main__":
    main()
