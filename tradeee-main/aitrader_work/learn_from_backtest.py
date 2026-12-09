
"""Persistent, transparent learning from historical market regimes and trade outcomes.

Learns empirical context/outcome statistics and proposes filters.
It never rewrites the live strategy automatically.
Candidates require separate out-of-sample walk-forward evaluation.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any


STAT_FIELDS = (
    "trades",
    "wins",
    "losses",
    "breakeven",
    "net_r",
    "sum_r2",
)


def _num(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError, OverflowError):
        return default


def bucket(value, edges, labels):
    """Return a stable numeric bucket label."""
    try:
        x = float(value)
    except (TypeError, ValueError, OverflowError):
        return "unknown"

    if not math.isfinite(x):
        return "unknown"

    if not labels:
        return "unknown"

    for edge, label in zip(edges, labels):
        if x < edge:
            return label

    return labels[-1] + "+"


def load_trades(paths, require_all=True):
    """Load CSV reports while excluding portfolio-rejected candidates."""
    rows = []

    missing = [
        path for path in paths
        if not os.path.isfile(path)
    ]

    if missing and require_all:
        raise FileNotFoundError(
            "Missing required trade reports: " + ", ".join(missing)
        )

    for path in paths:
        if not os.path.isfile(path):
            continue

        with open(path, newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file)

            if not reader.fieldnames:
                raise ValueError(
                    f"Trade report has no CSV header: {path}"
                )

            for row in reader:
                if not row:
                    continue

                # Portfolio-rejected candidates are not executed trades.
                if str(
                    row.get("portfolio_status", "")
                ).strip().upper() == "SKIPPED":
                    continue

                rows.append(dict(row))

    return rows


def trade_identity(trade):
    """Stable identity for deduplicating repeated report imports."""
    fields = (
        "market_type",
        "symbol",
        "strategy",
        "side",
        "entry_time",
    )

    raw = "|".join(
        str(trade.get(key, "")).strip()
        for key in fields
    )

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


def outcome(trade):
    """Return realized outcome class and the trade's R multiple."""
    r = _num(trade.get("r_multiple"))

    raw_pnl = trade.get("pnl_quote")

    if raw_pnl not in (None, ""):
        pnl = _num(raw_pnl)
        won = (
            1 if pnl > 1e-12
            else -1 if pnl < -1e-12
            else 0
        )
    else:
        won = (
            1 if r > 1e-12
            else -1 if r < -1e-12
            else 0
        )

    return won, r


def context_keys(trade):
    dims = {
        "market": trade.get("market_type") or "unknown",
        "side": trade.get("side") or "unknown",
        "trend": (
            trade.get("trend_regime")
            or trade.get("regime")
            or "unknown"
        ),
        "volatility": trade.get("volatility_regime") or "unknown",
        "rsi": trade.get("rsi_band") or "unknown",
        "volume": trade.get("volume_band") or "unknown",
        "news": trade.get("news_sentiment_band") or "unknown",
    }

    keys = [
        f"{key}={value}"
        for key, value in dims.items()
    ]

    keys.append(
        "context=" + "|".join(
            f"{key}:{value}"
            for key, value in dims.items()
        )
    )

    return keys


def update_stats(stats, trade):
    won, r = outcome(trade)

    for key in context_keys(trade):
        row = stats[key]

        row["trades"] += 1
        row["wins"] += int(won > 0)
        row["losses"] += int(won < 0)
        row["breakeven"] += int(won == 0)
        row["net_r"] += r
        row["sum_r2"] += r * r


def empty_stats():
    return {
        "trades": 0,
        "wins": 0,
        "losses": 0,
        "breakeven": 0,
        "net_r": 0.0,
        "sum_r2": 0.0,
    }


def validate_stats(value, key):
    if not isinstance(value, dict):
        raise ValueError(
            f"Invalid learning statistics for pattern: {key}"
        )

    result = empty_stats()

    for field in ("trades", "wins", "losses", "breakeven"):
        number = value.get(field, 0)

        if isinstance(number, bool):
            raise ValueError(
                f"Invalid {field} value in pattern: {key}"
            )

        try:
            number = int(number)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                f"Invalid {field} value in pattern: {key}"
            ) from exc

        if number < 0:
            raise ValueError(
                f"Negative {field} value in pattern: {key}"
            )

        result[field] = number

    for field in ("net_r", "sum_r2"):
        number = _num(value.get(field), float("nan"))

        if not math.isfinite(number):
            raise ValueError(
                f"Invalid {field} value in pattern: {key}"
            )

        result[field] = number

    if result["wins"] + result["losses"] + result["breakeven"] != result["trades"]:
        raise ValueError(
            f"Inconsistent outcome counts in pattern: {key}"
        )

    return result


