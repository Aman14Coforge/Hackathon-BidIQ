from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(override=True)

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / ".bidiq"
CHROMA_DIR = DATA_DIR / "chroma"
LOG_DIR = DATA_DIR / "logs"
RUNS_DIR = DATA_DIR / "runs"
COLLECTION_NAME = "bidiq_kb"

KB_ROOT = ROOT / "Documents_team-zero-20260817T052208Z-1-001" / "Documents_team-zero"

FOLDER_TYPES = {
    "Capability_docs": "capability",
    "Casestudies": "case_study",
    "Compliance_docs": "compliance",
    "Past bids": "past_bid",
    "Past_rfps": "past_rfp",
    "Resource_profiles": "resource",
}

EVIDENCE_TYPES = ("capability", "case_study", "compliance", "past_bid", "resource")

CATEGORY_WEIGHT = {
    "MANDATORY": 5.0,
    "HIGH": 3.0,
    "MEDIUM": 2.0,
    "LOW": 1.0,
}

STATUS_SCORE = {
    "FULLY_MET": 1.0,
    "PARTIALLY_MET": 0.5,
    "UNKNOWN": 0.25,
    "NOT_MET": 0.0,
}

MAX_REQUIREMENTS = 40
RETRIEVE_K = 5
FIT_BATCH_SIZE = 6


def company_name() -> str:
    return os.getenv("BIDIQ_COMPANY_NAME", "NovaGen Consulting Services").strip()


def team_name() -> str:
    return os.getenv("BIDIQ_TEAM_NAME", "Team-Zero").strip()


def llm_provider() -> str:
    return os.getenv("BIDIQ_LLM_PROVIDER", "openai").strip().lower()


def llm_model() -> str | None:
    value = os.getenv("BIDIQ_LLM_MODEL", "").strip()
    return value or None


DEFAULT_MODELS = {
    "groq": "llama-3.3-70b-versatile",
    "openai": "gpt-4o-mini",
    "google": "gemini-2.0-flash",
}

PROVIDER_KEY_ENV = {
    "groq": "GROQ_API_KEY",
    "openai": "OPENAI_API_KEY",
    "google": "GOOGLE_API_KEY",
}


def env_path() -> Path:
    return ROOT / ".env"


def apply_llm_settings(provider: str, model: str, api_key: str = "") -> None:
    provider = provider.strip().lower()
    os.environ["BIDIQ_LLM_PROVIDER"] = provider
    if model.strip():
        os.environ["BIDIQ_LLM_MODEL"] = model.strip()
    key = api_key.strip()
    if key:
        os.environ[PROVIDER_KEY_ENV[provider]] = key
        if provider == "google":
            os.environ["GEMINI_API_KEY"] = key


def current_api_key(provider: str) -> str:
    env_name = PROVIDER_KEY_ENV.get(provider, "")
    if provider == "google":
        return (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
    return os.getenv(env_name, "").strip() if env_name else ""


def masked_key_status(provider: str) -> str:
    key = current_api_key(provider)
    if not key:
        return "not set"
    return f"set · …{key[-4:]}"


def upsert_env(updates: dict[str, str]) -> Path:
    path = env_path()
    incoming = {key: value for key, value in updates.items() if value}
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = existing.splitlines()
    written: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            out.append(line)
            continue
        name = stripped.split("=", 1)[0].strip()
        if name in incoming:
            out.append(f"{name}={incoming[name]}")
            written.add(name)
        else:
            out.append(line)
    for name, value in incoming.items():
        if name not in written:
            out.append(f"{name}={value}")
    path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    return path
