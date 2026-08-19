from __future__ import annotations

import time
from contextvars import ContextVar
from dataclasses import dataclass, field

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult

from app.config import llm_model, llm_provider
from app.logging_setup import get_logger

log = get_logger()

# USD per 1M tokens. Estimates only; provider list prices change.
PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "llama-3.1-70b-versatile": (0.59, 0.79),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-flash": (0.075, 0.30),
}

_tracker: ContextVar["UsageTracker | None"] = ContextVar("bidiq_usage", default=None)


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    key = (model or "").strip().lower()
    inlet, outlet = PRICES_PER_MILLION.get(key, (0.59, 0.79))
    return (prompt_tokens / 1_000_000) * inlet + (completion_tokens / 1_000_000) * outlet


def _message_usage(message: BaseMessage | None) -> tuple[int, int]:
    if message is None:
        return 0, 0
    meta = getattr(message, "usage_metadata", None) or {}
    if meta:
        return int(meta.get("input_tokens") or 0), int(meta.get("output_tokens") or 0)
    response_metadata = getattr(message, "response_metadata", None) or {}
    usage = response_metadata.get("token_usage") or response_metadata.get("usage") or {}
    return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)


@dataclass
class UsageEvent:
    op: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    usd: float
    ok: bool = True
    error: str | None = None


@dataclass
class UsageTracker:
    run_id: str
    provider: str
    model: str
    events: list[UsageEvent] = field(default_factory=list)
    started_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def record(
        self,
        *,
        op: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        ok: bool = True,
        error: str | None = None,
        model: str | None = None,
    ) -> UsageEvent:
        used_model = model or self.model
        usd = estimate_cost_usd(used_model, prompt_tokens, completion_tokens)
        event = UsageEvent(
            op=op,
            model=used_model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            usd=usd,
            ok=ok,
            error=error,
        )
        self.events.append(event)
        log.info(
            "llm.%s op=%s model=%s prompt=%s completion=%s cost=$%.6f latency_ms=%s ok=%s%s",
            "ok" if ok else "error",
            op,
            used_model,
            prompt_tokens,
            completion_tokens,
            usd,
            latency_ms,
            ok,
            f" error={error}" if error else "",
        )
        return event

    def record_from_message(self, message: BaseMessage | None, *, op: str, latency_ms: int) -> None:
        prompt, completion = _message_usage(message)
        self.record(op=op, prompt_tokens=prompt, completion_tokens=completion, latency_ms=latency_ms)

    def summary(self) -> dict:
        prompt = sum(event.prompt_tokens for event in self.events)
        completion = sum(event.completion_tokens for event in self.events)
        usd = sum(event.usd for event in self.events)
        elapsed_ms = int(time.time() * 1000) - self.started_ms
        return {
            "run_id": self.run_id,
            "provider": self.provider,
            "model": self.model,
            "calls": len(self.events),
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "estimated_usd": round(usd, 6),
            "elapsed_ms": elapsed_ms,
            "events": [
                {
                    "op": event.op,
                    "model": event.model,
                    "prompt_tokens": event.prompt_tokens,
                    "completion_tokens": event.completion_tokens,
                    "usd": round(event.usd, 6),
                    "latency_ms": event.latency_ms,
                    "ok": event.ok,
                    "error": event.error,
                }
                for event in self.events
            ],
        }


class TokenCallback(BaseCallbackHandler):
    def __init__(self, op: str):
        self.op = op
        self.started = time.time()
        self._recorded = False

    def _record(self, prompt_tokens: int, completion_tokens: int, model: str | None) -> None:
        if self._recorded:
            return
        tracker = current_tracker()
        if tracker is None:
            return
        self._recorded = True
        tracker.record(
            op=self.op,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=int((time.time() - self.started) * 1000),
            model=model or tracker.model,
        )

    def on_llm_end(self, response: LLMResult, **kwargs) -> None:  # type: ignore[override]
        prompt = 0
        completion = 0
        llm_output = response.llm_output or {}
        usage = llm_output.get("token_usage") or {}
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        if not prompt and not completion:
            for generations in response.generations:
                for generation in generations:
                    message = getattr(generation, "message", None)
                    p, c = _message_usage(message)
                    prompt += p
                    completion += c
        self._record(prompt, completion, str(llm_output.get("model_name") or "") or None)

    def on_chat_model_end(self, response: LLMResult, **kwargs) -> None:  # type: ignore[override]
        self.on_llm_end(response, **kwargs)


def current_tracker() -> UsageTracker | None:
    return _tracker.get()


def bind_tracker(tracker: UsageTracker):
    return _tracker.set(tracker)


def reset_tracker(token) -> None:
    _tracker.reset(token)


def new_tracker(run_id: str, provider: str, model: str) -> UsageTracker:
    return UsageTracker(run_id=run_id, provider=provider, model=model)
