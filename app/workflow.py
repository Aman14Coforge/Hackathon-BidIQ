from __future__ import annotations

import json
import time
import traceback
import uuid
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.config import RUNS_DIR
from app.errors import classify_error
from app.extract import extract_rfp
from app.fit import judge_fit, retrieve_for_requirements
from app.generate import generate_bid
from app.llm import resolved_model, resolved_provider
from app.logging_setup import get_logger, setup_logging
from app.models import BidFitReport, BidPackage, RfpExtraction, ValidationReport
from app.usage import bind_tracker, current_tracker, new_tracker, reset_tracker
from app.validate import validate_bid

setup_logging()
log = get_logger()


class BidState(TypedDict, total=False):
    rfp_text: str
    rfp_name: str
    exclude_document_ids: list[str]
    run_id: str
    extraction: dict[str, Any]
    evidence_by_requirement: dict[str, list[dict[str, Any]]]
    fit: dict[str, Any]
    bid: dict[str, Any]
    validation: dict[str, Any]
    usage: dict[str, Any]
    error: dict[str, Any]
    step: str


def _usage_snapshot() -> dict[str, Any]:
    tracker = current_tracker()
    return tracker.summary() if tracker else {}


def _wrap_node(name: str, fn):
    def node(state: BidState) -> BidState:
        started = time.time()
        log.info("step.start name=%s run_id=%s rfp=%s", name, state.get("run_id"), state.get("rfp_name"))
        try:
            update = fn(state)
            ms = int((time.time() - started) * 1000)
            log.info("step.ok name=%s latency_ms=%s", name, ms)
            update["usage"] = _usage_snapshot()
            return update
        except Exception as exc:
            wrapped = classify_error(exc, step=name)
            log.exception("step.fail name=%s code=%s error=%s", name, wrapped.code, wrapped)
            payload = {
                **wrapped.to_dict(),
                "traceback": traceback.format_exc(),
            }
            persist_run(
                run_id=str(state.get("run_id") or ""),
                rfp_name=str(state.get("rfp_name") or ""),
                ok=False,
                step=name,
                usage=_usage_snapshot(),
                error=payload,
            )
            raise wrapped from exc

    return node


def _node_extract(state: BidState) -> BidState:
    extraction = extract_rfp(state["rfp_text"])
    log.info(
        "extract.ok requirements=%s client=%s",
        len(extraction.requirements),
        extraction.metadata.client,
    )
    return {"extraction": extraction.model_dump(), "step": "extracted"}


def _node_retrieve(state: BidState) -> BidState:
    extraction = RfpExtraction.model_validate(state["extraction"])
    exclude = set(state.get("exclude_document_ids") or [])
    evidence = retrieve_for_requirements(extraction.requirements, exclude)
    log.info("retrieve.batch requirements=%s", len(extraction.requirements))
    return {
        "evidence_by_requirement": {
            req_id: [hit.model_dump() for hit in hits] for req_id, hits in evidence.items()
        },
        "step": "retrieved",
    }


def _node_fit(state: BidState) -> BidState:
    from app.models import EvidenceHit

    extraction = RfpExtraction.model_validate(state["extraction"])
    evidence = {
        req_id: [EvidenceHit.model_validate(hit) for hit in hits]
        for req_id, hits in (state.get("evidence_by_requirement") or {}).items()
    }
    fit = judge_fit(extraction.requirements, evidence)
    log.info(
        "fit.ok score=%s recommendation=%s mandatory_failures=%s",
        fit.overall_score,
        fit.recommendation,
        fit.mandatory_failures,
    )
    return {"fit": fit.model_dump(), "step": "fit"}


def _node_generate(state: BidState) -> BidState:
    extraction = RfpExtraction.model_validate(state["extraction"])
    fit = BidFitReport.model_validate(state["fit"])
    bid = generate_bid(extraction, fit)
    log.info("generate.ok sections=%s chars=%s", list(bid.sections), len(bid.markdown))
    return {"bid": bid.model_dump(), "step": "generated"}


