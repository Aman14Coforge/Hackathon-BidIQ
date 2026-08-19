from __future__ import annotations

import os

from langchain_core.language_models.chat_models import BaseChatModel

from app.config import llm_model, llm_provider
from app.logging_setup import get_logger

log = get_logger()


def resolved_provider() -> str:
    return llm_provider() or "openai"


def resolved_model() -> str:
    provider = resolved_provider()
    model = llm_model()
    if provider == "groq":
        if not model or model.startswith("gpt-"):
            return "llama-3.3-70b-versatile"
        return model
    if provider in {"google", "gemini"}:
        return model or "gemini-2.0-flash"
    return model or "gpt-4o-mini"


def get_llm(temperature: float = 0.1) -> BaseChatModel:
    provider = resolved_provider()
    model = resolved_model()
    log.info("llm.init provider=%s model=%s", provider, model)
    if provider == "groq":
        from langchain_openai import ChatOpenAI

        key = os.getenv("GROQ_API_KEY", "")
        if not key:
            raise RuntimeError("GROQ_API_KEY is missing. Paste it in the sidebar.")
        return ChatOpenAI(
            api_key=key,
            base_url="https://api.groq.com/openai/v1",
            model=model,
            temperature=temperature,
        )
    if provider in {"google", "gemini"}:
        from langchain_google_genai import ChatGoogleGenerativeAI

        key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GOOGLE_API_KEY is missing. Paste it in the sidebar.")
        return ChatGoogleGenerativeAI(
            model=model,
            google_api_key=key,
            temperature=temperature,
        )
    from langchain_openai import ChatOpenAI

    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is missing. Paste it in the sidebar, or switch provider to Groq.")
    return ChatOpenAI(
        api_key=key,
        model=model,
        temperature=temperature,
    )


def llm_available() -> tuple[bool, str]:
    try:
        get_llm()
        return True, f"{resolved_provider()} / {resolved_model()}"
    except Exception as exc:
        log.warning("llm.unavailable %s", exc)
        return False, str(exc)
