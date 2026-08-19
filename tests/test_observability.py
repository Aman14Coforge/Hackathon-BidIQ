from app.errors import RateLimitError, classify_error
from app.usage import estimate_cost_usd


def test_classify_rate_limit():
    err = classify_error(Exception("Error 429: rate_limit_exceeded"), step="fit")
    assert isinstance(err, RateLimitError)
    assert err.retryable
    assert err.step == "fit"
    assert err.code == "RATE_LIMIT"


def test_classify_auth():
    err = classify_error(Exception("401 Unauthorized invalid api key"))
    assert err.code == "LLM"
    assert "authentication" in str(err).lower() or "API" in str(err)


def test_llama_cost_estimate():
    usd = estimate_cost_usd("llama-3.3-70b-versatile", 1_000_000, 1_000_000)
    assert round(usd, 2) == 1.38