def _node_validate(state: BidState) -> BidState:
    extraction = RfpExtraction.model_validate(state["extraction"])
    fit = BidFitReport.model_validate(state["fit"])
    bid = BidPackage.model_validate(state["bid"])
    validation = validate_bid(extraction, fit, bid)
    log.info(
        "validate.ok coverage=%s mandatory=%s unsupported=%s",
        validation.overall_coverage,
        validation.mandatory_coverage,
        len(validation.unsupported_claims),
    )
    return {"validation": validation.model_dump(), "step": "validated"}


def persist_run(
    *,
    run_id: str,
    rfp_name: str,
    ok: bool,
    step: str | None,
    usage: dict[str, Any],
    error: dict[str, Any] | None = None,
) -> str | None:
    if not run_id:
        return None
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNS_DIR / f"{run_id}.json"
    payload = {
        "run_id": run_id,
        "rfp_name": rfp_name,
        "ok": ok,
        "step": step,
        "provider": resolved_provider(),
        "model": resolved_model(),
        "usage": usage,
        "error": error,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    log.info("run.saved path=%s ok=%s cost=$%s", path, ok, (usage or {}).get("estimated_usd"))
    return str(path)


def build_graph():
    graph = StateGraph(BidState)
    graph.add_node("extract", _wrap_node("extract", _node_extract))
    graph.add_node("retrieve", _wrap_node("retrieve", _node_retrieve))
    graph.add_node("fit", _wrap_node("fit", _node_fit))
    graph.add_node("generate", _wrap_node("generate", _node_generate))
    graph.add_node("validate", _wrap_node("validate", _node_validate))
    graph.add_edge(START, "extract")
    graph.add_edge("extract", "retrieve")
    graph.add_edge("retrieve", "fit")
    graph.add_edge("fit", "generate")
    graph.add_edge("generate", "validate")
    graph.add_edge("validate", END)
    return graph.compile()


STEP_LABELS = {
    "extracted": "Requirements extracted and classified",
    "retrieved": "Evidence retrieved from knowledge base",
    "fit": "Bid fit and gaps scored",
    "generated": "Proposal drafted",
    "validated": "Reverse-RFP validation complete",
}


def iter_pipeline(
    rfp_text: str,
    rfp_name: str,
    exclude_document_ids: list[str] | None = None,
):
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    tracker = new_tracker(run_id, resolved_provider(), resolved_model())
    token = bind_tracker(tracker)
    log.info("run.start id=%s rfp=%s chars=%s", run_id, rfp_name, len(rfp_text))
    graph = build_graph()
    final: BidState | None = None
    try:
        for state in graph.stream(
            {
                "rfp_text": rfp_text,
                "rfp_name": rfp_name,
                "exclude_document_ids": exclude_document_ids or [],
                "run_id": run_id,
            },
            stream_mode="values",
        ):
            final = state
            yield state
        persist_run(
            run_id=run_id,
            rfp_name=rfp_name,
            ok=True,
            step="validated",
            usage=tracker.summary(),
        )
        log.info("run.ok id=%s usage=%s", run_id, tracker.summary())
    except Exception as exc:
        wrapped = classify_error(exc)
        persist_run(
            run_id=run_id,
            rfp_name=rfp_name,
            ok=False,
            step=wrapped.step,
            usage=tracker.summary(),
            error={**wrapped.to_dict(), "traceback": traceback.format_exc()},
        )
        log.exception("run.fail id=%s", run_id)
        raise
    finally:
        reset_tracker(token)


def run_pipeline(
    rfp_text: str,
    rfp_name: str,
    exclude_document_ids: list[str] | None = None,
) -> tuple[RfpExtraction, BidFitReport, BidPackage, ValidationReport]:
    final: BidState | None = None
    for state in iter_pipeline(rfp_text, rfp_name, exclude_document_ids):
        final = state
    if not final:
        raise RuntimeError("Pipeline produced no state.")
    extraction = RfpExtraction.model_validate(final["extraction"])
    fit = BidFitReport.model_validate(final["fit"])
    bid = BidPackage.model_validate(final["bid"])
    validation = ValidationReport.model_validate(final["validation"])
    return extraction, fit, bid, validation
