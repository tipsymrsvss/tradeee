"""Persistent, transparent learning from historical market regimes and trade outcomes.

It learns empirical context/outcome statistics and proposes filters. It never
rewrites the live strategy from a single backtest; candidates require a separate
out-of-sample walk-forward evaluation before promotion.
"""
import argparse
import csv
import hashlib
import json
import os
from collections import defaultdict
from datetime import datetime, timezone


def bucket(value, edges, labels):
    """Return a stable numeric bucket label (kept for simple unit tests/tools)."""
    try:
        x = float(value)
    except (TypeError, ValueError):
        return "unknown"
    for edge, label in zip(edges, labels):
        if x < edge:
            return label
    return labels[-1] + "+"


def _num(value, default=0.0):
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def load_trades(paths, require_all=True):
    rows = []
    missing = [path for path in paths if not os.path.isfile(path)]
    if missing and require_all:
        raise FileNotFoundError("Missing required trade reports: " + ", ".join(missing))
    for path in paths:
        if not os.path.isfile(path):
            continue
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise ValueError(f"Trade report has no CSV header: {path}")
            for row in reader:
                if str(row.get("portfolio_status", "")).upper() == "SKIPPED":
                    continue
                rows.append(dict(row))
    return rows


def trade_identity(t):
    raw = "|".join(str(t.get(k, "")) for k in ("market_type", "symbol", "strategy", "side", "entry_time"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def outcome(t):
    r = _num(t.get("r_multiple"))
    raw_pnl = t.get("pnl_quote")
    if raw_pnl not in (None, ""):
        pnl = _num(raw_pnl)
        won = 1 if pnl > 1e-12 else -1 if pnl < -1e-12 else 0
    else:
        won = 1 if r > 1e-12 else -1 if r < -1e-12 else 0
    return won, r


def context_keys(t):
    dims = {
        "market": t.get("market_type") or "unknown",
        "side": t.get("side") or "unknown",
        "trend": t.get("trend_regime") or t.get("regime") or "unknown",
        "volatility": t.get("volatility_regime") or "unknown",
        "rsi": t.get("rsi_band") or "unknown",
        "volume": t.get("volume_band") or "unknown",
        "news": t.get("news_sentiment_band") or "unknown",
    }
    keys = [f"{k}={v}" for k, v in dims.items()]
    keys.append("context=" + "|".join(f"{k}:{v}" for k, v in dims.items()))
    return keys


def update_stats(stats, t):
    won, r = outcome(t)
    for key in context_keys(t):
        row = stats[key]
        row["trades"] += 1
        row["wins"] += int(won > 0)
        row["losses"] += int(won < 0)
        row["breakeven"] += int(won == 0)
        row["net_r"] += r
        row["sum_r2"] += r * r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", nargs="+", required=True)
    ap.add_argument("--memory", default="learning_memory.json")
    ap.add_argument("--report", default="hourly_learning_report.md")
    ap.add_argument("--min-samples", type=int, default=20)
    ap.add_argument("--allow-missing", action="store_true",
                    help="Allow absent reports (not recommended for scheduled learning)")
    args = ap.parse_args()

    trades = load_trades(args.trades, require_all=not args.allow_missing)
    if os.path.exists(args.memory):
        try:
            with open(args.memory, encoding="utf-8") as f:
                memory = json.load(f)
            if not isinstance(memory, dict):
                raise ValueError("Learning memory root must be a JSON object")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise SystemExit(f"Refusing to overwrite unreadable learning memory {args.memory}: {exc}")
    else:
        memory = {}

    # --- seen_trade_ids: keep as {hash: entry_ts_ms} so trimming is FIFO by time ---
    seen_raw = memory.get("seen_trade_ids", [])
    if isinstance(seen_raw, list):
        seen = {h: 0 for h in seen_raw}
    elif isinstance(seen_raw, dict):
        seen = dict(seen_raw)
    else:
        seen = {}

    new = []
    for trade in trades:
        tid = trade_identity(trade)
        if tid not in seen:
            try:
                ts = int(datetime.fromisoformat(trade.get("entry_time", "")).timestamp() * 1000)
            except (ValueError, TypeError, AttributeError):
                ts = 0
            seen[tid] = ts
            new.append(trade)

    if len(seen) > 250000:
        items = sorted(seen.items(), key=lambda kv: kv[1])
        seen = dict(items[-250000:])

    persistent = memory.setdefault("patterns", {})
    current = defaultdict(lambda: {"trades": 0, "wins": 0, "losses": 0, "breakeven": 0, "net_r": 0.0, "sum_r2": 0.0})
    for trade in new:
        update_stats(current, trade)
    for key, val in current.items():
        old = persistent.setdefault(key, {"trades": 0, "wins": 0, "losses": 0, "breakeven": 0, "net_r": 0.0, "sum_r2": 0.0})
        for field in ("trades", "wins", "losses", "breakeven"):
            old[field] = int(old.get(field, 0)) + int(val[field])
        for field in ("net_r", "sum_r2"):
            old[field] = float(old.get(field, 0.0)) + float(val[field])

    memory["updated_at"] = datetime.now(timezone.utc).isoformat()
    memory["seen_trade_ids"] = seen
    memory["latest_run"] = {
        "trades_in_reports": len(trades), "new_unique_trades": len(new),
        "wins": sum(outcome(t)[0] > 0 for t in new),
        "losses": sum(outcome(t)[0] < 0 for t in new),
        "market_types": sorted({t.get("market_type", "unknown") for t in trades}),
    }
    memory_tmp = args.memory + ".tmp"
    with open(memory_tmp, "w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=2)
    os.replace(memory_tmp, args.memory)

    ranked = []
    for key, v in persistent.items():
        n = int(v.get("trades", 0))
        if n < args.min_samples:
            continue
        wins, losses = int(v.get("wins", 0)), int(v.get("losses", 0))
        wr = wins / n * 100
        avg_r = float(v.get("net_r", 0)) / n
        ranked.append((key, n, wr, avg_r, wins, losses))
    weak = sorted((x for x in ranked if x[2] < 45 and x[3] < 0), key=lambda x: (x[3], x[2], -x[1]))
    strong = sorted((x for x in ranked if x[2] >= 55 and x[3] > 0), key=lambda x: (-x[3], -x[2], -x[1]))

    lines = ["# گزارش یادگیری و خودارزیابی ربات", "", f"زمان به‌روزرسانی: {memory['updated_at']}",
             f"معاملات موجود در گزارش‌ها: {len(trades)} | معاملات جدید و یکتا: {len(new)}",
             f"برد جدید: {memory['latest_run']['wins']} | باخت جدید: {memory['latest_run']['losses']}",
             f"بازارها: {', '.join(memory['latest_run']['market_types']) or 'نامشخص'}",
             f"معاملات ردشده توسط محدودیت پرتفوی از آمار یادگیری حذف شدند.",
             "",
             "## الگوهای تاریخی ضعیف", ""]
    if weak:
        for key, n, wr, avg_r, wins, losses in weak[:20]:
            lines.append(f"- `{key}` — {n} معامله، برد {wr:.1f}%، باخت {losses}، میانگین {avg_r:.3f}R")
    else:
        lines.append(f"- هنوز الگوی ضعیف با حداقل {args.min_samples} نمونه و شواهد منفی کافی وجود ندارد.")
    lines += ["", "## الگوهای تاریخی موفق", ""]
    if strong:
        for key, n, wr, avg_r, wins, losses in strong[:15]:
            lines.append(f"- `{key}` — {n} معامله، برد {wr:.1f}%، میانگین {avg_r:.3f}R")
    else:
        lines.append("- هنوز نمونه کافی برای اعلام الگوی موفق وجود ندارد.")

    lines += ["", "## فرضیه‌های قابل آزمایش", ""]
    if weak:
        for key, n, wr, avg_r, *_ in weak[:10]:
            if key.startswith("context="):
                lines.append(f"- در شرایط `{key[8:]}` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n={n}, WR={wr:.1f}%, avg={avg_r:.3f}R).")
            else:
                lines.append(f"- اثر `{key}` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n={n}).")
    else:
        lines.append("- با داده فعلی، تغییر خودکار پارامترها توجیه آماری ندارد؛ جمع‌آوری داده ادامه یابد.")

    lines += ["", "## سیاست انتخاب نسخه", "",
              "- این حافظه از معاملات یکتا ساخته می‌شود؛ اجرای دوباره همان بک‌تست، نمونه را دوباره نمی‌شمارد.",
              "- آمار بر اساس بازار (Spot/Futures)، جهت، رژیم روند، نوسان، RSI، حجم و در صورت وجود برچسب خبر تفکیک می‌شود.",
              "- یادگیری اثر اخبار فقط وقتی معتبر است که گزارش معامله شامل news_sentiment_band و نتیجه واقعی همان معامله باشد؛ داده خبری بدون نتیجه معامله، یادگیری سود/زیان نیست.",
              "- الگوهای تاریخی فرضیه‌اند، نه اثبات علت و معلول.",
              "- هیچ فیلتر یا پارامتری صرفاً بر اساس همین پنجره ۳۰ روزه خودکار فعال نمی‌شود.",
              "- نسخه پیشنهادی باید روی بازه زمانی بعدی/داده خارج از نمونه و با کارمزد و لغزش مقایسه شود.",
              "- معیار انتخاب: بازده خالص، Profit Factor، افت سرمایه، میانگین R و تعداد نمونه؛ نه فقط درصد برد.",
              "- اگر آزمون مستقل بهتر نبود، نسخه قبلی حفظ می‌شود."]
    report_tmp = args.report + ".tmp"
    with open(report_tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(report_tmp, args.report)
    print("\n".join(lines[:9]))


if __name__ == "__main__":
    main()
