from __future__ import annotations

import json
import re
import time
from typing import Any, TypeVar

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from app.errors import ParseError, classify_error
from app.llm import resolved_provider
from app.logging_setup import get_logger
from app.models import coerce_rfp_payload
from app.usage import TokenCallback, current_tracker

T = TypeVar("T", bound=BaseModel)
log = get_logger()
MAX_ATTEMPTS = 3


def invoke_model(llm: BaseChatModel, schema: type[T], prompt: str, *, op: str = "llm") -> T:
    fields = ", ".join(schema.model_fields.keys())
    messages = [
        SystemMessage(
            content=(
                "Return valid JSON only. Use these exact snake_case field names: "
                f"{fields}. Do not camelCase. No markdown. No commentary."
            )
        ),
        HumanMessage(content=prompt),
    ]
    log.info("llm.call op=%s schema=%s prompt_chars=%s", op, schema.__name__, len(prompt))
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        started = time.time()
        try:
            return _invoke_once(llm, schema, messages, op=op)
        except Exception as exc:
            last_error = exc
            wrapped = classify_error(exc, step=op)
            latency_ms = int((time.time() - started) * 1000)
            tracker = current_tracker()
            if tracker and not any(event.op == op and not event.ok for event in tracker.events[-2:]):
                tracker.record(op=op, latency_ms=latency_ms, ok=False, error=str(wrapped))
            log.warning(
                "llm.retry op=%s attempt=%s/%s retryable=%s error=%s",
                op,
                attempt,
                MAX_ATTEMPTS,
                wrapped.retryable,
                wrapped,
            )
            if not wrapped.retryable or attempt == MAX_ATTEMPTS:
                raise wrapped from exc
            time.sleep(min(2**attempt, 8))
    raise classify_error(last_error or RuntimeError("LLM call failed"), step=op)


def _supports_json_schema() -> bool:
    # Groq Llama 3.3 rejects response_format json_schema and returns 400.
    return resolved_provider() not in {"groq"}


def _bind_json_object(llm: BaseChatModel) -> BaseChatModel:
    if resolved_provider() == "groq":
        return llm.bind(response_format={"type": "json_object"})
    return llm


def _invoke_once(llm: BaseChatModel, schema: type[T], messages: list, *, op: str) -> T:
    callback = TokenCallback(op)
    config = {"callbacks": [callback]}
    bound = _bind_json_object(llm)
    if _supports_json_schema():
        try:
            structured = bound.with_structured_output(schema, include_raw=True)
            result = structured.invoke(messages, config=config)
            parsed, raw = _unpack_structured(result)
            if parsed is not None:
                return parsed
            if raw is not None:
                return _parse_from_message(schema, raw)
        except Exception as exc:
            log.info("llm.structured_failed op=%s fallback=raw error=%s", op, exc)
    raw = bound.invoke(messages, config=config)
    return _parse_from_message(schema, raw)


def _unpack_structured(result: Any) -> tuple[Any, Any]:
    if isinstance(result, dict):
        return result.get("parsed"), result.get("raw")
    parsed = getattr(result, "parsed", None)
    raw = getattr(result, "raw", None)
    if parsed is not None or raw is not None:
        return parsed, raw
    return result, None


def _parse_from_message(schema: type[T], raw: Any) -> T:
    if isinstance(raw, schema):
        return raw
    text = raw.content if hasattr(raw, "content") else str(raw)
    if isinstance(text, list):
        text = "".join(
            block.get("text", "") if isinstance(block, dict) else str(block) for block in text
        )
    try:
        payload = _normalize_payload(schema, _parse_json(str(text)))
        return schema.model_validate(payload)
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        raise ParseError(str(exc)) from exc


def _to_snake(key: str) -> str:
    text = re.sub(r"[\s\-]+", "_", str(key).strip())
    text = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", text)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    return text.lower().strip("_")


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "\n".join(part for part in (_stringify(item) for item in value) if part)
    if isinstance(value, dict):
        for key in ("content", "text", "body", "value"):
            if key in value:
                return _stringify(value[key])
        parts = []
        for key, item in value.items():
            text = _stringify(item)
            if text:
                parts.append(f"{key}: {text}")
        return "\n".join(parts)
    return str(value).strip()


def _pick(pool: dict[str, Any], *names: str) -> str:
    for name in names:
        value = pool.get(name)
        if value in (None, "", [], {}):
            continue
        if isinstance(value, dict) and not any(key in value for key in ("content", "text", "body", "value")):
            continue
        return _stringify(value)
    return ""


