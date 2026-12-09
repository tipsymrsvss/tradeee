
import asyncio
import 
import asyncio
import json
import math
import os
import time
from typing import Any, Dict, List, Optional, Set

import ccxt.async_support as ccxt_async
import yaml

from registry import get_alert, get_strategy, send_telegram_text
from news_analysis import fetch_news, assess_symbol, apply_news_overlay


def load_config(path: str = "config.yaml") -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as file:
        config = yaml.safe_load(file) or {}

    if not isinstance(config, dict):
        raise ValueError(f"Invalid configuration file: {path}")

    return config


def load_seen_signals(path: str) -> Set[str]:
    if not path or not os.path.exists(path):
        return set()

    try:
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)

        if isinstance(data, list):
            return {str(item) for item in data}

        print(f"[WARN] Invalid state format in {path}")

    except Exception as exc:
        print(f"[WARN] Failed loading state file {path}: {exc}")

    return set()


def _signal_timestamp(key: str) -> int:
    try:
        return int(key.split(":")[-2])
    except (ValueError, IndexError):
        return 0


def save_seen_signals(
    path: str,
    seen: Set[str],
    max_items: int = 8000,
) -> None:
    if not path:
        return

    if max_items <= 0:
        raise ValueError("max_items must be greater than zero")

    parent = os.path.dirname(path)

    if parent:
        os.makedirs(parent, exist_ok=True)

    # Keep the most recent signal timestamps instead of sorting by symbol.
    trimmed = sorted(
        seen,
        key=lambda item: (_signal_timestamp(item), item),
    )[-max_items:]

    tmp_path = f"{path}.tmp"

    try:
        with open(tmp_path, "w", encoding="utf-8") as file:
            json.dump(
                trimmed,
                file,
                ensure_ascii=False,
                indent=2,
            )
            file.flush()
            os.fsync(file.fileno())

        os.replace(tmp_path, path)

    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def build_exchange(
    exchange_cfg: Dict[str, Any],
    exchange_id: Optional[str] = None,
):
    exchange_id = (
        exchange_id
        or exchange_cfg.get("id")
        or exchange_cfg.get("futures_id")
        or "kucoinfutures"
    )

    exchange_cls = getattr(ccxt_async, exchange_id, None)

    if exchange_cls is None:
        raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")

    options = {
        "enableRateLimit": True,
    }

    configured_options = exchange_cfg.get("options")

    if isinstance(configured_options, dict):
        options["options"] = configured_options.copy()

    return exchange_cls(options)


async def fetch_with_retry_async(
    coro_factory,
    retries: int = 3,
    retry_delay_sec: float = 0.6,
):
    retries = max(1, int(retries))
    retry_delay_sec = max(0.0, float(retry_delay_sec))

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


def _extract_quote_volume(
    ticker: Dict[str, Any],
    market: Dict[str, Any],
) -> float:
    for key in ("quoteVolume", "turnover"):

        value = ticker.get(key)

        if value is None:
            continue

        try:
            number = float(value)

            if math.isfinite(number) and number > 0:
                return number

        except (TypeError, ValueError, OverflowError):
            pass

    last_price = ticker.get("last")
    base_volume = ticker.get("baseVolume")

    if last_price is not None and base_volume is not None:
        try:
            contract_size = float(market.get("contractSize") or 1.0)

            quote_volume = (
                float(last_price)
                * float(base_volume)
                * contract_size
            )

            if math.isfinite(quote_volume) and quote_volume > 0:
                return quote_volume

        except (TypeError, ValueError, OverflowError):
            pass

    return 0.0


