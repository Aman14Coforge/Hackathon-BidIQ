from __future__ import annotations

from collections import defaultdict

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.config import (
    CATEGORY_WEIGHT,
    EVIDENCE_TYPES,
    FIT_BATCH_SIZE,
    STATUS_SCORE,
    company_name,
)
from app.json_llm import invoke_model
from app.knowledge import retrieve
from app.llm import get_llm
from app.models import BidFitReport, EvidenceHit, FitResult, Requirement


class _JudgeItem(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    requirement_id: str = Field(validation_alias=AliasChoices("requirement_id", "id"))
    status: str
    rationale: str
    gap: str | None = None
    used_sources: list[str] = Field(default_factory=list)


class _JudgeBatch(BaseModel):
    items: list[_JudgeItem] = Field(default_factory=list)


def retrieve_for_requirements(
    requirements: list[Requirement],
    exclude_document_ids: set[str] | None = None,
) -> dict[str, list[EvidenceHit]]:
    evidence: dict[str, list[EvidenceHit]] = {}
    for req in requirements:
        query = f"{req.category} {req.requirement}"
        hits = retrieve(
            query,
            document_types=EVIDENCE_TYPES,
            exclude_document_ids=exclude_document_ids,
        )
        evidence[req.requirement_id] = hits
    return evidence


def _weight(req: Requirement) -> float:
    if req.mandatory:
        return CATEGORY_WEIGHT["MANDATORY"]
    return CATEGORY_WEIGHT.get(req.priority, 2.0)


def compute_report(requirements: list[Requirement], results: list[FitResult]) -> BidFitReport:
    by_id = {item.requirement_id: item for item in results}
    num = 0.0
    den = 0.0
    by_cat: dict[str, list[float]] = defaultdict(list)
    mandatory_failures: list[str] = []
    mandatory_unknown: list[str] = []
    for req in requirements:
        fit = by_id.get(req.requirement_id)
        status = fit.status if fit else "UNKNOWN"
        score = STATUS_SCORE.get(status, 0.25)
        weight = _weight(req)
        num += score * weight
        den += weight
        by_cat[req.category].append(score)
        if req.mandatory and status == "NOT_MET":
            mandatory_failures.append(req.requirement_id)
        if req.mandatory and status in {"UNKNOWN", "PARTIALLY_MET"}:
            mandatory_unknown.append(req.requirement_id)
    overall = round(num / den, 3) if den else 0.0
    breakdown = {
        category: round(sum(values) / len(values), 3)
        for category, values in by_cat.items()
        if values
    }
    if mandatory_failures:
        recommendation = "NO-GO"
    elif mandatory_unknown:
        recommendation = "PROCEED WITH CONDITIONS"
    elif overall >= 0.80:
        recommendation = "PROCEED"
    elif overall >= 0.55:
        recommendation = "PROCEED WITH CONDITIONS"
    else:
        recommendation = "NO-GO"
    return BidFitReport(
        overall_score=overall,
        breakdown=breakdown,
        recommendation=recommendation,
        mandatory_failures=mandatory_failures,
        mandatory_unknown=mandatory_unknown,
        results=results,
    )


def judge_fit(
    requirements: list[Requirement],
    evidence_by_id: dict[str, list[EvidenceHit]],
) -> BidFitReport:
    llm = get_llm(temperature=0)
    judged: list[FitResult] = []
    for start in range(0, len(requirements), FIT_BATCH_SIZE):
        batch = requirements[start : start + FIT_BATCH_SIZE]
        blocks = []
        for req in batch:
            hits = evidence_by_id.get(req.requirement_id, [])
            evidence_text = "\n".join(
                f"- {hit.source} ({hit.document_type}, {hit.relevance}): {hit.excerpt[:400]}"
                for hit in hits
            ) or "- NONE"
            blocks.append(
                f"{req.requirement_id} | {req.category} | mandatory={req.mandatory} | {req.priority}\n"
                f"Requirement: {req.requirement}\nEvidence:\n{evidence_text}"
            )
        prompt = f"""You are BidIQ Fit / Gap analysis for {company_name()}.

For each requirement, score ONLY from the retrieved evidence. Never use world knowledge.

Statuses:
- FULLY_MET: strong, specific evidence that the organization can satisfy this.
- PARTIALLY_MET: some aspects covered, others missing.
- NOT_MET: evidence shows we cannot meet it, or a contradicting limitation.
- UNKNOWN: no useful evidence. Absence of evidence is NOT NOT_MET.

Return one item per requirement_id. used_sources = file names you actually relied on.

Return JSON with this exact shape:
{{
  "items": [
    {{
      "requirement_id": "REQ-001",
      "status": "FULLY_MET",
      "rationale": "string",
      "gap": null,
      "used_sources": ["filename.docx"]
    }}
  ]
}}

{chr(10).join(blocks)}
"""
        parsed = invoke_model(llm, _JudgeBatch, prompt, op="fit")
        by_item = {item.requirement_id: item for item in parsed.items}
        for req in batch:
            item = by_item.get(req.requirement_id)
            hits = evidence_by_id.get(req.requirement_id, [])
            status = (item.status if item else "UNKNOWN").upper()
            if status not in STATUS_SCORE:
                status = "UNKNOWN"
            used = set(item.used_sources if item else [])
            selected = [hit for hit in hits if hit.source in used] or hits[:3]
            judged.append(
                FitResult(
                    requirement_id=req.requirement_id,
                    status=status,  # type: ignore[arg-type]
                    rationale=item.rationale if item else "No model judgment returned.",
                    gap=item.gap if item else None,
                    evidence=selected,
                )
            )
    return compute_report(requirements, judged)
