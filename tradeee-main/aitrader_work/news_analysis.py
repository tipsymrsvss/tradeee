
"""Lightweight crypto-news risk overlay using public RSS feeds.

No API key is required. Sentiment is a transparent keyword heuristic, not an
LLM or a verified financial-news classifier.

If feeds fail, the scanner degrades to neutral news assessment and records
the failure. Missing news data is never treated as proof that the market is safe.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import timezone
from email.utils import parsedate_to_datetime

import requests
import xml.etree.ElementTree as ET


CACHE_PATH = os.getenv("NEWS_CACHE_PATH", "news_cache.json")
HISTORY_PATH = os.getenv("NEWS_HISTORY_PATH", "news_history.json")
MAX_HISTORY_ITEMS = 100_000

FEEDS = [
    "https://news.google.com/rss/search?q=cryptocurrency+OR+bitcoin+OR+ethereum&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=crypto+hack+OR+exchange+outage+OR+SEC+crypto&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=Federal+Reserve+OR+inflation+OR+interest+rates+markets&hl=en-US&gl=US&ceid=US:en",
]

POSITIVE = {
    "approval": 2,
    "approved": 2,
    "adoption": 1,
    "partnership": 1,
    "inflow": 1,
    "surge": 2,
    "rally": 2,
    "record high": 2,
    "bullish": 2,
    "upgrade": 1,
    "etf inflow": 2,
    "rate cut": 2,
}

NEGATIVE = {
    "hack": -4,
    "hacked": -4,
    "exploit": -4,
    "breach": -4,
    "insolvency": -5,
    "bankrupt": -5,
    "ban": -3,
    "lawsuit": -2,
    "charged": -2,
    "investigation": -2,
    "outflow": -2,
    "liquidation": -3,
    "crash": -4,
    "collapse": -4,
    "fraud": -4,
    "depeg": -5,
    "delist": -3,
    "rate hike": -2,
    "war": -2,
}


def _safe_int(value, default=0):
    """Convert a value to int without allowing malformed cache data to crash."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _atomic_write_json(path, data, indent=None):
    """Write JSON atomically so an interrupted write does not corrupt the file."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)

    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
            f.flush()
            os.fsync(f.fileno())

        os.replace(tmp, path)
        return True
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _read_cache():
    """Read the short-lived RSS cache, safely handling invalid files."""
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, dict):
            print("[WARN] News cache has an invalid format; refreshing it.")
            return {}

        items = data.get("items", [])
        if not isinstance(items, list):
            print("[WARN] News cache items are invalid; refreshing it.")
            return {}

        data["items"] = [
            item for item in items
            if isinstance(item, dict) and item.get("title")
        ]
        data["fetched_at"] = _safe_int(data.get("fetched_at"), 0)
        return data

    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WARN] Could not read news cache; refreshing it: {exc}")
        return {}


def _write_cache(data):
    """Save the RSS cache without making cache failure fatal to scanning."""
    try:
        _atomic_write_json(CACHE_PATH, data, indent=2)
        return True
    except Exception as exc:
        print(f"[WARN] Could not save news cache: {exc}")
        return False


def _sentiment(text):
    """Return a bounded keyword-based sentiment score."""
    text = str(text or "").lower()

    score = sum(
        weight
        for word, weight in POSITIVE.items()
        if word in text
    )
    score += sum(
        weight
        for word, weight in NEGATIVE.items()
        if word in text
    )

    return max(-5, min(5, score))


def _archive_snapshot(items, available_at=None):
    """Persist when each headline first became observable to this bot."""
    available_at = _safe_int(available_at, int(time.time())) or int(time.time())

    try:
        try:
            with open(HISTORY_PATH, encoding="utf-8") as f:
                history = json.load(f)

            if not isinstance(history, list):
                print(
                    "[WARN] Existing news archive has an invalid format; "
                    "preserving it."
                )
                return

        except FileNotFoundError:
            history = []

        except (OSError, json.JSONDecodeError) as exc:
            print(
                "[WARN] Existing news archive is unreadable; "
                f"preserving it: {exc}"
            )
            return

        known = {
            item.get("id")
            for item in history
            if isinstance(item, dict) and item.get("id")
        }

        for item in items:
            if not isinstance(item, dict):
                continue

            title = str(item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()

            if not title:
                continue

            identity = hashlib.sha1(
                (title + url).encode("utf-8")
            ).hexdigest()

            if identity in known:
                continue

            published = _safe_int(item.get("published"), available_at)
            score = _safe_int(item.get("score"), 0)

            history.append({
                "id": identity,
                "available_at": available_at,
                "published": published,
                "title": title,
                "url": url,
                "score": score,
            })
            known.add(identity)

        history.sort(
            key=lambda item: (
                _safe_int(item.get("available_at"), 0)
                if isinstance(item, dict)
                else 0
            )
        )

        history = history[-MAX_HISTORY_ITEMS:]
        _atomic_write_json(HISTORY_PATH, history)

    except Exception as exc:
        print(f"[WARN] Could not archive historical news: {exc}")


def load_news_history(path=None):
    """Load the historical archive used by time-aware backtests."""
    path = path or HISTORY_PATH

    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, list):
            print("[WARN] News history has an invalid format.")
            return []

        return [
            item for item in data
            if isinstance(item, dict) and item.get("title")
        ]

    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WARN] Could not load news history: {exc}")
        return []


def fetch_news(force=False, max_age_sec=600):
    """Fetch recent RSS headlines, use cache when fresh, and archive observations."""
    now = int(time.time())
    cache = _read_cache()

    fetched_at = _safe_int(cache.get("fetched_at"), 0)
    cached_items = cache.get("items", [])
    cached_status = str(cache.get("status", "cached"))

    if (
        not force
        and fetched_at > 0
        and 0 <= now - fetched_at < max_age_sec
    ):
        _archive_snapshot(cached_items, now)
        return cached_items, cached_status

    items = {}
    errors = []

    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; MarketResearchBot/1.0)"
    }

    for url in FEEDS:
        try:
            response = requests.get(
                url,
                headers=headers,
                timeout=12,
            )
            response.raise_for_status()

            root = ET.fromstring(response.content)

            for node in root.findall(".//item"):
                title = (node.findtext("title") or "").strip()
                link = (node.findtext("link") or "").strip()
                pub = (node.findtext("pubDate") or "").strip()

                if not title:
                    continue

                try:
                    published = (
                        int(parsedate_to_datetime(pub).timestamp())
                        if pub
                        else now
                    )
                except (TypeError, ValueError, OverflowError):
                    published = now

                # Do not use old stories as current market catalysts.
                age = now - published
                if age < 0 or age > 48 * 3600:
                    continue

                identity = hashlib.sha1(
                    (title + link).encode("utf-8")
                ).hexdigest()

                items[identity] = {
                    "title": title,
                    "url": link,
                    "published": published,
                    "score": _sentiment(title),
                }

        except Exception as exc:
            errors.append(str(exc)[:180])

    result = sorted(
        items.values(),
        key=lambda item: item["published"],
        reverse=True,
    )[:100]

    if result:
        status = "ok"
    elif errors:
        status = "unavailable"
    else:
        status = "empty"

    _write_cache({
        "fetched_at": now,
        "status": status,
        "items": result,
        "errors": errors[:3],
    })

    _archive_snapshot(result, now)

    if errors:
        print(
            f"[WARN] News feed errors: {len(errors)} feed(s) failed."
        )

    return result, status


def _assess_items(
    symbol,
    news_items,
    enabled=True,
    as_of=None,
    archived=False,
):
    """Assess relevant headlines, optionally enforcing historical availability."""
    if not enabled:
        return {
            "band": "disabled",
            "score": 0,
            "count": 0,
            "block": False,
            "headlines": [],
        }

    base = str(symbol).split("/")[0].split(":")[0].upper()

    aliases = {
        "BTC": "bitcoin",
        "ETH": "ethereum",
        "XRP": "ripple",
        "DOGE": "dogecoin",
        "SOL": "solana",
        "BNB": "binance coin",
        "ADA": "cardano",
        "AVAX": "avalanche",
    }

    terms = {
        base.lower(),
        aliases.get(base, ""),
    }

    # Broad market headlines can affect more than one symbol.
    macro_terms = (
        "federal reserve",
        "inflation",
        "interest rate",
        "crypto market",
        "cryptocurrency",
        "bitcoin",
        "ethereum",
        "exchange",
        "sec ",
        "stablecoin",
    )

    matched = []
    cutoff = _safe_int(
        as_of,
        int(time.time()),
    )

    for item in news_items:
        if not isinstance(item, dict):
            continue

        published = _safe_int(item.get("published"), cutoff)
        available_at = _safe_int(item.get("available_at"), 0)

        # Historical backtests may only use information observable at
        # the simulated signal time.
        if archived:
            if available_at > cutoff or published > cutoff:
                continue

        title = str(item.get("title") or "")
        low = title.lower()

        # Correct word-boundary matching: \b, not the literal characters \\b.
        symbol_match = any(
            term and re.search(
                r"\b" + re.escape(term) + r"\b",
                low,
            )
            for term in terms
        )

        macro_match = any(term in low for term in macro_terms)
        relevant = symbol_match or macro_match

        if relevant and 0 <= cutoff - published <= 24 * 3600:
            matched.append(item)

    matched.sort(
        key=lambda item: _safe_int(item.get("published"), 0),
        reverse=True,
    )

    score = sum(
        _safe_int(item.get("score"), 0)
        for item in matched[:20]
    )

    severe = any(
        _safe_int(item.get("score"), 0) <= -4
        for item in matched
    )

    score = max(-10, min(10, score))

    if score <= -5:
        band = "strong_negative"
    elif score < 0:
        band = "negative"
    elif score > 0:
        band = "positive"
    else:
        band = "neutral"

    return {
        "band": band,
        "score": score,
        "count": len(matched),
        "block": bool(severe or score <= -7),
        "headlines": [
            str(item.get("title") or "")
            for item in matched[:3]
        ],
    }


def assess_symbol(symbol, news_items, enabled=True):
    """Assess current news for one market symbol."""
    return _assess_items(
        symbol,
        news_items,
        enabled=enabled,
    )


def assess_symbol_at(symbol, archived_items, timestamp, enabled=True):
    """Assess only news observable at a historical timestamp."""
    return _assess_items(
        symbol,
        archived_items,
        enabled=enabled,
        as_of=timestamp,
        archived=True,
    )


def apply_news_overlay(signal, assessment, cfg):
    """Adjust an existing signal or reject it; news cannot create a signal."""
    if not cfg.get("enabled", True):
        return signal

    if (
        assessment.get("block")
        and cfg.get("block_severe_negative", True)
    ):
        return None

    out = dict(signal)

    try:
        score = float(out.get("confidence_score", 0))
    except (TypeError, ValueError):
        score = 0.0

    news_score = _safe_int(assessment.get("score"), 0)

    adjustment = max(
        -8,
        min(
            4,
            news_score * float(cfg.get("score_weight", 1.0)),
        ),
    )

    score = max(0.0, min(100.0, score + adjustment))

    out["confidence_score"] = round(score, 1)
    out["news_sentiment_band"] = assessment.get("band", "neutral")
    out["news_sentiment_score"] = news_score
    out["news_headlines"] = assessment.get("headlines", [])
    out["news_count"] = _safe_int(assessment.get("count"), 0)

    high_min = float(cfg.get("high_score", 80))
    limited_min = float(cfg.get("limited_score", 70))

    if score < limited_min:
        return None

    out["quality"] = "HIGH" if score >= high_min else "LIMITED"

    if out["quality"] == "HIGH":
        out["suggested_risk_multiplier"] = 1.0
    else:
        current_multiplier = float(
            out.get("suggested_risk_multiplier", 0.25)
        )
        limited_multiplier = float(
            cfg.get("limited_risk_multiplier", 0.25)
        )
        out["suggested_risk_multiplier"] = min(
            current_multiplier,
            limited_multiplier,
        )

    if news_score < 0:
        out["suggested_risk_multiplier"] *= float(
            cfg.get("negative_news_risk_multiplier", 0.5)
        )

    out["reason"] = (
        str(out.get("reason", ""))
        + f" | News: {assessment.get('band', 'neutral')} "
        + f"({news_score:+d}, "
        + f"{_safe_int(assessment.get('count'), 0)} headlines)"
    )

    return out
