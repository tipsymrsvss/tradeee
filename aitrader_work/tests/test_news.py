from news_analysis import assess_symbol, apply_news_overlay

def test_severe_negative_news_blocks_signal():
    items=[{"title":"Bitcoin exchange hacked after major exploit","score":-5,"published":9999999999}]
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
