from __future__ import annotations


class BidIQError(Exception):
    """User-facing pipeline error."""

    def __init__(
        self,
        message: str,
        *,
        step: str | None = None,
        code: str = "PIPELINE",
        retryable: bool = False,
    ):
        super().__init__(message)
        self.step = step
        self.code = code
        self.retryable = retryable

    def to_dict(self) -> dict:
        return {
            "message": str(self),
            "step": self.step,
            "code": self.code,
            "retryable": self.retryable,
        }


class LLMError(BidIQError):
    def __init__(self, message: str, *, step: str | None = None, retryable: bool = False):
        super().__init__(message, step=step, code="LLM", retryable=retryable)


class RateLimitError(LLMError):
    def __init__(self, message: str = "Provider rate limit hit. Wait a few seconds and retry.", *, step: str | None = None):
        super().__init__(message, step=step, retryable=True)
        self.code = "RATE_LIMIT"


class ParseError(LLMError):
    def __init__(self, message: str = "Model returned JSON that could not be parsed.", *, step: str | None = None):
        super().__init__(message, step=step, retryable=False)
        self.code = "PARSE"


class KnowledgeError(BidIQError):
    def __init__(self, message: str, *, step: str | None = None):
        super().__init__(message, step=step, code="KNOWLEDGE", retryable=False)


def classify_error(exc: BaseException, step: str | None = None) -> BidIQError:
    if isinstance(exc, BidIQError):
        if step and not exc.step:
            exc.step = step
        return exc
    text = str(exc).lower()
    name = type(exc).__name__.lower()
    if any(token in text or token in name for token in ("429", "rate_limit", "rate limit", "too many requests", "over capacity")):
        return RateLimitError(str(exc) or "Rate limit", step=step)
    if any(token in text for token in ("authentication", "invalid api key", "unauthorized", "401")):
        return LLMError(
            "LLM authentication failed. Check GROQ_API_KEY / OPENAI_API_KEY in .env.",
            step=step,
        )
    if any(token in text for token in ("json", "validation error", "expecting value")):
        return ParseError(str(exc), step=step)
    return BidIQError(str(exc) or type(exc).__name__, step=step, code="PIPELINE")