def load_memory(path):
    if not os.path.exists(path):
        return {
            "patterns": {},
            "seen_trade_ids": [],
        }

    try:
        with open(path, encoding="utf-8") as file:
            memory = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(
            f"Refusing to overwrite unreadable learning memory {path}: {exc}"
        )

    if not isinstance(memory, dict):
        raise SystemExit(
            "Learning memory root must be a JSON object"
        )

    patterns = memory.get("patterns", {})
    seen = memory.get("seen_trade_ids", [])

    if not isinstance(patterns, dict):
        raise SystemExit(
            "Learning memory patterns must be a JSON object"
        )

    if not isinstance(seen, list):
        raise SystemExit(
            "Learning memory seen_trade_ids must be a list"
        )

    if not all(
        isinstance(item, str) and item
        for item in seen
    ):
        raise SystemExit(
            "Learning memory contains invalid trade IDs"
        )

    validated_patterns = {}

    for key, value in patterns.items():
        if not isinstance(key, str):
            raise SystemExit(
                "Learning memory contains an invalid pattern key"
            )

        try:
            validated_patterns[key] = validate_stats(value, key)
        except ValueError as exc:
            raise SystemExit(
                f"Refusing to overwrite invalid learning memory: {exc}"
            )

    memory["patterns"] = validated_patterns
    memory["seen_trade_ids"] = seen

    return memory