async def get_candidate_symbols(
    exchange,
    exchange_cfg: Dict[str, Any],
    market_type: str = "swap",
) -> List[str]:

    quote = str(exchange_cfg.get("quote", "USDT")).upper()

    min_vol = float(
        exchange_cfg.get("min_quote_volume_24h", 0)
    )

    if not math.isfinite(min_vol) or min_vol < 0:
        raise ValueError("min_quote_volume_24h must be non-negative")

    market_type = str(market_type).lower()

    if market_type not in ("spot", "swap"):
        raise ValueError("market_type must be spot or swap")

    only_swap = market_type == "swap"

    max_symbols = exchange_cfg.get("max_symbols")

    if max_symbols is not None:
        max_symbols = int(max_symbols)

        if max_symbols < 1:
            raise ValueError(
                "max_symbols must be null or a positive integer"
            )

    blacklist = {
        str(symbol).upper()
        for symbol in exchange_cfg.get("blacklist", [])
    }

    retries = max(1, int(exchange_cfg.get("retries", 3)))
    retry_delay = max(
        0.0,
        float(exchange_cfg.get("retry_delay_sec", 0.6)),
    )

    markets = await fetch_with_retry_async(
        exchange.load_markets,
        retries=retries,
        retry_delay_sec=retry_delay,
    )

    if not isinstance(markets, dict) or not markets:
        raise RuntimeError("Exchange returned an empty market list")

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
                f"using available market volume data: {exc}"
            )

    ranked: List[tuple[str, float]] = []

    for symbol, market in markets.items():

        if not isinstance(market, dict):
            continue

        if symbol.upper() in blacklist:
            continue

        if market.get("active") is False:
            continue

        if str(market.get("quote") or "").upper() != quote:
            continue

        if only_swap:
            if not market.get("swap") or not market.get("linear"):
                continue

            if str(market.get("settle") or "").upper() != quote:
                continue

        else:
            if not market.get("spot"):
                continue

        ticker = tickers.get(symbol) or {}

        if not isinstance(ticker, dict):
            ticker = {}

        quote_volume = _extract_quote_volume(ticker, market)

        if quote_volume >= min_vol:
            ranked.append((symbol, quote_volume))

    ranked.sort(
        key=lambda item: item[1],
        reverse=True,
    )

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
        if alert.get("enabled", True) and alert.get("name")
    ]

    if not active:
        print(
            "[WARN] Signals found but no alert destination is enabled."
        )
        return False

    success = True

    for alert_cfg in active:

        name = alert_cfg["name"]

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

    send_heartbeat = bool(
        scanner_cfg.get("send_heartbeat", True)
    )

    log_errors = bool(
        scanner_cfg.get("log_errors_to_telegram", True)
    )

    if not send_heartbeat and not (log_errors and errors):
        return

    telegram_cfg = next(
        (
            alert
            for alert in alert_cfgs
            if alert.get("name") == "telegram"
            and alert.get("enabled", True)
        ),
        None,
    )

    if not telegram_cfg:
        return

    token_env = telegram_cfg.get(
        "bot_token_env",
        "TELEGRAM_BOT_TOKEN",
    )

    chat_env = telegram_cfg.get(
        "chat_id_env",
        "TELEGRAM_CHAT_ID",
    )

    timeframe = scanner_cfg.get("timeframe", "15m")

    market_label = str(
        scanner_cfg.get("market_type", "MARKET")
    ).upper()

    # Plain text: send_telegram_text uses plain-text Telegram messages.
    lines = [
        f"{market_label} Scanner Log",
        f"TF: {timeframe} | Symbols: {symbol_count}",
        (
            f"Signals: {signal_count} | "
            f"High: {high_quality_count} | "
            f"Limited: {limited_count}"
        ),
        f"Duration: {elapsed_sec:.2f}s",
    ]

    if signal_count == 0:
        lines.append("No valid setups in this scan.")

    if log_errors and errors:
        lines.append(f"Errors: {len(errors)}")

        for error in errors[:5]:
            lines.append(f"- {error[:140]}")

    try:
        send_telegram_text(
            "\n".join(lines),
            bot_token_env=token_env,
            chat_id_env=chat_env,
            cfg=telegram_cfg,
        )

    except Exception as exc:
        print(f"[WARN] Failed sending log to Telegram: {exc}")


def _validate_signal(
    signal: Dict[str, Any],
    strategy_name: str,
    market_type: str,
) -> None:

    if not isinstance(signal, dict):
        raise ValueError(
            f"{strategy_name} returned a non-dictionary signal"
        )

    required = (
        "side",
        "price",
        "stop_loss",
        "take_profit",
        "timestamp",
    )

    missing = [
        key for key in required
        if key not in signal
    ]

    if missing:
        raise ValueError(
            f"{strategy_name} returned an incomplete signal: {missing}"
        )

    side = str(signal["side"]).upper()

    if side not in ("LONG", "SHORT"):
        raise ValueError(
            f"{strategy_name} returned invalid side: {side}"
        )

    if market_type == "SPOT" and side == "SHORT":
        raise ValueError(
            f"{strategy_name} returned SHORT for a SPOT market"
        )

    try:
        price, stop, target = map(
            float,
            (
                signal["price"],
                signal["stop_loss"],
                signal["take_profit"],
            ),
        )

    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(
            f"{strategy_name} returned non-numeric price levels"
        ) from exc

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

    calculated_rr = (
        abs(target - price) / abs(price - stop)
    )

    if not math.isfinite(calculated_rr) or calculated_rr <= 0:
        raise ValueError(
            f"{strategy_name} returned invalid risk/reward"
        )

    supplied_rr = signal.get("rr")

    if supplied_rr is not None:
        try:
            supplied_rr = float(supplied_rr)

            if (
                not math.isfinite(supplied_rr)
                or supplied_rr <= 0
                or abs(supplied_rr - calculated_rr) > 0.15
            ):
                raise ValueError(
                    f"{strategy_name} returned inconsistent R:R"
                )

        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                f"{strategy_name} returned invalid R:R"
            ) from exc


