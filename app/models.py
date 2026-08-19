from __future__ import annotations

from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

RequirementCategory = Literal[
    "Functional",
    "Technical",
    "Security",
    "Compliance",
    "Resource",
    "Commercial",
    "Delivery",
    "Legal",
    "Evaluation",
    "Submission",
]

_CATEGORIES = (
    "Functional",
    "Technical",
    "Security",
    "Compliance",
    "Resource",
    "Commercial",
    "Delivery",
    "Legal",
    "Evaluation",
    "Submission",
)

Priority = Literal["HIGH", "MEDIUM", "LOW"]
FitStatus = Literal["FULLY_MET", "PARTIALLY_MET", "NOT_MET", "UNKNOWN"]
Recommendation = Literal["PROCEED", "PROCEED WITH CONDITIONS", "NO-GO"]
CoverageStatus = Literal["PASS", "WARNING", "FAIL"]


class Requirement(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    requirement_id: str = Field(validation_alias=AliasChoices("requirement_id", "id", "req_id"))
    category: RequirementCategory = Field(
        default="Technical",
        validation_alias=AliasChoices("category", "type", "classification"),
    )
    requirement: str = Field(
        validation_alias=AliasChoices("requirement", "description", "text", "statement")
    )
    mandatory: bool = Field(
        default=False,
        validation_alias=AliasChoices("mandatory", "required", "is_mandatory"),
    )
    priority: Priority = "MEDIUM"
    evidence_required: bool = True


class RfpMetadata(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    client: str = Field(default="Unknown", validation_alias=AliasChoices("client", "customer", "issuer"))
    project: str = Field(
        default="Untitled opportunity",
        validation_alias=AliasChoices("project", "title", "project_name"),
    )
    submission_deadline: str | None = Field(
        default=None,
        validation_alias=AliasChoices("submission_deadline", "deadline", "due_date"),
    )
    objective: str = ""
    scope: list[str] = Field(default_factory=list)
    evaluation_criteria: list[str] = Field(default_factory=list)


class RfpExtraction(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    metadata: RfpMetadata = Field(default_factory=RfpMetadata)
    requirements: list[Requirement] = Field(default_factory=list)


def _guess_category(text: str) -> str:
    lowered = (text or "").lower()
    if any(token in lowered for token in ("iso", "soc 2", "soc2", "gdpr", "hipaa", "certif", "nist")):
        return "Compliance"
    if any(token in lowered for token in ("security", "cyber", "encryption", "identity")):
        return "Security"
    if any(token in lowered for token in ("sla", "timeline", "delivery", "mobilis", "week")):
        return "Delivery"
    if any(token in lowered for token in ("price", "cost", "commercial", "payment")):
        return "Commercial"
    if any(token in lowered for token in ("staff", "resource", "fte", "architect")):
        return "Resource"
    if any(token in lowered for token in ("legal", "liability", "indemn")):
        return "Legal"
    if any(token in lowered for token in ("evaluat", "award", "scoring")):
        return "Evaluation"
    if any(token in lowered for token in ("submit", "proposal format")):
        return "Submission"
    if any(token in lowered for token in ("langgraph", "rag", "aws", "azure", "api", "architect")):
        return "Technical"
    return "Technical"


def _norm_category(value: Any, text: str) -> str:
    if value is None:
        return _guess_category(text)
    raw = str(value).strip()
    lookup = {item.lower(): item for item in _CATEGORIES}
    if raw.lower() in lookup:
        return lookup[raw.lower()]
    return _guess_category(text) if raw else "Technical"


def _norm_priority(value: Any, mandatory: bool) -> str:
    raw = str(value or "").upper()
    if raw in {"HIGH", "MEDIUM", "LOW"}:
        return raw
    if mandatory:
        return "HIGH"
    return "MEDIUM"


def coerce_rfp_payload(data: Any) -> dict[str, Any]:
    if isinstance(data, list):
        data = {"requirements": data}
    if not isinstance(data, dict):
        return {"metadata": {}, "requirements": []}
    payload = dict(data)
    if "requirements" not in payload:
        for key in ("reqs", "items", "requirement_list"):
            if key in payload:
                payload["requirements"] = payload[key]
                break
    meta = payload.get("metadata")
    if not isinstance(meta, dict):
        meta = {
            "client": payload.get("client"),
            "project": payload.get("project") or payload.get("title"),
            "submission_deadline": payload.get("submission_deadline") or payload.get("deadline"),
            "objective": payload.get("objective") or payload.get("summary") or "",
        }
    reqs_in = payload.get("requirements") or []
    requirements = []
    for index, item in enumerate(reqs_in):
        if isinstance(item, str):
            item = {"description": item}
        if not isinstance(item, dict):
            continue
        text = (
            item.get("requirement")
            or item.get("description")
            or item.get("text")
            or item.get("statement")
            or ""
        )
        req_id = item.get("requirement_id") or item.get("id") or item.get("req_id") or f"REQ-{index + 1:03d}"
        mandatory = bool(item.get("mandatory", item.get("required", False)))
        requirements.append(
            {
                "requirement_id": str(req_id),
                "category": _norm_category(item.get("category") or item.get("type"), str(text)),
                "requirement": str(text).strip(),
                "mandatory": mandatory,
                "priority": _norm_priority(item.get("priority"), mandatory),
                "evidence_required": bool(item.get("evidence_required", True)),
            }
        )
    return {"metadata": meta, "requirements": [row for row in requirements if row["requirement"]]}


class EvidenceHit(BaseModel):
    source: str
    document_type: str
    excerpt: str
    relevance: float = 0.0


class FitResult(BaseModel):
    requirement_id: str
    status: FitStatus = "UNKNOWN"
    rationale: str = ""
    gap: str | None = None
    evidence: list[EvidenceHit] = Field(default_factory=list)


class BidFitReport(BaseModel):
    overall_score: float
    breakdown: dict[str, float] = Field(default_factory=dict)
    recommendation: Recommendation
    mandatory_failures: list[str] = Field(default_factory=list)
    mandatory_unknown: list[str] = Field(default_factory=list)
    results: list[FitResult] = Field(default_factory=list)


class CoverageRow(BaseModel):
    requirement_id: str
    requirement: str
    status: CoverageStatus
    response_excerpt: str = ""
    evidence_sources: list[str] = Field(default_factory=list)
    notes: str = ""


class UnsupportedClaim(BaseModel):
    claim: str
    action: str = "FLAG FOR HUMAN REVIEW"


class ValidationReport(BaseModel):
    overall_coverage: float
    mandatory_coverage: float
    rows: list[CoverageRow] = Field(default_factory=list)
    unsupported_claims: list[UnsupportedClaim] = Field(default_factory=list)


class BidPackage(BaseModel):
    sections: dict[str, str] = Field(default_factory=dict)
    markdown: str = ""
