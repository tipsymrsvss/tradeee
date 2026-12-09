"""Lightweight crypto-news risk overlay using public RSS feeds.

No API key is required. Sentiment is a transparent keyword heuristic, not an LLM.
If feeds fail, scanner degrades to neutral and records the failure; it never
pretends that missing news data means the market is safe.
"""
from __future__ import annotations
import json, os, re, time, hashlib
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from urllib.parse import quote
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
POSITIVE = {"approval":2,"approved":2,"adoption":1,"partnership":1,"inflow":1,"surge":2,"rally":2,"record high":2,"bullish":2,"upgrade":1,"etf inflow":2,"rate cut":2}
NEGATIVE = {"hack":-4,"hacked":-4,"exploit":-4,"breach":-4,"insolvency":-5,"bankrupt":-5,"ban":-3,"lawsuit":-2,"charged":-2,"investigation":-2,"outflow":-2,"liquidation":-3,"crash":-4,"collapse":-4,"fraud":-4,"depeg":-5,"delist":-3,"rate hike":-2,"war":-2,"bearish":-2}


def _read_cache():
    try:
        with open(CACHE_PATH, encoding="utf-8") as f: return json.load(f)
    except Exception: return {}


def _write_cache(data):
    tmp = CACHE_PATH + ".tmp"
    with open(tmp,"w",encoding="utf-8") as f: json.dump(data,f,ensure_ascii=False,indent=2)
    os.replace(tmp,CACHE_PATH)


def _sentiment(text):
    """Word-boundary sentiment so 'hack' doesn't match 'hackathon'."""
    t = text.lower()
    score = 0
    for word, weight in POSITIVE.items():
        if re.search(r"\b" + re.escape(word) + r"\b", t):
            score += weight
    for word, weight in NEGATIVE.items():
        if re.search(r"\b" + re.escape(word) + r"\b", t):
            score += weight
    return max(-5, min(5, score))


def _archive_snapshot(items, available_at=None):
    """Persist when a headline first became observable to this bot."""
    available_at = int(available_at or time.time())
    try:
        try:
            with open(HISTORY_PATH, encoding="utf-8") as f:
                history = json.load(f)
            if not isinstance(history, list):
                history = []
        except FileNotFoundError:
            history = []
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[WARN] Existing news archive is unreadable; preserving it: {exc}")
            return
        if not isinstance(history, list):
            print("[WARN] Existing news archive has an invalid format; preserving it.")
            return
        known = {x.get("id") for x in history if isinstance(x, dict)}
        for item in items:
            if not isinstance(item, dict):
                continue
            identity = hashlib.sha1((str(item.get("title", "")) + str(item.get("url", ""))).encode("utf-8")).hexdigest()
            if identity in known:
                continue
            history.append({"id": identity, "available_at": available_at,
                "published": int(item.get("published", available_at)),
                "title": str(item.get("title", "")), "url": str(item.get("url", "")),
                "score": int(item.get("score", 0))})
            known.add(identity)
        history.sort(key=lambda x: int(x.get("available_at", 0)))
        history = history[-MAX_HISTORY_ITEMS:]
        tmp = HISTORY_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False)
        os.replace(tmp, HISTORY_PATH)
    except Exception as exc:
        print(f"[WARN] Could not archive historical news: {exc}")


def load_news_history(path=None):
    path = path or HISTORY_PATH
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def fetch_news(force=False, max_age_sec=600):
    cache = _read_cache()
    now = int(time.time())
    if not force and cache.get("fetched_at",0) and now-cache["fetched_at"] < max_age_sec:
        cached_items = cache.get("items", [])
        _archive_snapshot(cached_items, now)
        return cached_items, cache.get("status","cached")
    items, errors = {}, []
    headers={"User-Agent":"Mozilla/5.0 (compatible; MarketResearchBot/1.0)"}
    for url in FEEDS:
        try:
            response=requests.get(url,headers=headers,timeout=12)
            response.raise_for_status()
            root=ET.fromstring(response.content)
            for node in root.findall(".//item"):
                title=(node.findtext("title") or "").strip()
                link=(node.findtext("link") or "").strip()
                pub=(node.findtext("pubDate") or "").strip()
                if not title: continue
                try: published=int(parsedate_to_datetime(pub).timestamp()) if pub else now
                except Exception: published=now
                if now-published > 48*3600: continue
                key=hashlib.sha1((title+link).encode()).hexdigest()
                items[key]={"title":title,"url":link,"published":published,"score":_sentiment(title)}
        except Exception as exc: errors.append(str(exc)[:180])
    result=sorted(items.values(),key=lambda x:x["published"],reverse=True)[:100]
    status="ok" if result else ("unavailable" if errors else "empty")
    _write_cache({"fetched_at":now,"status":status,"items":result,"errors":errors[:3]})
    _archive_snapshot(result, now)
    return result,status