async def run_from_config_async(
    config_path: str = "config.yaml",
) -> List[Dict[str, Any]]:

    started_at = time.perf_counter()

    cfg = load_config(config_path)

    exchange_cfg = cfg.get("exchange", {})
    scanner_cfg = cfg.get("scanner", {})
    alert_cfgs = cfg.get("alerts", [])
    news_cfg = cfg.get("news", {}) or {}

    if not isinstance(exchange_cfg, dict):
        raise ValueError("exchange configuration must be a mapping")

    if not isinstance(scanner_cfg, dict):
        raise ValueError("scanner configuration must be a mapping")

    if not isinstance(alert_cfgs, list):
        raise ValueError("alerts configuration must be a list")

    if not isinstance(news_cfg, dict):
        raise ValueError("news configuration must be a mapping")

    configured_market_type = str(
        exchange_cfg.get(
            "market_type",
            "FUTURES" if exchange_cfg.get("only_swap", True) else "SPOT",
        )
    ).upper()

    if configured_market_type not in ("SPOT", "FUTURES"):
        raise ValueError(
            "exchange.market_type must be SPOT or FUTURES"
        )

    scanner_cfg["market_type"] = configured_market_type

    market_type = (
        "swap"
        if configured_market_type == "FUTURES"
        else "spot"
    )

    news_enabled = bool(news_cfg.get("enabled", True))

    if news_enabled:
        try:
            news_items, news_status = fetch_news()
        except Exception as exc:
            print(f"[WARN] News fetch failed: {exc}")
            news_items, news_status = [], "error"
    else:
        news_items, news_status = [], "disabled"

    print(
        f"[NEWS] status={news_status} "
        f"items={len(news_items)}"
    )

    timeframe = scanner_cfg.get("timeframe", "15m")
    htf_timeframe = scanner_cfg.get("htf_timeframe", "1h")

    ohlcv_limit = int(
        scanner_cfg.get("ohlcv_limit", 220)
    )

    htf_limit = int(
        scanner_cfg.get("htf_limit", 120)
    )

    if ohlcv_limit < 10:
        raise ValueError("scanner.ohlcv_limit must be at least 10")

    if htf_timeframe and htf_limit < 10:
        raise ValueError("scanner.htf_limit must be at least 10")

    state_file = scanner_cfg.get(
        "state_file",
        "seen_signals.json",
    )

    concurrency = max(
        1,
        int(exchange_cfg.get("concurrency", 5)),
    )

    delay_sec = max(
        0.0,
        float(exchange_cfg.get("delay_sec", 0.12)),
    )

    retries = max(
        1,
        int(exchange_cfg.get("retries", 3)),
    )

    retry_delay = max(
        0.0,
        float(exchange_cfg.get("retry_delay_sec", 0.6)),
    )

    seen_signals = load_seen_signals(state_file)

    strategy_entries = []

    for entry in scanner_cfg.get("strategies", []):

        if not isinstance(entry, dict):
            raise ValueError("Each strategy entry must be a mapping")

        name = entry.get("name")

        if not name:
            continue

        params = entry.get("params", {}) or {}

        if not isinstance(params, dict):
            raise ValueError(
                f"Strategy params must be a mapping: {name}"
            )

        # The exchange configuration is authoritative.
        effective_params = dict(params)
        effective_params["market_type"] = configured_market_type

        strategy_entries.append(
            (
                name,
                get_strategy(name),
                effective_params,
            )
        )

    if not strategy_entries:
        raise ValueError(
            "No valid strategies configured under scanner.strategies"
        )

    exchange = build_exchange(exchange_cfg)

    emitted: List[Dict[str, Any]] = []
    errors: List[str] = []
    symbols: List[str] = []

    sem = asyncio.Semaphore(concurrency)

    try:

        symbols = await get_candidate_symbols(
            exchange,
            exchange_cfg,
            market_type=market_type,
        )

        if not symbols:
            raise RuntimeError(
                f"No eligible {configured_market_type} USDT markets found"
            )

        print(
            f"[INFO] Loaded {len(symbols)} "
            f"{configured_market_type} markets"
        )

        async def process_symbol(symbol: str) -> None:

            async with sem:

                try:
                    ohlcv = await fetch_with_retry_async(
                        lambda s=symbol: exchange.fetch_ohlcv(
                            s,
                            timeframe=timeframe,
                            limit=ohlcv_limit,
                        ),
                        retries=retries,
                        retry_delay_sec=retry_delay,
                    )

                    if not isinstance(ohlcv, list) or len(ohlcv) < 10:
                        return

                    if any(
                        not isinstance(row, (list, tuple))
                        or len(row) < 6
                        for row in ohlcv
                    ):
                        raise ValueError(
                            "Malformed base OHLCV data"
                        )

                    for row in ohlcv:
                        values = [
                            float(value)
                            for value in row[:6]
                        ]

                        if not all(
                            math.isfinite(value)
                            for value in values
                        ):
                            raise ValueError(
                                "Non-finite base OHLCV value"
                            )

                        if (
                            values[1] <= 0
                            or values[2] <= 0
                            or values[3] <= 0
                            or values[4] <= 0
                            or values[5] < 0
                            or values[2] < max(
                                values[1],
                                values[3],
                                values[4],
                            )
                            or values[3] > min(
                                values[1],
                                values[2],
                                values[4],
                            )
                        ):
                            raise ValueError(
                                "Invalid base OHLCV candle"
                            )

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

                        if (
                            not isinstance(htf_ohlcv, list)
                            or len(htf_ohlcv) < 10
                        ):
                            return

                        for row in htf_ohlcv:
                            if (
                                not isinstance(row, (list, tuple))
                                or len(row) < 6
                            ):
                                raise ValueError(
                                    "Malformed HTF OHLCV data"
                                )

                            values = [
                                float(value)
                                for value in row[:6]
                            ]

                            if not all(
                                math.isfinite(value)
                                for value in values
                            ):
                                raise ValueError(
                                    "Non-finite HTF OHLCV value"
                                )

                            if (
                                values[1] <= 0
                                or values[2] <= 0
                                or values[3] <= 0
                                or values[4] <= 0
                                or values[5] < 0
                                or values[2] < max(
                                    values[1],
                                    values[3],
                                    values[4],
                                )
                                or values[3] > min(
                                    values[1],
                                    values[2],
                                    values[4],
                                )
                            ):
                                raise ValueError(
                                    "Invalid HTF OHLCV candle"
                                )

                    for strat_name, strat_fn, strat_params in strategy_entries:

                        signal = strat_fn(
                            symbol,
                            ohlcv,
                            timeframe,
                            htf_ohlcv,
                            htf_timeframe,
                            strat_params,
                        )

                        if not signal:
                            continue

                        news_assessment = assess_symbol(
                            symbol,
                            news_items,
                            enabled=news_enabled,
                        )

                        signal = apply_news_overlay(
                            signal,
                            news_assessment,
                            news_cfg,
                        )

                        if not signal:
                            continue

                        _validate_signal(
                            signal,
                            strat_name,
                            configured_market_type,
                        )

                        candle_ts = signal["timestamp"]

                        dedup_key = (
                            f"{symbol}:{timeframe}:"
                            f"{strat_name}:{candle_ts}:"
                            f"{signal['side']}"
                        )

                        if dedup_key in seen_signals:
                            continue

                        signal = dict(signal)
                        signal["_dedup_key"] = dedup_key

                        emitted.append(signal)

                except asyncio.CancelledError:
                    raise

                except Exception as exc:
                    message = f"{symbol}: {exc}"
                    errors.append(message)
                    print(f"[WARN] {message}")

                finally:
                    if delay_sec > 0:
                        await asyncio.sleep(delay_sec)

        await asyncio.gather(
            *(process_symbol(symbol) for symbol in symbols)
        )

        # Keep all HIGH signals; limit weaker LIMITED signals.
        high_quality = [
            signal
            for signal in emitted
            if signal.get("quality", "HIGH") == "HIGH"
        ]

        limited = [
            signal
            for signal in emitted
            if signal.get("quality") == "LIMITED"
        ]

        limited.sort(
            key=lambda signal: float(
                signal.get("confidence_score", 0)
            ),
            reverse=True,
        )

        max_limited = max(
            0,
            int(
                scanner_cfg.get(
                    "max_limited_signals_per_run",
                    3,
                )
            ),
        )

        emitted = high_quality + limited[:max_limited]

        selected_keys = []

        for signal in emitted:
            key = signal.pop("_dedup_key", None)

            if key:
                selected_keys.append(key)

        delivered = dispatch_alerts(
            emitted,
            alert_cfgs,
        )

        if delivered:
            seen_signals.update(selected_keys)

        else:
            print(
                "[WARN] Selected signals were not marked as seen "
                "because at least one alert destination failed."
            )

        save_seen_signals(
            state_file,
            seen_signals,
            max_items=int(
                scanner_cfg.get("max_seen_signals", 8000)
            ),
        )

    finally:
        await exchange.close()

    elapsed = time.perf_counter() - started_at

    high_count = sum(
        1
        for signal in emitted
        if signal.get("quality", "HIGH") == "HIGH"
    )

    limited_count = sum(
        1
        for signal in emitted
        if signal.get("quality") == "LIMITED"
    )

    print(
        f"[INFO] Scanned {len(symbols)} symbols "
        f"| Signals: {len(emitted)} "
        f"| Errors: {len(errors)} "
        f"| Time: {elapsed:.2f}s"
    )

    send_execution_log(
        scanner_cfg=scanner_cfg,
        alert_cfgs=alert_cfgs,
        symbol_count=len(symbols),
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
        description="Scan configured exchange markets"
    )

    parser.add_argument(
        "--config",
        default="config.yaml",
        help="YAML scanner configuration",
    )

    args = parser.parse_args()

    asyncio.run(
        run_from_config_async(args.config)
    )


