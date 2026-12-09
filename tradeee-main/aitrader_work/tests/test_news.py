import time
from news_analysis import assess_symbol, apply_news_overlay

def test_severe_negative_news_blocks_signal():
    items=[{"title":"Bitcoin exchange hacked after major exploit","score":-5,"published":int(time.time())}]
    result=assess_symbol("BTC/USDT",items)
    assert result["block"] is True
    sig={"confidence_score":90,"quality":"HIGH","suggested_risk_multiplier":1.0}
    assert apply_news_overlay(sig,result,{"enabled":True}) is None

def test_positive_news_cannot_create_signal():
    assessment={"band":"positive","score":4,"count":1,"block":False,"headlines":[]}
    assert apply_news_overlay({"confidence_score":60},assessment,{"enabled":True,"limited_score":68}) is None

def test_neutral_news_keeps_valid_signal():
    assessment={"band":"neutral","score":0,"count":0,"block":False,"headlines":[]}
    out=apply_news_overlay({"confidence_score":82,"quality":"HIGH","suggested_risk_multiplier":1.0},assessment,{"enabled":True})
    assert out and out["quality"]=="HIGH"

def test_historical_news_is_not_used_before_bot_observed_it():
    from news_analysis import assess_symbol_at
    archive = [{
        "title": "Bitcoin exchange hacked",
        "score": -5,
        "published": 100,
        "available_at": 200,
    }]
    before_observed = assess_symbol_at("BTC/USDT", archive, 150)
    after_observed = assess_symbol_at("BTC/USDT", archive, 250)
    assert before_observed["count"] == 0
    assert after_observed["block"] is True

def test_news_overlay_does_not_increase_risk_multiplier():
    signal = {
        "confidence_score": 85,
        "quality": "HIGH",
        "suggested_risk_multiplier": 0.5,
    }
    assessment = {
        "band": "positive",
        "score": 3,
        "count": 1,
        "block": False,
        "headlines": [],
    }
    result = apply_news_overlay(
        signal,
        assessment,
        {
            "enabled": True,
            "score_weight": 1.0,
        },
    )
    assert result is not None
    assert result["suggested_risk_multiplier"] <= 0.5
