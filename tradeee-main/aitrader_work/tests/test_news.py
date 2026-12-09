
import time

from news_analysis import (
    assess_symbol,
    assess_symbol_at,
    apply_news_overlay,
)


def test_severe_negative_news_blocks_signal():
    items = [{
        "title": "Bitcoin exchange hacked after major exploit",
        "score": -5,
        "published": int(time.time()),
    }]

    result = assess_symbol("BTC/USDT", items)

    assert result["block"] is True

    signal = {
        "confidence_score": 90,
        "quality": "HIGH",
        "suggested_risk_multiplier": 1.0,
    }

    assert apply_news_overlay(
        signal,
        result,
        {"enabled": True},
    ) is None


def test_positive_news_cannot_create_signal():
    assessment = {
        "band": "positive",
        "score": 4,
        "count": 1,
        "block": False,
        "headlines": [],
    }

    signal = {
        "confidence_score": 60,
        "quality": "LIMITED",
        "suggested_risk_multiplier": 0.25,
    }

    assert apply_news_overlay(
        signal,
        assessment,
        {
            "enabled": True,
            "limited_score": 68,
        },
    ) is None


def test_neutral_news_keeps_valid_signal():
    assessment = {
        "band": "neutral",
        "score": 0,
        "count": 0,
        "block": False,
        "headlines": [],
    }

    signal = {
        "confidence_score": 82,
        "quality": "HIGH",
        "suggested_risk_multiplier": 1.0,
    }

    result = apply_news_overlay(
        signal,
        assessment,
        {"enabled": True},
    )

    assert result is not None
    assert result["quality"] == "HIGH"


def test_historical_news_is_not_used_before_bot_observed_it():
    archive = [{
        "title": "Bitcoin exchange hacked",
        "score": -5,
        "published": 100,
        "available_at": 200,
    }]

    before_observed = assess_symbol_at(
        "BTC/USDT",
        archive,
        150,
    )

    after_observed = assess_symbol_at(
        "BTC/USDT",
        archive,
        250,
    )

    assert before_observed["count"] == 0
    assert after_observed["block"] is True


def test_historical_news_is_not_used_before_publication():
    archive = [{
        "title": "Bitcoin exchange hacked",
        "score": -5,
        "published": 200,
        "available_at": 200,
    }]

    before_publication = assess_symbol_at(
        "BTC/USDT",
        archive,
        150,
    )

    after_publication = assess_symbol_at(
        "BTC/USDT",
        archive,
        250,
    )

    assert before_publication["count"] == 0
    assert after_publication["block"] is True


def test_disabled_news_does_not_change_signal():
    signal = {
        "confidence_score": 85,
        "quality": "HIGH",
        "suggested_risk_multiplier": 1.0,
    }

    assessment = {
        "band": "negative",
        "score": -5,
        "count": 2,
        "block": True,
        "headlines": [],
    }

    result = apply_news_overlay(
        signal,
        assessment,
        {"enabled": False},
    )

    assert result == signal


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


def test_negative_news_can_reduce_risk_multiplier():
    signal = {
        "confidence_score": 85,
        "quality": "HIGH",
        "suggested_risk_multiplier": 1.0,
    }

    assessment = {
        "band": "negative",
        "score": -2,
        "count": 1,
        "block": False,
        "headlines": [],
    }

    result = apply_news_overlay(
        signal,
        assessment,
        {
            "enabled": True,
            "negative_risk_multiplier": 0.5,
        },
    )

    if result is not None:
        assert result["suggested_risk_multiplier"] <= 1.0


def test_empty_news_does_not_block_valid_signal():
    assessment = {
        "band": "neutral",
        "score": 0,
        "count": 0,
        "block": False,
        "headlines": [],
    }

    signal = {
        "confidence_score": 85,
        "quality": "HIGH",
        "suggested_risk_multiplier": 1.0,
    }

    result = apply_news_overlay(
        signal,
        assessment,
        {"enabled": True},
    )

    assert result is not None
    assert result["quality"] == "HIGH"


def test_future_news_is_not_used_in_historical_assessment():
    archive = [{
        "title": "Bitcoin exchange hacked",
        "score": -5,
        "published": 300,
        "available_at": 300,
    }]

    result = assess_symbol_at(
        "BTC/USDT",
        archive,
        200,
    )

    assert result["count"] == 0
    assert result["block"] is False


def test_assessment_returns_expected_structure():
    result = assess_symbol(
        "BTC/USDT",
        [],
    )

    assert isinstance(result, dict)
    assert "band" in result
    assert "score" in result
    assert "count" in result
    assert "block" in result
    assert "headlines" in result