if __name__ == "__main__":
    main()

import math
import os
import time
from typing import Any, Dict, List, Optional, Set

import ccxt.async_support as ccxt_async
import yaml

from registry import get_alert, get_strategy, send_telegram_text
from news_analysis import fetch_news, assess_symbol, apply_news_overlay


def load_config(path: str = "config.yaml") -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as file:
        config = yaml.safe_load(file) or {}

    if not isinstance(config, dict):
        raise ValueError(f"Invalid configuration file: {path}")

    return config


def load_seen_signals(path: str) -> Set[str]:
    if not path or not os.path.exists(path):
        return set()

    try:
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)

        if isinstance(data, list):
            return {str(item) for item in data}

        print(f"[WARN] Invalid state format in {path}")

    except Exception as exc:
        print(f"[WARN] Failed loading state file {path}: {exc}")

    return set()


def _signal_timestamp(key: str) -> int:
    try:
        return int(key.split(":")[-2])
    except (ValueError, IndexError):
        return 0


def save_seen_signals(
    path: str,
    seen: Set[str],
    max_items: int = 8000,
) -> None:
    if not path:
        return

    if max_items <= 0:
        raise ValueError("max_items must be greater than zero")

    parent = os.path.dirname(path)

    if parent:
        os.makedirs(parent, exist_ok=True)

    # Keep the most recent signal timestamps instead of sorting by symbol.
    trimmed = sorted(
        seen,
        key=lambda item: (_signal_timestamp(item), item),
    )[-max_items:]

    tmp_path = f"{path}.tmp"

    try:
        with open(tmp_path, "w", encoding="utf-8") as file:
            json.dump(
                trimmed,
                file,
                ensure_ascii=False,
                indent=2,
            )
            file.flush()
            os.fsync(file.fileno())

        os.replace(tmp_path, path)

    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def build_exchange(
    exchange_cfg: Dict[str, Any],
    exchange_id: Optional[str] = None,
):
    exchange_id = (
        exchange_id
        or exchange_cfg.get("id")
        or exchange_cfg.get("futures_id")
        or "kucoinfutures"
    )

    exchange_cls = getattr(ccxt_async, exchange_id, None)

    if exchange_cls is None:
        raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")

    options = {
        "enableRateLimit": True,
    }

    configured_options = exchange_cfg.get("options")

    if isinstance(configured_options, dict):
        options["options"] = configured_options.copy()

    return exchange_cls(options)


