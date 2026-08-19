from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.config import company_name
from app.json_llm import invoke_model
from app.llm import get_llm
from app.models import BidFitReport, BidPackage, RfpExtraction


class _GeneratedBid(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    executive_summary: str = ""
    client_understanding: str = ""
    proposed_solution: str = ""
    architecture_and_technology: str = ""
    relevant_experience: str = ""
    security_and_compliance: str = ""
    delivery_and_resources: str = ""
    risks_and_assumptions: str = ""
    citations: list[str] = Field(default_factory=list)


_SECTIONS = [
    ("executive_summary", "Executive Summary"),
    ("client_understanding", "Client Understanding"),
    ("proposed_solution", "Proposed Solution"),
    ("architecture_and_technology", "Architecture and Technology"),
    ("relevant_experience", "Relevant Experience"),
    ("security_and_compliance", "Security and Compliance"),
    ("delivery_and_resources", "Delivery and Resources"),
    ("risks_and_assumptions", "Risks and Assumptions"),
]


def generate_bid(extraction: RfpExtraction, fit: BidFitReport) -> BidPackage:
    llm = get_llm(temperature=0.2)
    req_lines = []
    for req in extraction.requirements:
        result = next((item for item in fit.results if item.requirement_id == req.requirement_id), None)
        sources = ", ".join(hit.source for hit in (result.evidence if result else [])[:3]) or "none"
        status = result.status if result else "UNKNOWN"
        req_lines.append(
            f"{req.requirement_id} [{status}] ({req.category}, mandatory={req.mandatory}): "
            f"{req.requirement} | evidence: {sources}"
        )
    prompt = f"""You are the Bid Generation agent for {company_name()}.

Write an evidence-backed proposal. Rules:
- Only claim capabilities, certifications, counts, SLAs, and case studies that appear in the evidence file names or rationale below.
- If status is UNKNOWN or NOT_MET, do not claim we fully meet it. Acknowledge the gap and propose a condition, partner, or clarification.
- Cite file names in parentheses after claims, e.g. (03_Healthcare_AI_Case_Study_Asteria_Health_Network.docx).
- Professional bid tone. No filler. No invented pricing numbers.
- Bid fit recommendation is {fit.recommendation} ({fit.overall_score:.0%} overall). Honor it.
- Do not add extra keys such as bidRecommendation. Put recommendation language inside executive_summary if needed.

Return JSON with this exact shape and these exact snake_case keys:
{{
  "executive_summary": "string",
  "client_understanding": "string",
  "proposed_solution": "string",
  "architecture_and_technology": "string",
  "relevant_experience": "string",
  "security_and_compliance": "string",
  "delivery_and_resources": "string",
  "risks_and_assumptions": "string",
  "citations": ["filename.docx"]
}}

Client: {extraction.metadata.client}
Project: {extraction.metadata.project}
Objective: {extraction.metadata.objective}
Deadline: {extraction.metadata.submission_deadline or "not specified"}

Requirements and retrieved evidence:
{chr(10).join(req_lines[:40])}
"""
    generated = invoke_model(llm, _GeneratedBid, prompt, op="generate")
    sections = {
        title: getattr(generated, key)
        for key, title in _SECTIONS
        if getattr(generated, key, "").strip()
    }
    parts = [f"# {company_name()} — Proposal", ""]
    parts.append(f"**Client:** {extraction.metadata.client}  ")
    parts.append(f"**Opportunity:** {extraction.metadata.project}  ")
    parts.append(f"**Bid recommendation:** {fit.recommendation} ({fit.overall_score:.0%} fit)")
    parts.append("")
    for title, body in sections.items():
        parts.append(f"## {title}")
        parts.append(body.strip())
        parts.append("")
    if generated.citations:
        parts.append("## Evidence cited")
        for citation in generated.citations:
            parts.append(f"- {citation}")
    markdown = "\n".join(parts).strip() + "\n"
    return BidPackage(sections=sections, markdown=markdown)