def _assess_items(symbol, news_items, enabled=True, as_of=None, archived=False):
    if not enabled:
        return {"band":"disabled","score":0,"count":0,"block":False,"headlines":[]}
    base=symbol.split("/")[0].split(":")[0].upper()
    aliases={"BTC":"bitcoin","ETH":"ethereum","XRP":"ripple","DOGE":"dogecoin","SOL":"solana","BNB":"binance coin","ADA":"cardano","AVAX":"avalanche"}
    specific_terms = set()
    if base:
        specific_terms.add(base.lower())
    alias = aliases.get(base)
    if alias:
        specific_terms.add(alias.lower())
    macro_terms=("federal reserve","inflation","interest rate","crypto market","cryptocurrency","bitcoin","ethereum","exchange","sec ","stablecoin")
    cutoff = int(as_of if as_of is not None else time.time())
    symbol_specific, macro_only = [], []
    for item in news_items:
        if archived and (int(item.get("available_at", 0)) > cutoff or int(item.get("published", 0)) > cutoff):
            continue
        title=item.get("title","")
        low=title.lower()
        is_specific = any(t and re.search(r"\b" + re.escape(t) + r"\b", low) for t in specific_terms)
        is_macro = any(t in low for t in macro_terms)
        published = int(item.get("published", cutoff))
        if not (0 <= cutoff - published <= 24 * 3600):
            continue
        if is_specific:
            symbol_specific.append(item)
        elif is_macro:
            macro_only.append(item)
    symbol_specific.sort(key=lambda x: int(x.get("published", 0)), reverse=True)
    macro_only.sort(key=lambda x: int(x.get("published", 0)), reverse=True)
    # Symbol-specific news is weighted at 1.0, macro news only at 0.3.
    specific_score = sum(int(x.get("score", 0)) for x in symbol_specific[:15])
    macro_score = int(0.3 * sum(int(x.get("score", 0)) for x in macro_only[:10]))
    total_score = max(-10, min(10, specific_score + macro_score))
    # Only symbol-specific severe news can veto; broad macro panic cannot.
    severe = any(int(x.get("score", 0)) <= -4 for x in symbol_specific)
    band = "strong_negative" if total_score <= -5 else "negative" if total_score < 0 else "positive" if total_score > 0 else "neutral"
    headlines = [x["title"] for x in (symbol_specific + macro_only)[:3]]
    return {"band": band, "score": total_score,
            "count": len(symbol_specific) + len(macro_only),
            "block": bool(severe or total_score <= -7), "headlines": headlines}


def assess_symbol(symbol, news_items, enabled=True):
    return _assess_items(symbol, news_items, enabled=enabled)


def assess_symbol_at(symbol, archived_items, timestamp, enabled=True):
    return _assess_items(symbol, archived_items, enabled=enabled, as_of=timestamp, archived=True)


def apply_news_overlay(signal, assessment, cfg):
    """Modify score/risk or reject a signal; hard negative news is non-overridable."""
    if not cfg.get("enabled",True): return signal
    if assessment.get("block") and cfg.get("block_severe_negative",True): return None
    out=dict(signal)
    score=float(out.get("confidence_score",0))
    news_score=int(assessment.get("score",0))
    adjustment=max(-8,min(4,news_score*float(cfg.get("score_weight",1.0))))
    score=max(0,min(100,score+adjustment))
    out["confidence_score"]=round(score,1)
    out["news_sentiment_band"]=assessment.get("band","neutral")
    out["news_sentiment_score"]=news_score
    out["news_headlines"]=assessment.get("headlines",[])
    out["news_count"]=assessment.get("count",0)
    high_min=float(cfg.get("high_score",78)); limited_min=float(cfg.get("limited_score",68))
    if score < limited_min: return None
    
    out["quality"]="HIGH" if score>=high_min else "LIMITED"
    
    # FIXED RISK MULTIPLIER LOGIC (Ensures positive news never increases risk above original)
    current_risk = float(out.get("suggested_risk_multiplier", 1.0))
    if out["quality"] == "HIGH":
        out["suggested_risk_multiplier"] = min(current_risk, 1.0)
    else:
        out["suggested_risk_multiplier"] = min(current_risk, float(cfg.get("limited_risk_multiplier", 0.25)))
        
    if news_score<0: 
        out["suggested_risk_multiplier"]*=float(cfg.get("negative_news_risk_multiplier",0.5))
        
    out["reason"] = str(out.get("reason",""))+f" | News: {assessment.get('band')} ({news_score:+d}, {assessment.get('count',0)} headlines)"
    return out