async def fetch_with_retry_async(
    coro_factory,
    retries: int = 3,
    retry_delay_sec: float = 0.6,
):
    retries = max(1, int(retries))
    retry_delay_sec = max(0.0, float(retry_delay_sec))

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


def _extract_quote_volume(
    ticker: Dict[str, Any],
    market: Dict[str, Any],
) -> float:
    for key in ("quoteVolume", "turnover"):

        value = ticker.get(key)

        if value is None:
            continue

        try:
            number = float(value)

            if math.isfinite(number) and number > 0:
                return number

        except (TypeError, ValueError, OverflowError):
            pass

    last_price = ticker.get("last")
    base_volume = ticker.get("baseVolume")

    if last_price is not None and base_volume is not None:
        try:
            contract_size = float(market.get("contractSize") or 1.0)

            quote_volume = (
                float(last_price)
                * float(base_volume)
                * contract_size
            )

            if math.isfinite(quote_volume) and quote_volume > 0:
                return quote_volume

        except (TypeError, ValueError, OverflowError):
            pass

    return 0.0


async def get_candidate_symbols(
    exchange,
    exchange_cfg: Dict[str, Any],
    market_type: str = "swap",
) -> List[str]:

    quote = str(exchange_cfg.get("quote", "USDT")).upper()

    min_vol = float(
        exchange_cfg.get("min_quote_volume_24h", 0)
    )

    if not math.isfinite(min_vol) or min_vol < 0:
        raise ValueError("min_quote_volume_24h must be non-negative")

    market_type = str(market_type).lower()

    if market_type not in ("spot", "swap"):
        raise ValueError("market_type must be spot or swap")

    only_swap = market_type == "swap"

    max_symbols = exchange_cfg.get("max_symbols")

    if max_symbols is not None:
        max_symbols = int(max_symbols)

        if max_symbols < 1:
            raise ValueError(
                "max_symbols must be null or a positive integer"
            )

    blacklist = {
        str(symbol).upper()
        for symbol in exchange_cfg.get("blacklist", [])
    }

    retries = max(1, int(exchange_cfg.get("retries", 3)))
    retry_delay = max(
        0.0,
        float(exchange_cfg.get("retry_delay_sec", 0.6)),
    )

    markets = await fetch_with_retry_async(
        exchange.load_markets,
        retries=retries,
        retry_delay_sec=retry_delay,
    )

    if not isinstance(markets, dict) or not markets:
        raise RuntimeError("Exchange returned an empty market list")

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
                f"using available market volume data: {exc}"
            )

    ranked: List[tuple[str, float]] = []

    for symbol, market in markets.items():

        if not isinstance(market, dict):
            continue

        if symbol.upper() in blacklist:
            continue

        if market.get("active") is False:
            continue

        if str(market.get("quote") or "").upper() != quote:
            continue

        if only_swap:
            if not market.get("swap") or not market.get("linear"):
                continue

            if str(market.get("settle") or "").upper() != quote:
                continue

        else:
            if not market.get("spot"):
                continue

        ticker = tickers.get(symbol) or {}

        if not isinstance(ticker, dict):
            ticker = {}

        quote_volume = _extract_quote_volume(ticker, market)

        if quote_volume >= min_vol:
            ranked.append((symbol, quote_volume))

    ranked.sort(
        key=lambda item: item[1],
        reverse=True,
    )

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
        if alert.get("enabled", True) and alert.get("name")
    ]

    if not active:
        print(
            "[WARN] Signals found but no alert destination is enabled."
        )
        return False

    success = True

    for alert_cfg in active:

        name = alert_cfg["name"]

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

    send_heartbeat = bool(
        scanner_cfg.get("send_heartbeat", True)
    )

    log_errors = bool(
        scanner_cfg.get("log_errors_to_telegram", True)
    )

    if not send_heartbeat and not (log_errors and errors):
        return

    telegram_cfg = next(
        (
            alert
            for alert in alert_cfgs
            if alert.get("name") == "telegram"
            and alert.get("enabled", True)
        ),
        None,
    )

    if not telegram_cfg:
        return

    token_env = telegram_cfg.get(
        "bot_token_env",
        "TELEGRAM_BOT_TOKEN",
    )

    chat_env = telegram_cfg.get(
        "chat_id_env",
        "TELEGRAM_CHAT_ID",
    )

    timeframe = scanner_cfg.get("timeframe", "15m")

    market_label = str(
        scanner_cfg.get("market_type", "MARKET")
    ).upper()

    # Plain text: send_telegram_text uses plain-text Telegram messages.
    lines = [
        f"{market_label} Scanner Log",
        f"TF: {timeframe} | Symbols: {symbol_count}",
        (
            f"Signals: {signal_count} | "
            f"High: {high_quality_count} | "
            f"Limited: {limited_count}"
        ),
        f"Duration: {elapsed_sec:.2f}s",
    ]

    if signal_count == 0:
        lines.append("No valid setups in this scan.")

    if log_errors and errors:
        lines.append(f"Errors: {len(errors)}")

        for error in errors[:5]:
            lines.append(f"- {error[:140]}")

    try:
        send_telegram_text(
            "\n".join(lines),
            bot_token_env=token_env,
            chat_id_env=chat_env,
            cfg=telegram_cfg,
        )

    except Exception as exc:
        print(f"[WARN] Failed sending log to Telegram: {exc}")


