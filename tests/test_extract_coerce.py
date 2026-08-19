from app.errors import ParseError
from app.json_llm import coerce_generated_bid
from app.models import RfpExtraction, coerce_rfp_payload


def test_coerce_groq_aliases():
    payload = coerce_rfp_payload(
        {
            "client": "Gamma",
            "project": "Agentic AI",
            "requirements": [
                {
                    "id": "REQ-001",
                    "description": "Must deploy on AWS.",
                    "mandatory": True,
                    "priority": "HIGH",
                },
                {
                    "id": "REQ-002",
                    "description": "ISO 27001 certification required.",
                    "mandatory": True,
                    "priority": "HIGH",
                },
            ],
        }
    )
    extraction = RfpExtraction.model_validate(payload)
    assert extraction.metadata.client == "Gamma"
    assert extraction.requirements[0].requirement_id == "REQ-001"
    assert extraction.requirements[0].requirement == "Must deploy on AWS."
    assert extraction.requirements[0].category == "Technical"
    assert extraction.requirements[1].category == "Compliance"


def test_parse_error_is_not_retryable():
    err = ParseError("field missing")
    assert err.code == "PARSE"
    assert not err.retryable


def test_coerce_generated_bid_camel_case():
    payload = coerce_generated_bid(
        {
            "bidRecommendation": "PROCEED WITH CONDITIONS",
            "executiveSummary": "We can support Gamma's agentic AI program.",
            "clientUnderstanding": "Gamma needs an evidence-backed bid engine.",
            "proposedSolution": "LangGraph pipeline with RAG evidence.",
            "architectureAndTechnology": "Groq LLM plus Chroma.",
            "relevantExperience": "Aviation MRO case work and Service Bulletins.",
            "securityAndCompliance": "ISO 27001 policy templates on file.",
            "deliveryAndResources": "Named architects in the roster.",
            "risksAndAssumptions": "Certificate PDFs are not in the pack.",
            "citations": ["03_Enterprise_Capability_Statement (1).docx"],
        }
    )
    assert payload["executive_summary"].startswith("We can support")
    assert payload["relevant_experience"].endswith("Service Bulletins.")
    assert "bidRecommendation" not in payload
    assert payload["citations"][0].endswith(".docx")
