from __future__ import annotations

import importlib
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st
from dotenv import load_dotenv

load_dotenv(override=True)

import app.config as _config

importlib.reload(_config)

from app.config import (
    DEFAULT_MODELS,
    PROVIDER_KEY_ENV,
    apply_llm_settings,
    company_name,
    masked_key_status,
    team_name,
    upsert_env,
)
from app.documents import load_docx_text
from app.errors import classify_error
from app.knowledge import collection_count, ingest_knowledge_base, list_sample_rfps
from app.llm import llm_available, resolved_model, resolved_provider
from app.logging_setup import setup_logging, tail_log
from app.models import BidFitReport, BidPackage, RfpExtraction, ValidationReport
from app.workflow import STEP_LABELS, iter_pipeline

setup_logging()

st.set_page_config(
    page_title=f"BidIQ · {team_name()}",
    page_icon="⬡",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _inject_css() -> None:
    css_path = Path(__file__).with_name("styles.css")
    st.html(f"<style>{css_path.read_text(encoding='utf-8')}</style>")


def _table(rows: list[dict]) -> None:
    st.dataframe(rows, width="stretch", hide_index=True)


def _status_color(status: str) -> str:
    return {
        "FULLY_MET": "green",
        "PASS": "green",
        "PARTIALLY_MET": "orange",
        "WARNING": "orange",
        "UNKNOWN": "gray",
        "NOT_MET": "red",
        "FAIL": "red",
        "NO-GO": "red",
        "PROCEED": "green",
        "PROCEED WITH CONDITIONS": "orange",
    }.get(status, "gray")


def _header() -> None:
    left, right = st.columns([4.2, 1.2], vertical_alignment="center")
    with left:
        st.markdown("## BidIQ")
        st.caption("Evidence-backed bid engine · Should we bid? · What to propose? · Did we answer?")
    with right:
        st.badge(team_name(), color="orange")
        st.caption("hackathon team")


def _default_provider() -> str:
    current = resolved_provider()
    if current in PROVIDER_KEY_ENV:
        if current == "openai" and not os.getenv("OPENAI_API_KEY", "").strip() and os.getenv("GROQ_API_KEY", "").strip():
            return "groq"
        return current
    if os.getenv("GROQ_API_KEY", "").strip():
        return "groq"
    return "groq"


def _render_llm_settings() -> None:
    st.subheader("LLM")
    if "llm_provider" not in st.session_state:
        st.session_state.llm_provider = _default_provider()
        st.session_state._llm_provider_seen = st.session_state.llm_provider
    if "llm_model" not in st.session_state:
        st.session_state.llm_model = resolved_model() or DEFAULT_MODELS[st.session_state.llm_provider]

    provider = st.selectbox(
        "Provider",
        options=list(PROVIDER_KEY_ENV),
        format_func=lambda name: {"groq": "Groq", "openai": "OpenAI", "google": "Google Gemini"}[name],
        key="llm_provider",
    )
    if st.session_state.get("_llm_provider_seen") != provider:
        st.session_state.llm_model = DEFAULT_MODELS[provider]
        st.session_state._llm_provider_seen = provider
        st.session_state.llm_api_key = ""

    st.text_input("Model", key="llm_model")
    st.text_input(
        "API key",
        type="password",
        key="llm_api_key",
        placeholder="Paste key · leave blank to keep the saved one",
        help="Stored in this Streamlit session. Optionally saved to local .env (never committed).",
    )
    apply_llm_settings(provider, st.session_state.llm_model, st.session_state.get("llm_api_key") or "")
    st.caption(f"{PROVIDER_KEY_ENV[provider]}: **{masked_key_status(provider)}**")
    if st.button("Save to .env", width="stretch"):
        updates = {
            "BIDIQ_LLM_PROVIDER": provider,
            "BIDIQ_LLM_MODEL": st.session_state.llm_model.strip(),
        }
        key = (st.session_state.get("llm_api_key") or "").strip() or None
        if key:
            updates[PROVIDER_KEY_ENV[provider]] = key
        upsert_env(updates)
        st.session_state.llm_save_msg = "Saved provider and model to .env."
        if key:
            st.session_state.llm_api_key = ""
    if st.session_state.get("llm_save_msg"):
        st.success(st.session_state.llm_save_msg)


_inject_css()
_header()

chunks = collection_count()
company = company_name()
team = team_name()

with st.sidebar:
    st.badge(team, color="orange")
    st.markdown(f"**{team}**")
    st.caption("Hackathon team")
    st.divider()
    st.subheader("Setup")
    st.write("Bidding as")
    st.markdown(f"**{company}**")
    _render_llm_settings()
    ok, llm_status = llm_available()
    if ok:
        st.caption(f"Ready · `{llm_status}`")
    else:
        st.error(llm_status)
    st.write(f"Knowledge chunks: **{chunks}**")
    if st.button("Ingest / update knowledge base", type="primary", width="stretch"):
        with st.spinner("Reading DOCX files and embedding… first run downloads a local embedding model."):
            stats = ingest_knowledge_base(rebuild=False)
        st.session_state["ingest_msg"] = (
            f"Ingested {stats['files_ingested']} files, "
            f"{stats['chunks_added']} new chunks, "
            f"{stats['chunks_total']} total."
        )
        st.rerun()
    if st.button("Rebuild knowledge base", width="stretch"):
        with st.spinner("Wiping and re-ingesting…"):
            stats = ingest_knowledge_base(rebuild=True)
        st.session_state["ingest_msg"] = f"Rebuilt: {stats['chunks_total']} chunks."
        st.rerun()
    if st.session_state.get("ingest_msg"):
        st.success(st.session_state["ingest_msg"])
    st.caption(
        "Replace Word docs later, then ingest again. Mixed NovaGen/CodeForge names "
        "will show until the pack is unified."
    )
    st.divider()
    st.caption("Pipeline")
    chip_cols = st.columns(5)
    for col, name in zip(chip_cols, ["extract", "retrieve", "fit", "generate", "validate"]):
        with col:
            st.badge(name, color="gray")
    usage = (st.session_state.get("result") or {}).get("usage") or {}
    if usage:
        st.caption(
            f"Last run: {usage.get('calls', 0)} LLM calls · "
            f"{usage.get('total_tokens', 0):,} tokens · "
            f"${usage.get('estimated_usd', 0):.4f} est."
        )

if not ok:
    st.info("Choose a provider in the sidebar and paste an API key, or save one in `.env`.")

st.subheader("Incoming RFP")
sample_paths = list_sample_rfps()
sample_names = [path.name for path in sample_paths]
left, right = st.columns([1.4, 1])
with left:
    source = st.radio("Source", ["Sample from knowledge pack", "Upload DOCX"], horizontal=True)
    rfp_path = None
    if source == "Sample from knowledge pack" and sample_names:
        choice = st.selectbox("RFP", sample_names, index=0)
        rfp_path = next(path for path in sample_paths if path.name == choice)
    else:
        uploaded = st.file_uploader("Upload RFP (.docx)", type=["docx"])
        if uploaded:
            tmp = ROOT / ".bidiq" / "uploads"
            tmp.mkdir(parents=True, exist_ok=True)
            dest = tmp / uploaded.name
            dest.write_bytes(uploaded.getbuffer())
            rfp_path = dest
with right:
    st.info("**Demo order**  \nGamma (strong match) → Fizer (mixed) → JPM KYC (weaker).")

ready = bool(ok and rfp_path and chunks > 0)
run = st.button("Run BidIQ pipeline", type="primary", disabled=not ready)
if chunks == 0:
    st.warning("Ingest the knowledge base from the sidebar before running.")

if run and rfp_path:
    st.session_state.pop("result", None)
    st.session_state.pop("pipeline_error", None)
    rfp_text = load_docx_text(rfp_path)
    exclude = []
    try:
        from app.knowledge import discover_kb_root

        exclude = [rfp_path.relative_to(discover_kb_root()).as_posix()]
    except Exception:
        exclude = [rfp_path.name]
    try:
        final = None
        with st.status("Running extract → retrieve → fit → generate → validate", expanded=True) as status:
            for state in iter_pipeline(
                rfp_text=rfp_text,
                rfp_name=rfp_path.name,
                exclude_document_ids=exclude,
            ):
                final = state
                step = state.get("step") or ""
                st.write(STEP_LABELS.get(step, step or "Working…"))
            status.update(label="Pipeline complete", state="complete", expanded=False)
        if not final:
            raise RuntimeError("Pipeline produced no state.")
        st.session_state["result"] = {
            "extraction": RfpExtraction.model_validate(final["extraction"]),
            "fit": BidFitReport.model_validate(final["fit"]),
            "bid": BidPackage.model_validate(final["bid"]),
            "validation": ValidationReport.model_validate(final["validation"]),
            "rfp_name": rfp_path.name,
            "usage": final.get("usage") or {},
            "run_id": final.get("run_id"),
        }
        st.session_state.pop("pipeline_error", None)
    except Exception as exc:
        err = classify_error(exc)
        payload = err.to_dict()
        payload["traceback"] = traceback.format_exc()
        st.session_state["pipeline_error"] = payload
        st.session_state.pop("result", None)

pipe_err = st.session_state.get("pipeline_error")
if pipe_err:
    st.error(f"{pipe_err.get('code')} in `{pipe_err.get('step') or 'pipeline'}`: {pipe_err.get('message')}")
    if pipe_err.get("retryable"):
        st.warning("This looks retryable (rate limit / parse). Wait a few seconds and run again.")
    with st.expander("Technical details"):
        st.code(pipe_err.get("traceback") or "")

result = st.session_state.get("result")
if not result:
    st.info("Pick an RFP and click **Run BidIQ pipeline** to see fit, evidence, the draft bid, and coverage.")
    st.stop()

extraction = result["extraction"]
fit = result["fit"]
bid = result["bid"]
validation = result["validation"]
usage = result.get("usage") or {}

st.divider()
st.caption(f"Last run · **{result.get('rfp_name', '')}** · `{result.get('run_id') or ''}`")
rec_color = _status_color(fit.recommendation)
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Requirements", len(extraction.requirements))
c2.metric("Bid fit", f"{fit.overall_score:.0%}")
c3.metric("Coverage", f"{validation.overall_coverage:.0%}")
c4.metric("Tokens", f"{usage.get('total_tokens', 0):,}")
c5.metric("Est. cost", f"${usage.get('estimated_usd', 0):.4f}")
st.badge(fit.recommendation, color=rec_color)
if usage:
    st.caption(
        f"{usage.get('provider')} / {usage.get('model')} · "
        f"{usage.get('calls', 0)} LLM calls · "
        f"{usage.get('prompt_tokens', 0):,} in / {usage.get('completion_tokens', 0):,} out · "
        f"{usage.get('elapsed_ms', 0) / 1000:.1f}s"
    )

if fit.recommendation == "NO-GO":
    failures = ", ".join(fit.mandatory_failures or ["score too low"])
    st.error(f"NO-GO — mandatory requirement(s) not met: {failures}")
elif fit.recommendation == "PROCEED WITH CONDITIONS":
    st.warning("Proceed with conditions. Review UNKNOWN / PARTIAL mandatory items.")
else:
    st.success("Proceed — no mandatory failures detected.")

tab_req, tab_fit, tab_trace, tab_bid, tab_val, tab_log = st.tabs(
    ["Requirements", "Bid fit", "Traceability", "Generated bid", "Validation", "Logs & cost"]
)

with tab_req:
    st.write(
        f"**{extraction.metadata.client}** — {extraction.metadata.project}. "
        f"Deadline: {extraction.metadata.submission_deadline or 'n/a'}"
    )
    if extraction.metadata.objective:
        st.write(extraction.metadata.objective)
    _table(
        [
            {
                "ID": req.requirement_id,
                "Category": req.category,
                "Mandatory": req.mandatory,
                "Priority": req.priority,
                "Requirement": req.requirement,
            }
            for req in extraction.requirements
        ]
    )

with tab_fit:
    if fit.breakdown:
        st.bar_chart(fit.breakdown)
    _table(
        [
            {
                "ID": item.requirement_id,
                "Status": item.status,
                "Gap": item.gap or "",
                "Evidence": ", ".join(hit.source for hit in item.evidence[:3]),
                "Rationale": item.rationale,
            }
            for item in fit.results
        ]
    )

with tab_trace:
    for item in fit.results:
        req = next(
            (row for row in extraction.requirements if row.requirement_id == item.requirement_id),
            None,
        )
        snippet = req.requirement if req else ""
        if len(snippet) > 70:
            snippet = snippet[:70].rstrip() + "…"
        with st.expander(f"{item.requirement_id} · {item.status} · {snippet}"):
            st.badge(item.status, color=_status_color(item.status))
            if req:
                st.markdown(f"**RFP:** {req.requirement}")
            st.write(item.rationale)
            if item.gap:
                st.warning(item.gap)
            for hit in item.evidence:
                st.caption(f"{hit.source} · {hit.document_type} · {hit.relevance}")
                st.write(hit.excerpt)

with tab_bid:
    st.download_button(
        "Download proposal.md",
        data=bid.markdown.encode("utf-8"),
        file_name="bidiq_proposal.md",
        mime="text/markdown",
        type="primary",
    )
    st.markdown(bid.markdown)

with tab_val:
    st.write(
        f"Overall coverage **{validation.overall_coverage:.0%}** · "
        f"Mandatory coverage **{validation.mandatory_coverage:.0%}** · "
        f"Unsupported claims **{len(validation.unsupported_claims)}**"
    )
    _table(
        [
            {
                "ID": row.requirement_id,
                "Status": row.status,
                "Response": row.response_excerpt,
                "Evidence": ", ".join(row.evidence_sources),
                "Notes": row.notes,
            }
            for row in validation.rows
        ]
    )
    if validation.unsupported_claims:
        st.subheader("Unsupported claims")
        for claim in validation.unsupported_claims:
            st.write(f"- {claim.claim}")

with tab_log:
    st.write(
        f"Run `{usage.get('run_id', result.get('run_id') or '')}` · "
        f"estimated **${usage.get('estimated_usd', 0):.6f}** "
        f"(list price; Groq free-tier usage still counts tokens)."
    )
    events = usage.get("events") or []
    if events:
        _table(
            [
                {
                    "Step": event.get("op"),
                    "Model": event.get("model"),
                    "In": event.get("prompt_tokens"),
                    "Out": event.get("completion_tokens"),
                    "USD": event.get("usd"),
                    "ms": event.get("latency_ms"),
                    "OK": event.get("ok"),
                    "Error": event.get("error") or "",
                }
                for event in events
            ]
        )
    st.subheader("Recent log")
    st.code(tail_log(60), language="text")