def _validate_signal(
    signal: Dict[str, Any],
    strategy_name: str,
    market_type: str,
) -> None:

    if not isinstance(signal, dict):
        raise ValueError(
            f"{strategy_name} returned a non-dictionary signal"
        )

    required = (
        "side",
        "price",
        "stop_loss",
        "take_profit",
        "timestamp",
    )

    missing = [
        key for key in required
        if key not in signal
    ]

    if missing:
        raise ValueError(
            f"{strategy_name} returned an incomplete signal: {missing}"
        )

    side = str(signal["side"]).upper()

    if side not in ("LONG", "SHORT"):
        raise ValueError(
            f"{strategy_name} returned invalid side: {side}"
        )

    if market_type == "SPOT" and side == "SHORT":
        raise ValueError(
            f"{strategy_name} returned SHORT for a SPOT market"
        )

    try:
        price, stop, target = map(
            float,
            (
                signal["price"],
                signal["stop_loss"],
                signal["take_profit"],
            ),
        )

    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(
            f"{strategy_name} returned non-numeric price levels"
        ) from exc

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

    calculated_rr = (
        abs(target - price) / abs(price - stop)
    )

    if not math.isfinite(calculated_rr) or calculated_rr <= 0:
        raise ValueError(
            f"{strategy_name} returned invalid risk/reward"
        )

    supplied_rr = signal.get("rr")

    if supplied_rr is not None:
        try:
            supplied_rr = float(supplied_rr)

            if (
                not math.isfinite(supplied_rr)
                or supplied_rr <= 0
                or abs(supplied_rr - calculated_rr) > 0.15
            ):
                raise ValueError(
                    f"{strategy_name} returned inconsistent R:R"
                )

        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                f"{strategy_name} returned invalid R:R"
            ) from exc


