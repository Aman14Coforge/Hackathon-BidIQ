from __future__ import annotations

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.json_llm import invoke_model
from app.llm import get_llm
from app.models import (
    BidFitReport,
    BidPackage,
    CoverageRow,
    RfpExtraction,
    UnsupportedClaim,
    ValidationReport,
)


class _ValRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    requirement_id: str = Field(validation_alias=AliasChoices("requirement_id", "id"))
    status: str
    response_excerpt: str = ""
    notes: str = ""


class _ValResult(BaseModel):
    rows: list[_ValRow] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)


def validate_bid(extraction: RfpExtraction, fit: BidFitReport, bid: BidPackage) -> ValidationReport:
    llm = get_llm(temperature=0)
    req_block = "\n".join(
        f"{req.requirement_id} | mandatory={req.mandatory} | {req.requirement}"
        for req in extraction.requirements
    )
    prompt = f"""You are the Bid Validation agent (reverse RFP check).

Compare the original requirements to the generated proposal.

For each requirement:
- PASS: the bid clearly addresses it
- WARNING: partial, vague, or missing evidence
- FAIL: not addressed

Also list unsupported claims: specific numbers, certifications, SLAs, or project counts in the bid that were not grounded in the requirement evidence notes.

Return JSON with this exact shape:
{{
  "rows": [
    {{
      "requirement_id": "REQ-001",
      "status": "PASS",
      "response_excerpt": "short quote from the bid",
      "notes": "string"
    }}
  ],
  "unsupported_claims": ["claim text"]
}}

Requirements:
{req_block}

Bid:
\"\"\"{bid.markdown[:20000]}\"\"\"
"""
    parsed = invoke_model(llm, _ValResult, prompt, op="validate")
    by_id = {row.requirement_id: row for row in parsed.rows}
    rows: list[CoverageRow] = []
    for req in extraction.requirements:
        raw = by_id.get(req.requirement_id)
        status = (raw.status if raw else "FAIL").upper()
        if status not in {"PASS", "WARNING", "FAIL"}:
            status = "FAIL"
        result = next((item for item in fit.results if item.requirement_id == req.requirement_id), None)
        sources = [hit.source for hit in (result.evidence if result else [])]
        rows.append(
            CoverageRow(
                requirement_id=req.requirement_id,
                requirement=req.requirement,
                status=status,  # type: ignore[arg-type]
                response_excerpt=(raw.response_excerpt if raw else "")[:400],
                evidence_sources=sources[:5],
                notes=raw.notes if raw else "Not found in validator output.",
            )
        )
    def _cov(subset: list[CoverageRow]) -> float:
        if not subset:
            return 0.0
        score = 0.0
        for row in subset:
            score += {"PASS": 1.0, "WARNING": 0.5, "FAIL": 0.0}[row.status]
        return round(score / len(subset), 3)

    mandatory_ids = {req.requirement_id for req in extraction.requirements if req.mandatory}
    mandatory_rows = [row for row in rows if row.requirement_id in mandatory_ids]
    claims = [UnsupportedClaim(claim=item) for item in parsed.unsupported_claims]
    return ValidationReport(
        overall_coverage=_cov(rows),
        mandatory_coverage=_cov(mandatory_rows) if mandatory_rows else 1.0,
        rows=rows,
        unsupported_claims=claims,
    )