def atomic_write_json(path, data):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)

    fd, temporary = tempfile.mkstemp(
        prefix=".learning_",
        suffix=".json",
        dir=directory,
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(
                data,
                file,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary, path)

    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def atomic_write_text(path, content):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)

    fd, temporary = tempfile.mkstemp(
        prefix=".learning_",
        suffix=".md",
        dir=directory,
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary, path)

    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def build_report(memory, trades, new, min_samples):
    persistent = memory["patterns"]

    ranked = []

    for key, values in persistent.items():
        stats = validate_stats(values, key)
        n = stats["trades"]

        if n < min_samples:
            continue

        wins = stats["wins"]
        losses = stats["losses"]
        win_rate = wins / n * 100
        avg_r = stats["net_r"] / n

        ranked.append((
            key,
            n,
            win_rate,
            avg_r,
            wins,
            losses,
        ))

    weak = sorted(
        (
            item for item in ranked
            if item[2] < 45 and item[3] < 0
        ),
        key=lambda item: (
            item[3],
            item[2],
            -item[1],
        ),
    )

    strong = sorted(
        (
            item for item in ranked
            if item[2] >= 55 and item[3] > 0
        ),
        key=lambda item: (
            -item[3],
            -item[2],
            -item[1],
        ),
    )

    latest = memory.get("latest_run", {})

    lines = [
        "# گزارش یادگیری و خودارزیابی ربات",
        "",
        f"زمان به‌روزرسانی: {memory['updated_at']}",
        f"معاملات موجود در گزارش‌ها: {len(trades)} | معاملات جدید و یکتا: {len(new)}",
        f"برد جدید: {latest.get('wins', 0)} | باخت جدید: {latest.get('losses', 0)}",
        f"بازارها: {', '.join(latest.get('market_types', [])) or 'نامشخص'}",
        "معاملات ردشده توسط محدودیت پرتفوی از آمار یادگیری حذف شدند.",
        "",
        "## الگوهای تاریخی ضعیف",
        "",
    ]

    if weak:
        for key, n, wr, avg_r, wins, losses in weak[:20]:
            lines.append(
                f"- `{key}` — {n} معامله، برد {wr:.1f}%، "
                f"باخت {losses}، میانگین {avg_r:.3f}R"
            )
    else:
        lines.append(
            f"- هنوز الگوی ضعیف با حداقل {min_samples} نمونه و شواهد منفی کافی وجود ندارد."
        )

    lines += [
        "",
        "## الگوهای تاریخی موفق",
        "",
    ]

    if strong:
        for key, n, wr, avg_r, wins, losses in strong[:15]:
            lines.append(
                f"- `{key}` — {n} معامله، برد {wr:.1f}%، "
                f"میانگین {avg_r:.3f}R"
            )
    else:
        lines.append(
            "- هنوز نمونه کافی برای اعلام الگوی موفق وجود ندارد."
        )

    lines += [
        "",
        "## فرضیه‌های قابل آزمایش",
        "",
    ]

    if weak:
        for key, n, wr, avg_r, *_ in weak[:10]:
            if key.startswith("context="):
                lines.append(
                    f"- در شرایط `{key[8:]}` ورودها فعلاً ضعیف‌اند؛ "
                    f"یک نسخه آزمایشی جداگانه بساز و خارج از نمونه تست کن "
                    f"(n={n}, WR={wr:.1f}%, avg={avg_r:.3f}R)."
                )
            else:
                lines.append(
                    f"- اثر `{key}` را در نسخه آزمایشی جداگانه بررسی کن؛ "
                    f"فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n={n})."
                )
    else:
        lines.append(
            "- با داده فعلی، تغییر خودکار پارامترها توجیه آماری ندارد؛ "
            "جمع‌آوری داده ادامه یابد."
        )

    lines += [
        "",
        "## سیاست انتخاب نسخه",
        "",
        "- حافظه از معاملات یکتا ساخته می‌شود؛ اجرای دوباره همان معامله دوباره شمرده نمی‌شود.",
        "- شناسه تمام معاملات پردازش‌شده نگهداری می‌شود تا حذف شناسه‌های قدیمی باعث شمارش دوباره نشود.",
        "- آمار بر اساس بازار، جهت، رژیم روند، نوسان، RSI، حجم و برچسب خبر تفکیک می‌شود.",
        "- نتایج مالی بر اساس PnL تحقق‌یافته پرتفوی اولویت دارند؛ در نبود آن از R استفاده می‌شود.",
        "- الگوهای تاریخی فرضیه‌اند، نه اثبات علت و معلول.",
        "- هیچ فیلتر یا پارامتری به‌صورت خودکار فعال نمی‌شود.",
        "- نسخه پیشنهادی باید روی داده خارج از نمونه و با کارمزد و لغزش ارزیابی شود.",
        "- معیار انتخاب: بازده خالص، Profit Factor، افت سرمایه، میانگین R و تعداد نمونه؛ نه فقط درصد برد.",
        "- اگر آزمون مستقل بهتر نبود، نسخه قبلی حفظ می‌شود.",
    ]

    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(
        description="Learn transparent statistics from backtest reports"
    )

    parser.add_argument(
        "--trades",
        nargs="+",
        required=True,
    )

    parser.add_argument(
        "--memory",
        default="learning_memory.json",
    )

    parser.add_argument(
        "--report",
        default="hourly_learning_report.md",
    )

    parser.add_argument(
        "--min-samples",
        type=int,
        default=20,
    )

    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help="Allow absent reports (not recommended for scheduled learning)",
    )

    args = parser.parse_args()

    if args.min_samples < 1:
        raise SystemExit("--min-samples must be at least 1")

    trades = load_trades(
        args.trades,
        require_all=not args.allow_missing,
    )

    memory = load_memory(args.memory)

    # Keep all IDs. Truncating this list would allow old trades to be counted
    # again when their IDs fall outside the retained window.
    seen = set(memory["seen_trade_ids"])

    new = []

    for trade in trades:
        identity = trade_identity(trade)

        if identity in seen:
            continue

        seen.add(identity)
        new.append(trade)

    persistent = memory["patterns"]

    current = defaultdict(empty_stats)

    for trade in new:
        update_stats(current, trade)

    for key, values in current.items():
        old = persistent.setdefault(key, empty_stats())

        for field in ("trades", "wins", "losses", "breakeven"):
            old[field] += int(values[field])

        for field in ("net_r", "sum_r2"):
            old[field] += float(values[field])

        # Reject corrupted or non-finite accumulated statistics.
        persistent[key] = validate_stats(old, key)

    now = datetime.now(timezone.utc).isoformat()

    memory["updated_at"] = now
    memory["seen_trade_ids"] = sorted(seen)

    memory["latest_run"] = {
        "trades_in_reports": len(trades),
        "new_unique_trades": len(new),
        "wins": sum(outcome(t)[0] > 0 for t in new),
        "losses": sum(outcome(t)[0] < 0 for t in new),
        "breakeven": sum(outcome(t)[0] == 0 for t in new),
        "market_types": sorted({
            str(t.get("market_type") or "unknown")
            for t in trades
        }),
    }

    report = build_report(
        memory,
        trades,
        new,
        args.min_samples,
    )

    # Write the report first. If it fails, do not advance persistent memory.
    atomic_write_text(args.report, report)
    atomic_write_json(args.memory, memory)

    print("\n".join(report.splitlines()[:9]))
    print(f"\nSaved memory: {args.memory}")
    print(f"Saved report: {args.report}")


if __name__ == "__main__":
    main()