async def run_from_config_async(
    config_path: str = "config.yaml",
) -> List[Dict[str, Any]]:

    started_at = time.perf_counter()

    cfg = load_config(config_path)

    exchange_cfg = cfg.get("exchange", {})
    scanner_cfg = cfg.get("scanner", {})
    alert_cfgs = cfg.get("alerts", [])
    news_cfg = cfg.get("news", {}) or {}

    if not isinstance(exchange_cfg, dict):
        raise ValueError("exchange configuration must be a mapping")

    if not isinstance(scanner_cfg, dict):
        raise ValueError("scanner configuration must be a mapping")

    if not isinstance(alert_cfgs, list):
        raise ValueError("alerts configuration must be a list")

    if not isinstance(news_cfg, dict):
        raise ValueError("news configuration must be a mapping")

    configured_market_type = str(
        exchange_cfg.get(
            "market_type",
            "FUTURES" if exchange_cfg.get("only_swap", True) else "SPOT",
        )
    ).upper()

    if configured_market_type not in ("SPOT", "FUTURES"):
        raise ValueError(
            "exchange.market_type must be SPOT or FUTURES"
        )

    scanner_cfg["market_type"] = configured_market_type

    market_type = (
        "swap"
        if configured_market_type == "FUTURES"
        else "spot"
    )

    news_enabled = bool(news_cfg.get("enabled", True))

    if news_enabled:
        try:
            news_items, news_status = fetch_news()
        except Exception as exc:
            print(f"[WARN] News fetch failed: {exc}")
            news_items, news_status = [], "error"
    else:
        news_items, news_status = [], "disabled"

    print(
        f"[NEWS] status={news_status} "
        f"items={len(news_items)}"
    )

    timeframe = scanner_cfg.get("timeframe", "15m")
    htf_timeframe = scanner_cfg.get("htf_timeframe", "1h")

    ohlcv_limit = int(
        scanner_cfg.get("ohlcv_limit", 220)
    )

    htf_limit = int(
        scanner_cfg.get("htf_limit", 120)
    )

    if ohlcv_limit < 10:
        raise ValueError("scanner.ohlcv_limit must be at least 10")

    if htf_timeframe and htf_limit < 10:
        raise ValueError("scanner.htf_limit must be at least 10")

    state_file = scanner_cfg.get(
        "state_file",
        "seen_signals.json",
    )

    concurrency = max(
        1,
        int(exchange_cfg.get("concurrency", 5)),
    )

    delay_sec = max(
        0.0,
        float(exchange_cfg.get("delay_sec", 0.12)),
    )

    retries = max(
        1,
        int(exchange_cfg.get("retries", 3)),
    )

    retry_delay = max(
        0.0,
        float(exchange_cfg.get("retry_delay_sec", 0.6)),
    )

    seen_signals = load_seen_signals(state_file)

    strategy_entries = []

    for entry in scanner_cfg.get("strategies", []):

        if not isinstance(entry, dict):
            raise ValueError("Each strategy entry must be a mapping")

        name = entry.get("name")

        if not name:
            continue

        params = entry.get("params", {}) or {}

        if not isinstance(params, dict):
            raise ValueError(
                f"Strategy params must be a mapping: {name}"
            )

        # The exchange configuration is authoritative.
        effective_params = dict(params)
        effective_params["market_type"] = configured_market_type

        strategy_entries.append(
            (
                name,
                get_strategy(name),
                effective_params,
            )
        )

    if not strategy_entries:
        raise ValueError(
            "No valid strategies configured under scanner.strategies"
        )

    exchange = build_exchange(exchange_cfg)

    emitted: List[Dict[str, Any]] = []
    errors: List[str] = []
    symbols: List[str] = []

    sem = asyncio.Semaphore(concurrency)

    try:

        symbols = await get_candidate_symbols(
            exchange,
            exchange_cfg,
            market_type=market_type,
        )

        if not symbols:
            raise RuntimeError(
                f"No eligible {configured_market_type} USDT markets found"
            )

        print(
            f"[INFO] Loaded {len(symbols)} "
            f"{configured_market_type} markets"
        )

        async def process_symbol(symbol: str) -> None:

            async with sem:

                try:
                    ohlcv = await fetch_with_retry_async(
                        lambda s=symbol: exchange.fetch_ohlcv(
                            s,
                            timeframe=timeframe,
                            limit=ohlcv_limit,
                        ),
                        retries=retries,
                        retry_delay_sec=retry_delay,
                    )

                    if not isinstance(ohlcv, list) or len(ohlcv) < 10:
                        return

                    if any(
                        not isinstance(row, (list, tuple))
                        or len(row) < 6
                        for row in ohlcv
                    ):
                        raise ValueError(
                            "Malformed base OHLCV data"
                        )

                    for row in ohlcv:
                        values = [
                            float(value)
                            for value in row[:6]
                        ]

                        if not all(
                            math.isfinite(value)
                            for value in values
                        ):
                            raise ValueError(
                                "Non-finite base OHLCV value"
                            )

                        if (
                            values[1] <= 0
                            or values[2] <= 0
                            or values[3] <= 0
                            or values[4] <= 0
                            or values[5] < 0
                            or values[2] < max(
                                values[1],
                                values[3],
                                values[4],
                            )
                            or values[3] > min(
                                values[1],
                                values[2],
                                values[4],
                            )
                        ):
                            raise ValueError(
                                "Invalid base OHLCV candle"
                            )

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

                        if (
                            not isinstance(htf_ohlcv, list)
                            or len(htf_ohlcv) < 10
                        ):
                            return

                        for row in htf_ohlcv:
                            if (
                                not isinstance(row, (list, tuple))
                                or len(row) < 6
                            ):
                                raise ValueError(
                                    "Malformed HTF OHLCV data"
                                )

                            values = [
                                float(value)
                                for value in row[:6]
                            ]

                            if not all(
                                math.isfinite(value)
                                for value in values
                            ):
                                raise ValueError(
                                    "Non-finite HTF OHLCV value"
                                )

                            if (
                                values[1] <= 0
                                or values[2] <= 0
                                or values[3] <= 0
                                or values[4] <= 0
                                or values[5] < 0
                                or values[2] < max(
                                    values[1],
                                    values[3],
                                    values[4],
                                )
                                or values[3] > min(
                                    values[1],
                                    values[2],
                                    values[4],
                                )
                            ):
                                raise ValueError(
                                    "Invalid HTF OHLCV candle"
                                )

                    for strat_name, strat_fn, strat_params in strategy_entries:

                        signal = strat_fn(
                            symbol,
                            ohlcv,
                            timeframe,
                            htf_ohlcv,
                            htf_timeframe,
                            strat_params,
                        )

                        if not signal:
                            continue

                        news_assessment = assess_symbol(
                            symbol,
                            news_items,
                            enabled=news_enabled,
                        )

                        signal = apply_news_overlay(
                            signal,
                            news_assessment,
                            news_cfg,
                        )

                        if not signal:
                            continue

                        _validate_signal(
                            signal,
                            strat_name,
                            configured_market_type,
                        )

                        candle_ts = signal["timestamp"]

                        dedup_key = (
                            f"{symbol}:{timeframe}:"
                            f"{strat_name}:{candle_ts}:"
                            f"{signal['side']}"
                        )

                        if dedup_key in seen_signals:
                            continue

                        signal = dict(signal)
                        signal["_dedup_key"] = dedup_key

                        emitted.append(signal)

                except asyncio.CancelledError:
                    raise

                except Exception as exc:
                    message = f"{symbol}: {exc}"
                    errors.append(message)
                    print(f"[WARN] {message}")

                finally:
                    if delay_sec > 0:
                        await asyncio.sleep(delay_sec)

        await asyncio.gather(
            *(process_symbol(symbol) for symbol in symbols)
        )

        # Keep all HIGH signals; limit weaker LIMITED signals.
        high_quality = [
            signal
            for signal in emitted
            if signal.get("quality", "HIGH") == "HIGH"
        ]

        limited = [
            signal
            for signal in emitted
            if signal.get("quality") == "LIMITED"
        ]

        limited.sort(
            key=lambda signal: float(
                signal.get("confidence_score", 0)
            ),
            reverse=True,
        )

        max_limited = max(
            0,
            int(
                scanner_cfg.get(
                    "max_limited_signals_per_run",
                    3,
                )
            ),
        )

        emitted = high_quality + limited[:max_limited]

        selected_keys = []

        for signal in emitted:
            key = signal.pop("_dedup_key", None)

            if key:
                selected_keys.append(key)

        delivered = dispatch_alerts(
            emitted,
            alert_cfgs,
        )

        if delivered:
            seen_signals.update(selected_keys)

        else:
            print(
                "[WARN] Selected signals were not marked as seen "
                "because at least one alert destination failed."
            )

        save_seen_signals(
            state_file,
            seen_signals,
            max_items=int(
                scanner_cfg.get("max_seen_signals", 8000)
            ),
        )

    finally:
        await exchange.close()

    elapsed = time.perf_counter() - started_at

    high_count = sum(
        1
        for signal in emitted
        if signal.get("quality", "HIGH") == "HIGH"
    )

    limited_count = sum(
        1
        for signal in emitted
        if signal.get("quality") == "LIMITED"
    )

    print(
        f"[INFO] Scanned {len(symbols)} symbols "
        f"| Signals: {len(emitted)} "
        f"| Errors: {len(errors)} "
        f"| Time: {elapsed:.2f}s"
    )

    send_execution_log(
        scanner_cfg=scanner_cfg,
        alert_cfgs=alert_cfgs,
        symbol_count=len(symbols),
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
        description="Scan configured exchange markets"
    )

    parser.add_argument(
        "--config",
        default="config.yaml",
        help="YAML scanner configuration",
    )

    args = parser.parse_args()

    asyncio.run(
        run_from_config_async(args.config)
    )


if __name__ == "__main__":
    main()