def _flatten_dict(data: dict[str, Any]) -> dict[str, Any]:
    pool: dict[str, Any] = {}
    for key, value in data.items():
        pool[_to_snake(key)] = value
        if isinstance(value, dict) and key.lower() in {
            "proposal",
            "bid",
            "sections",
            "content",
            "generated_bid",
            "generatedbid",
        }:
            pool.update(_flatten_dict(value))
        elif isinstance(value, list) and key.lower() in {"sections", "proposal", "bid"}:
            for item in value:
                if not isinstance(item, dict):
                    continue
                title = item.get("title") or item.get("name") or item.get("section") or ""
                body = item.get("content") or item.get("text") or item.get("body") or item
                if title:
                    pool[_to_snake(str(title))] = body
    return pool


def coerce_generated_bid(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    pool = _flatten_dict(data)
    sections = {
        "executive_summary": _pick(pool, "executive_summary", "summary", "exec_summary"),
        "client_understanding": _pick(
            pool, "client_understanding", "understanding", "client_needs", "client_overview"
        ),
        "proposed_solution": _pick(pool, "proposed_solution", "solution", "approach", "proposal"),
        "architecture_and_technology": _pick(
            pool, "architecture_and_technology", "architecture", "technology", "tech_stack"
        ),
        "relevant_experience": _pick(
            pool, "relevant_experience", "experience", "case_studies", "past_performance"
        ),
        "security_and_compliance": _pick(
            pool, "security_and_compliance", "security", "compliance"
        ),
        "delivery_and_resources": _pick(
            pool, "delivery_and_resources", "delivery", "resources", "resourcing", "team"
        ),
        "risks_and_assumptions": _pick(
            pool, "risks_and_assumptions", "risks", "assumptions", "risks_assumptions"
        ),
    }
    citations = pool.get("citations") or pool.get("sources") or pool.get("evidence") or []
    if isinstance(citations, str):
        citations = [citations]
    if not isinstance(citations, list):
        citations = []
    citations = [str(item).strip() for item in citations if str(item).strip()]
    leftover = [
        f"{key}: {_stringify(value)}"
        for key, value in pool.items()
        if key
        not in {
            *sections,
            "citations",
            "sources",
            "evidence",
            "bid_recommendation",
            "recommendation",
            "overall_score",
        }
        and isinstance(value, (str, list, dict))
        and _stringify(value)
        and key
        not in {
            "proposal",
            "bid",
            "sections",
            "content",
            "generated_bid",
        }
    ]
    if leftover and not any(sections.values()):
        sections["executive_summary"] = "\n\n".join(leftover)
    for key, text in sections.items():
        if not text:
            sections[key] = "Not separately provided; see other sections."
    return {**sections, "citations": citations}


def coerce_val_result(data: Any) -> dict[str, Any]:
    if isinstance(data, list):
        data = {"rows": data}
    if not isinstance(data, dict):
        return {"rows": [], "unsupported_claims": []}
    pool = {_to_snake(key): value for key, value in data.items()}
    rows_in = pool.get("rows") or pool.get("items") or pool.get("coverage") or pool.get("results") or []
    rows = []
    for item in rows_in:
        if not isinstance(item, dict):
            continue
        row = {_to_snake(key): value for key, value in item.items()}
        row["requirement_id"] = row.get("requirement_id") or row.get("id") or ""
        rows.append(row)
    claims = pool.get("unsupported_claims") or pool.get("unsupported") or pool.get("flags") or []
    if isinstance(claims, str):
        claims = [claims]
    claim_texts = []
    for item in claims:
        if isinstance(item, dict):
            claim_texts.append(str(item.get("claim") or item.get("text") or item))
        else:
            claim_texts.append(str(item))
    return {"rows": rows, "unsupported_claims": [text for text in claim_texts if text]}


def _normalize_payload(schema: type[BaseModel], payload: Any) -> Any:
    name = schema.__name__
    if name == "RfpExtraction":
        return coerce_rfp_payload(payload)
    if name == "_GeneratedBid":
        return coerce_generated_bid(payload)
    if name == "_ValResult":
        return coerce_val_result(payload)
    if name == "_JudgeBatch":
        if isinstance(payload, list):
            payload = {"items": payload}
        if not isinstance(payload, dict):
            return payload
        items = payload.get("items") or payload.get("results") or payload.get("judgments") or []
        normalized = []
        for item in items:
            if not isinstance(item, dict):
                continue
            row = {_to_snake(key): value for key, value in item.items()}
            row["requirement_id"] = row.get("requirement_id") or row.get("id") or ""
            normalized.append(row)
        return {"items": normalized}
    return payload


def _parse_json(text: str) -> Any:
    stripped = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\}|\[.*\])\s*```", stripped, re.S)
    if fenced:
        stripped = fenced.group(1)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", stripped, re.S)
        if not match:
            raise
        return json.loads(match.group(1))
