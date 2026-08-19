from __future__ import annotations

from app.config import MAX_REQUIREMENTS, company_name
from app.json_llm import invoke_model
from app.llm import get_llm
from app.logging_setup import get_logger
from app.models import RfpExtraction

log = get_logger()


def extract_rfp(rfp_text: str) -> RfpExtraction:
    log.info("extract.start chars=%s", len(rfp_text))
    llm = get_llm(temperature=0)
    prompt = f"""You are the RFP Intelligence + Requirement Intelligence step of BidIQ for {company_name()}.

Read the RFP below. Extract high-level metadata and split the client's asks into ATOMIC requirements.

Rules:
- Split compound sentences. "AWS + 24x7 + ISO 27001" becomes three requirements.
- Classify each requirement.category as one of: Functional, Technical, Security, Compliance, Resource, Commercial, Delivery, Legal, Evaluation, Submission.
- mandatory=true when the text uses shall/must/mandatory/required.
- priority HIGH for mandatory or evaluation-weighted items, else MEDIUM or LOW.
- Return at most {MAX_REQUIREMENTS} requirements. Prefer mandatory, scored, and technical items over boilerplate procurement text.
- Use requirement_id values like REQ-001. Do not use a field named "id".
- Put the requirement text in "requirement". Do not use "description".
- Do not invent requirements that are not in the document.

Return JSON with this exact shape:
{{
  "metadata": {{
    "client": "string",
    "project": "string",
    "submission_deadline": "string or null",
    "objective": "string",
    "scope": ["string"],
    "evaluation_criteria": ["string"]
  }},
  "requirements": [
    {{
      "requirement_id": "REQ-001",
      "category": "Technical",
      "requirement": "Must run on AWS.",
      "mandatory": true,
      "priority": "HIGH",
      "evidence_required": true
    }}
  ]
}}

RFP:
\"\"\"{rfp_text[:24000]}\"\"\"
"""
    extraction = invoke_model(llm, RfpExtraction, prompt, op="extract")
    extraction.requirements = extraction.requirements[:MAX_REQUIREMENTS]
    for index, req in enumerate(extraction.requirements, start=1):
        if not req.requirement_id:
            req.requirement_id = f"REQ-{index:03d}"
    return extraction
