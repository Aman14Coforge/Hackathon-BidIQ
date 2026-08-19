from app.config import STATUS_SCORE
from app.fit import compute_report
from app.models import FitResult, Requirement


def test_mandatory_veto_is_nogo():
    requirements = [
        Requirement(
            requirement_id="REQ-001",
            category="Compliance",
            requirement="ISO 27001 certificate required",
            mandatory=True,
            priority="HIGH",
        ),
        Requirement(
            requirement_id="REQ-002",
            category="Technical",
            requirement="RAG platform",
            mandatory=False,
            priority="MEDIUM",
        ),
    ]
    results = [
        FitResult(requirement_id="REQ-001", status="NOT_MET", rationale="no cert file"),
        FitResult(requirement_id="REQ-002", status="FULLY_MET", rationale="case study"),
    ]
    report = compute_report(requirements, results)
    assert report.recommendation == "NO-GO"
    assert "REQ-001" in report.mandatory_failures
    assert report.overall_score > 0


def test_unknown_is_not_not_met():
    requirements = [
        Requirement(
            requirement_id="REQ-010",
            category="Delivery",
            requirement="15-minute SLA",
            mandatory=True,
            priority="HIGH",
        )
    ]
    results = [FitResult(requirement_id="REQ-010", status="UNKNOWN", rationale="no evidence")]
    report = compute_report(requirements, results)
    assert report.recommendation == "PROCEED WITH CONDITIONS"
    assert STATUS_SCORE["UNKNOWN"] == 0.25
    assert not report.mandatory_failures
