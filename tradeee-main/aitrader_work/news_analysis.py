"""Lightweight crypto-news risk overlay using public RSS feeds.

Sentiment is a transparent keyword heuristic, not an AI classifier.
Historical assessments use first-observed timestamps to reduce look-ahead bias.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import xml.etree.ElementTree as ET

from email.utils import parsedate_to_datetime

import requests


CACHE_PATH = os.getenv("NEWS_CACHE_PATH", "news_cache.json")
HISTORY_PATH = os.getenv("NEWS_HISTORY_PATH", "news_history.json")

MAX_HISTORY_ITEMS = 100_000
MAX_NEWS_AGE_SEC = 48 * 3600
MAX_RELEVANT_AGE_SEC = 24 * 3600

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

ALIASES = {
    "BTC": ("bitcoin",),
    "ETH": ("ethereum",),
    "XRP": ("ripple",),
    "DOGE": ("dogecoin",),
    "SOL": ("solana",),
    "BNB": ("binance coin",),
    "ADA": ("cardano",),
    "AVAX": ("avalanche",),
}

MACRO_TERMS = (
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


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_float(value, default=0.0):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _atomic_write_json(path, data, indent=None):
    """Write JSON atomically."""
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
    """Read the short-lived RSS cache safely."""
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, dict):
            print("[WARN] News cache has an invalid format.")
            return {}

        items = data.get("items", [])

        if not isinstance(items, list):
            print("[WARN] News cache items are invalid.")
            return {}

        valid_items = []

        for item in items:
            if not isinstance(item, dict):
                continue

            title = str(item.get("title") or "").strip()

            if not title:
                continue

            valid_items.append({
                "title": title,
                "url": str(item.get("url") or ""),
                "published": _safe_int(item.get("published"), 0),
                "score": _safe_int(item.get("score"), 0),
            })

        data["items"] = valid_items
        data["fetched_at"] = _safe_int(data.get("fetched_at"), 0)
        data["status"] = str(data.get("status", "cached"))

        return data

    except FileNotFoundError:
        return {}

    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WARN] Could not read news cache: {exc}")
        return {}


def _write_cache(data):
    """Cache failures must not stop market scanning."""
    try:
        _atomic_write_json(CACHE_PATH, data, indent=2)
        return True

    except Exception as exc:
        print(f"[WARN] Could not save news cache: {exc}")
        return False


def _contains_term(text, term):
    """Match a complete word or phrase instead of arbitrary substrings."""
    text = str(text or "").lower().strip()
    term = str(term or "").lower().strip()

    if not text or not term:
        return False

    pattern = (
        r"(?<![a-z0-9])"
        + re.escape(term)
        + r"(?![a-z0-9])"
    )

    return re.search(pattern, text) is not None


def _sentiment(text):
    """Return a bounded keyword-based sentiment score."""
    text = str(text or "").lower()

    score = sum(
        weight
        for word, weight in POSITIVE.items()
        if _contains_term(text, word)
    )

    score += sum(
        weight
        for word, weight in NEGATIVE.items()
        if _contains_term(text, word)
    )

    return max(-5, min(5, score))


def _news_identity(title, url):
    raw = (str(title) + str(url)).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()


def _archive_snapshot(items, available_at=None):
    """Save the first time each headline became observable to this bot."""
    available_at = (
        _safe_int(available_at, int(time.time()))
        or int(time.time())
    )

    try:
        try:
            with open(HISTORY_PATH, encoding="utf-8") as f:
                history = json.load(f)

            if not isinstance(history, list):
                print(
                    "[WARN] News archive has an invalid format; "
                    "preserving existing file."
                )
                return

        except FileNotFoundError:
            history = []

        except (OSError, json.JSONDecodeError) as exc:
            print(
                "[WARN] News archive is unreadable; "
                f"preserving existing file: {exc}"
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

            identity = _news_identity(title, url)

            if identity in known:
                continue

            published = _safe_int(
                item.get("published"),
                available_at,
            )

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

        history = [
            item for item in history
            if isinstance(item, dict) and item.get("id")
        ]

        history.sort(
            key=lambda item: _safe_int(
                item.get("available_at"),
                0,
            )
        )

        history = history[-MAX_HISTORY_ITEMS:]

        _atomic_write_json(HISTORY_PATH, history)

    except Exception as exc:
        print(f"[WARN] Could not archive historical news: {exc}")


def load_news_history(path=None):
    """Load historical news for time-aware backtests."""
    path = path or HISTORY_PATH

    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, list):
            print("[WARN] News history has an invalid format.")
            return []

        return [
            item for item in data
            if isinstance(item, dict)
            and item.get("title")
        ]

    except FileNotFoundError:
        return []

    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WARN] Could not load news history: {exc}")
        return []


def fetch_news(force=False, max_age_sec=600):
    """Fetch RSS headlines, use a fresh cache, and archive observations."""
    now = int(time.time())

    max_age_sec = max(
        0,
        _safe_int(max_age_sec, 600),
    )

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
        "User-Agent": (
            "Mozilla/5.0 "
            "(compatible; MarketResearchBot/1.0)"
        )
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
                title = (
                    node.findtext("title") or ""
                ).strip()

                link = (
                    node.findtext("link") or ""
                ).strip()

                pub = (
                    node.findtext("pubDate") or ""
                ).strip()

                if not title:
                    continue

                try:
                    published = (
                        int(parsedate_to_datetime(pub).timestamp())
                        if pub
                        else now
                    )
                except (
                    TypeError,
                    ValueError,
                    OverflowError,
                ):
                    published = now

                age = now - published

                # Ignore future-dated and stale articles.
                if age < 0 or age > MAX_NEWS_AGE_SEC:
                    continue

                identity = _news_identity(title, link)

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
            f"[WARN] News feed errors: "
            f"{len(errors)} feed(s) failed."
        )

    return result, status


def _assess_items(
    symbol,
    news_items,
    enabled=True,
    as_of=None,
    archived=False,
):
    """Assess relevant headlines with optional historical time filtering."""
    if not enabled:
        return {
            "band": "disabled",
            "score": 0,
            "count": 0,
            "block": False,
            "headlines": [],
        }

    if not isinstance(news_items, list):
        news_items = []

    base = (
        str(symbol)
        .split("/")[0]
        .split(":")[0]
        .upper()
    )

    terms = [base.lower()]
    terms.extend(ALIASES.get(base, ()))

    cutoff = _safe_int(as_of, int(time.time()))

    matched = []

    for item in news_items:
        if not isinstance(item, dict):
            continue

        title = str(item.get("title") or "").strip()

        if not title:
            continue

        published = _safe_int(
            item.get("published"),
            cutoff,
        )

        available_at = _safe_int(
            item.get("available_at"),
            0,
        )

        # Backtests must not see headlines before they were observable.
        if archived:
            if available_at <= 0:
                continue

            if available_at > cutoff:
                continue

            if published > cutoff:
                continue

        age = cutoff - published

        if age < 0 or age > MAX_RELEVANT_AGE_SEC:
            continue

        low = title.lower()

        symbol_match = any(
            _contains_term(low, term)
            for term in terms
        )

        macro_match = any(
            term in low
            for term in MACRO_TERMS
        )

        if not (symbol_match or macro_match):
            continue

        matched.append(item)

    matched.sort(
        key=lambda item: _safe_int(
            item.get("published"),
            0,
        ),
        reverse=True,
    )

    score = sum(
        _safe_int(item.get("score"), 0)
        for item in matched[:20]
    )

    score = max(-10, min(10, score))

    severe = any(
        _safe_int(item.get("score"), 0) <= -4
        for item in matched
    )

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


def assess_symbol_at(
    symbol,
    archived_items,
    timestamp,
    enabled=True,
):
    """Assess only news observable at a historical timestamp."""
    return _assess_items(
        symbol,
        archived_items,
        enabled=enabled,
        as_of=timestamp,
        archived=True,
    )


def apply_news_overlay(signal, assessment, cfg):
    """Adjust an existing signal or reject it; never create a new signal."""
    if not isinstance(signal, dict):
        return None

    if not isinstance(cfg, dict):
        cfg = {}

    if not isinstance(assessment, dict):
        assessment = {}

    if not cfg.get("enabled", True):
        return dict(signal)

    if (
        assessment.get("block")
        and cfg.get("block_severe_negative", True)
    ):
        return None

    out = dict(signal)

    score = _safe_float(
        out.get("confidence_score"),
        0.0,
    )

    news_score = _safe_int(
        assessment.get("score"),
        0,
    )

    score_weight = _safe_float(
        cfg.get("score_weight", 1.0),
        1.0,
    )

    adjustment = max(
        -8.0,
        min(4.0, news_score * score_weight),
    )

    score = max(
        0.0,
        min(100.0, score + adjustment),
    )

    out["confidence_score"] = round(score, 1)
    out["news_sentiment_band"] = assessment.get(
        "band",
        "neutral",
    )
    out["news_sentiment_score"] = news_score
    out["news_headlines"] = assessment.get(
        "headlines",
        [],
    )
    out["news_count"] = _safe_int(
        assessment.get("count"),
        0,
    )

    high_min = _safe_float(
        cfg.get("high_score", 80),
        80.0,
    )

    limited_min = _safe_float(
        cfg.get("limited_score", 70),
        70.0,
    )

    if limited_min > high_min:
        limited_min = high_min

    if score < limited_min:
        return None

    quality = (
        "HIGH"
        if score >= high_min
        else "LIMITED"
    )

    out["quality"] = quality

    # Never increase an existing strategy risk reduction.
    current_multiplier = _safe_float(
        out.get("suggested_risk_multiplier", 1.0),
        1.0,
    )

    current_multiplier = max(
        0.0,
        min(1.0, current_multiplier),
    )

    if quality == "LIMITED":
        limited_multiplier = _safe_float(
            cfg.get("limited_risk_multiplier", 0.25),
            0.25,
        )

        limited_multiplier = max(
            0.0,
            min(1.0, limited_multiplier),
        )

        current_multiplier = min(
            current_multiplier,
            limited_multiplier,
        )

    if news_score < 0:
        negative_multiplier = _safe_float(
            cfg.get("negative_news_risk_multiplier", 0.5),
            0.5,
        )

        negative_multiplier = max(
            0.0,
            min(1.0, negative_multiplier),
        )

        current_multiplier *= negative_multiplier

    out["suggested_risk_multiplier"] = round(
        current_multiplier,
        4,
    )

    reason = str(out.get("reason", "")).strip()

    news_reason = (
        f"News: {assessment.get('band', 'neutral')} "
        f"({news_score:+d}, "
        f"{_safe_int(assessment.get('count'), 0)} headlines)"
    )

    out["reason"] = (
        f"{reason} | {news_reason}"
        if reason
        else news_reason
    )

    return out
