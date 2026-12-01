"""End-to-End Acceptance Integration Tests for Finova AI Session 18.

Validates the complete production verification pipeline across both positive
and negative paths:
  SEC Filing Evidence / Calculation Provenance -> Trend Receipt ->
  Evidence Verification -> Claim Outcome -> Report Audit -> Company Verification Status.

Strict Fail-Closed Invariants Enforced:
1. Valid provenance returns 'verified' when all substantive claims are supported.
2. Unapproved SEC host downgrades the final production response.
3. URL accession mismatch downgrades the final production response.
4. URL CIK mismatch downgrades the final production response.
5. Annual fiscal-year mismatch downgrades the final production response.
6. Invalid trend receipt downgrades the final production response.
7. Period-alignment failure downgrades the final production response.
8. Contradicted claims cannot produce a verified report.
9. Rendered Markdown header strictly matches the final reconciled status.
10. Orchestration response, report object, metadata, and database records agree.
"""

from __future__ import annotations

import tempfile
from unittest.mock import MagicMock

from backend.agents.agent_models import (
    ReportGenerationRequest,
    ReportGenerationResponse,
)
from backend.agents.financial_analyst_agent import FinancialAnalystAgent
from backend.agents.report_agent import ReportAgent
from backend.agents.research_agent import ResearchAgent
from backend.agents.research_coordinator import ResearchCoordinator
from backend.agents.research_planner import ResearchPlanner
from backend.agents.supervisor import SupervisorAgent
from backend.agents.verification_agent import VerificationAgent
from backend.data.storage import Database
from backend.finance.financial_trends import (
    extract_accession_from_url,
    extract_cik_from_url,
    validate_calculation_provenance,
)
from backend.orchestration.graph import FinovaOrchestrationEngine
from backend.retrieval.retrieval_models import HybridSearchResponse, HybridSearchResult
from backend.verification.verification_service import reconcile_claim_set_status


def _build_valid_company_report_data() -> dict:
    """Build mock report dictionary simulating production output for Microsoft (MSFT)."""
    return {
        "report_id": "rep_msft_fy2023_test",
        "ticker": "MSFT",
        "company_name": "Microsoft Corporation",
        "reporting_period": "FY2023",
        "title": "Autonomous Financial Research Report: Microsoft Corporation (MSFT)",
        "status": "COMPLETED",
        "verification_status": "UNVERIFIED",
        "markdown_content": (
            "# Autonomous Financial Research Report: Microsoft Corporation (MSFT)\n"
            "**Reporting Period:** FY2023  \n"
            "**Verification Status:** `UNVERIFIED`  \n\n"
            "---\n\n"
            "## Executive Summary\n"
            "In FY2023, Microsoft Corporation reported total revenues of $211.9 billion [E1]. "
            "Revenue expanded by 6.88% year-over-year [C1]. "
            "Across the three-year period from FY2021 to FY2023, Microsoft demonstrated monotonic upward revenue growth [C2].\n"
        ),
        "sections": [
            {
                "section_key": "executive_summary",
                "title": "Executive Summary",
                "content_markdown": (
                    "In FY2023, Microsoft Corporation reported total revenues of $211.9 billion [E1]. "
                    "Revenue expanded by 6.88% year-over-year [C1]. "
                    "Across the three-year period from FY2021 to FY2023, Microsoft demonstrated monotonic upward revenue growth [C2]."
                ),
            }
        ],
        "metadata": {"verification_status": "UNVERIFIED"},
    }


def _build_valid_evidence_and_receipts():
    """Build valid statutory filing passages and deterministic calculation receipts."""
    evidence = [
        {
            "chunk_id": "chk_msft_rev_2023",
            "citation_id": "E1",
            "ticker": "MSFT",
            "cik": "0000789019",
            "form_type": "10-K",
            "filing_date": "2023-07-27",
            "report_date": "2023-06-30",
            "reporting_period": "FY2023",
            "accession_number": "0000950170-23-035122",
            "section_identifier": "ITEM_7",
            "chunk_text": "Total revenue for fiscal year 2023 was $211,915 million, compared to $198,270 million in fiscal year 2022.",
            "source_url": "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm",
            "description": "Total revenue reported in Form 10-K Item 7",
        }
    ]

    calc_annual = {
        "citation_id": "C1",
        "calculation_id": "0000789019_revenue_growth_annual_2023-06-30",
        "metric_name": "revenue_growth",
        "fiscal_year": 2023,
        "fiscal_period": "FY",
        "period_type": "annual",
        "period_start": "2022-07-01",
        "period_end": "2023-06-30",
        "calculated_value": 6.88,
        "unit": "%",
        "formula_name": "Percentage Growth",
        "formula_expression": "((V1 - V0) / V0) * 100",
        "calculation_status": "calculated",
        "cik": "0000789019",
        "input_observations": [
            {
                "metric_name": "Revenues",
                "value": 211915000000.0,
                "period_start": "2022-07-01",
                "period_end": "2023-06-30",
                "accession_number": "0000950170-23-035122",
                "source_url": "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm",
                "filing_type": "10-K",
            }
        ],
        "inputs": [
            {
                "input_name": "revenue_prior",
                "value": 198270000000.0,
                "accession_number": "0000950170-23-035122",
                "source_url": "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm",
            }
        ],
    }

    calc_trend = {
        "citation_id": "C2",
        "calculation_id": "0000789019_revenue_trend_2021_2023",
        "metric_name": "revenue Trend",
        "formula_name": "Multi-Period Percentage Growth Analysis",
        "formula_expression": "((V_end - V_start) / abs(V_start)) * 100",
        "calculated_value": 26.07,
        "unit": "%",
        "period_start": "FY2021",
        "period_end": "FY2023",
        "periods": ["FY2021", "FY2022", "FY2023"],
        "start_value": 168088000000.0,
        "end_value": 211915000000.0,
        "absolute_change": 43827000000.0,
        "percentage_change": 26.07,
        "trajectory": "MONOTONIC_UPWARD",
        "observations": [
            {"period": "FY2021", "value": 168088000000.0, "unit": "USD"},
            {"period": "FY2022", "value": 198270000000.0, "unit": "USD"},
            {"period": "FY2023", "value": 211915000000.0, "unit": "USD"},
        ],
        "inputs": [
            {"input_name": "start_value", "value": 168088000000.0, "unit": "USD"},
            {"input_name": "end_value", "value": 211915000000.0, "unit": "USD"},
            {"input_name": "absolute_change", "value": 43827000000.0, "unit": "USD"},
            {"input_name": "percentage_change", "value": 26.07, "unit": "%"},
        ],
        "supporting_receipt_ids": [
            "0000789019_revenue_growth_annual_2023-06-30"
        ],
        "provenance_trace": [calc_annual],
        "cik": "0000789019",
    }

    return evidence, [calc_annual, calc_trend]


# ==============================================================================
# 1. Positive-Path Acceptance Test
# ==============================================================================


def test_positive_path_verified_company_report():
    """Verify that a compliant report with valid SEC provenance achieves 'verified' status."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=receipts,
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    # 1. Verification agent overall status must be VERIFIED
    assert audit_res["overall_status"] == "verified"
    assert audit_res["is_valid"] is True
    assert audit_res["unsupported_claims"] == 0
    assert audit_res["contradicted_claims"] == 0
    assert audit_res["supported_claims"] > 0
    assert audit_res["provenance_failures"] == 0
    assert audit_res["period_alignment_failures"] == 0

    # 2. Report data dictionary and Markdown synchronized
    assert report_data["verification_status"] == "verified"
    assert report_data["metadata"]["verification_status"] == "verified"
    assert "**Verification Status:** `VERIFIED`" in report_data["markdown_content"]

    # 3. Sections updated
    for sec in report_data["sections"]:
        assert sec["verification_status"] == "verified"


# ==============================================================================
# 2. Negative-Path Acceptance Tests (Fail-Closed Propagation)
# ==============================================================================


def test_negative_path_unapproved_sec_host_downgrades_report():
    """Verify that an unapproved host fails provenance, marks claim UNSUPPORTED, and blocks 'verified' status."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    # Inject unauthorized host into underlying calculation
    bad_annual = dict(receipts[0])
    bad_annual["input_observations"] = [
        {
            "metric_name": "Revenues",
            "value": 211915000000.0,
            "period_start": "2022-07-01",
            "period_end": "2023-06-30",
            "accession_number": "0000950170-23-035122",
            "source_url": "https://sec.gov.unauthorized-phishing.com/data/msft.htm",  # Lookalike / non-SEC host
            "filing_type": "10-K",
        }
    ]
    bad_annual["inputs"] = bad_annual["input_observations"]
    bad_trend = dict(receipts[1])
    bad_trend["provenance_trace"] = [bad_annual]

    # Verify helper detects the invalid host
    ok, msg, _ = validate_calculation_provenance(bad_annual)
    assert ok is False
    assert "Invalid non-SEC source URL host" in msg

    # Run production verification agent
    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=[bad_annual, bad_trend],
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    # Must NOT be verified or verified_with_warnings!
    assert audit_res["overall_status"] != "verified"
    assert audit_res["overall_status"] != "verified_with_warnings"
    assert audit_res["overall_status"] == "partially_verified"
    assert audit_res["provenance_failures"] > 0
    assert report_data["verification_status"] == "partially_verified"
    assert "**Verification Status:** `PARTIALLY_VERIFIED`" in report_data["markdown_content"]


def test_negative_path_accession_mismatch_downgrades_report():
    """Verify that URL accession mismatch propagates fail-closed and prevents 'verified' status."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    bad_annual = dict(receipts[0])
    bad_annual["input_observations"] = [
        {
            "metric_name": "Revenues",
            "value": 211915000000.0,
            "period_start": "2022-07-01",
            "period_end": "2023-06-30",
            "accession_number": "0000950170-23-035122",
            # URL contains a different valid accession
            "source_url": "https://www.sec.gov/Archives/edgar/data/789019/000104581024000029/msft.htm",
            "filing_type": "10-K",
        }
    ]
    bad_annual["inputs"] = bad_annual["input_observations"]
    bad_trend = dict(receipts[1])
    bad_trend["provenance_trace"] = [bad_annual]

    ok, msg, _ = validate_calculation_provenance(bad_annual)
    assert ok is False
    assert "Accession mismatch" in msg

    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=[bad_annual, bad_trend],
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    assert audit_res["overall_status"] != "verified"
    assert audit_res["overall_status"] != "verified_with_warnings"
    assert audit_res["overall_status"] == "partially_verified"
    assert report_data["verification_status"] == "partially_verified"
    assert "**Verification Status:** `PARTIALLY_VERIFIED`" in report_data["markdown_content"]


def test_negative_path_cik_mismatch_downgrades_report():
    """Verify that URL CIK mismatch propagates fail-closed and prevents 'verified' status."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    bad_annual = dict(receipts[0])
    bad_annual["input_observations"] = [
        {
            "metric_name": "Revenues",
            "value": 211915000000.0,
            "period_start": "2022-07-01",
            "period_end": "2023-06-30",
            "accession_number": "0000950170-23-035122",
            # URL belongs to Tesla CIK 1318605, not MSFT 789019
            "source_url": "https://www.sec.gov/Archives/edgar/data/1318605/000095017023035122/msft.htm",
            "filing_type": "10-K",
        }
    ]
    bad_annual["inputs"] = bad_annual["input_observations"]
    bad_trend = dict(receipts[1])
    bad_trend["provenance_trace"] = [bad_annual]

    ok, msg, _ = validate_calculation_provenance(bad_annual)
    assert ok is False
    assert "CIK mismatch" in msg

    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=[bad_annual, bad_trend],
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    assert audit_res["overall_status"] != "verified"
    assert audit_res["overall_status"] != "verified_with_warnings"
    assert audit_res["overall_status"] == "partially_verified"
    assert report_data["verification_status"] == "partially_verified"


def test_negative_path_annual_fiscal_year_discrepancy_downgrades_report():
    """Verify that zero-tolerance annual fiscal-year discrepancy blocks 'verified' status."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    bad_annual = dict(receipts[0])
    bad_annual["fiscal_year"] = 2024  # Stored FY2024 vs period_end 2023-06-30
    bad_trend = dict(receipts[1])
    bad_trend["provenance_trace"] = [bad_annual]

    ok, msg, _ = validate_calculation_provenance(bad_annual)
    assert ok is False
    assert "conflicts with stored fiscal_year 2024" in msg

    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=[bad_annual, bad_trend],
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    assert audit_res["overall_status"] != "verified"
    assert audit_res["overall_status"] != "verified_with_warnings"
    assert audit_res["overall_status"] == "partially_verified"
    assert report_data["verification_status"] == "partially_verified"


def test_negative_path_invalid_trend_receipt_downgrades_report():
    """Verify that mathematical/trajectory failure in trend receipt blocks 'verified' status."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    bad_trend = dict(receipts[1])
    # Arithmetic contradiction: end value less than start value, but claims monotonic upward
    bad_trend["observations"] = [
        {"period": "FY2021", "value": 200.0, "unit": "USD"},
        {"period": "FY2022", "value": 150.0, "unit": "USD"},
        {"period": "FY2023", "value": 100.0, "unit": "USD"},
    ]
    bad_trend["start_value"] = 200.0
    bad_trend["end_value"] = 100.0
    bad_trend["percentage_change"] = -50.0
    bad_trend["trajectory"] = "MONOTONIC_UPWARD"  # Declared upward but numbers decline

    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=[receipts[0], bad_trend],
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    assert audit_res["overall_status"] != "verified"
    assert audit_res["overall_status"] != "verified_with_warnings"
    assert audit_res["overall_status"] == "partially_verified"


def test_negative_path_period_alignment_failure_downgrades_report():
    """Verify that reporting period mismatch between claim and evidence blocks 'verified' status."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    # Modify report narrative claim to assert FY2015 when evidence is FY2023
    report_data["markdown_content"] = (
        "# Autonomous Financial Research Report: Microsoft Corporation (MSFT)\n"
        "**Reporting Period:** FY2023  \n"
        "**Verification Status:** `UNVERIFIED`  \n\n"
        "---\n\n"
        "## Executive Summary\n"
        "In FY2015, Microsoft Corporation reported total revenues of $211.9 billion [E1].\n"
    )
    report_data["sections"][0]["content_markdown"] = (
        "In FY2015, Microsoft Corporation reported total revenues of $211.9 billion [E1]."
    )

    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=receipts,
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    assert audit_res["overall_status"] != "verified"
    assert audit_res["overall_status"] != "verified_with_warnings"
    assert audit_res["period_alignment_failures"] > 0


def test_negative_path_contradicted_claims_rejects_report():
    """Verify that direct contradiction with cited evidence rejects the report."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    # Evidence states revenue increased; claim asserts revenue decreased (direct directional contradiction)
    evidence[0]["chunk_text"] = (
        "Total revenue for fiscal year 2023 increased to $211,915 million, compared to $198,270 million in fiscal year 2022."
    )
    report_data["markdown_content"] = (
        "# Autonomous Financial Research Report: Microsoft Corporation (MSFT)\n"
        "**Reporting Period:** FY2023  \n"
        "**Verification Status:** `UNVERIFIED`  \n\n"
        "---\n\n"
        "## Executive Summary\n"
        "In FY2023, Microsoft Corporation reported that total revenues decreased sharply [E1].\n"
    )
    report_data["sections"][0]["content_markdown"] = (
        "In FY2023, Microsoft Corporation reported that total revenues decreased sharply [E1]."
    )

    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=receipts,
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    assert audit_res["overall_status"] in ("contradicted", "rejected")
    assert audit_res["is_valid"] is False
    assert report_data["status"] == "REJECTED"
    assert "**Verification Status:** `CONTRADICTED`" in report_data["markdown_content"]


def test_markdown_header_matches_final_reconciled_status():
    """Verify that rendered markdown header always synchronizes with the post-verification status."""
    report_data = _build_valid_company_report_data()
    evidence, receipts = _build_valid_evidence_and_receipts()

    verifier_agent = VerificationAgent()
    audit_res = verifier_agent.verify_report(
        report_data=report_data,
        evidence=evidence,
        receipts=receipts,
        question="Analyze Microsoft FY2023 revenue performance.",
    )

    expected_status_header = f"**Verification Status:** `{audit_res['overall_status'].upper()}`"
    assert expected_status_header in report_data["markdown_content"]


# ==============================================================================
# 3. URL Query Parameter and Filename Security Test
# ==============================================================================


def test_sec_url_query_param_accession_ignored():
    """Verify that extract_accession_from_url ignores query string accessions and supplementary filenames."""
    # 1. Query parameter containing an unrelated accession
    url_with_query = (
        "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm"
        "?unrelated_ref=0001234567-99-000001"
    )
    accn = extract_accession_from_url(url_with_query)
    assert accn == "0000950170-23-035122"
    assert accn != "0001234567-99-000001"

    # 2. Supplementary filename containing an unrelated accession inside the directory
    url_with_filename = (
        "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/"
        "compare_to_0001234567-99-000001.htm"
    )
    accn_file = extract_accession_from_url(url_with_filename)
    assert accn_file == "0000950170-23-035122"

    # 3. Inline XBRL viewer query parameter
    url_ix = (
        "https://www.sec.gov/ix?doc=/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm"
    )
    accn_ix = extract_accession_from_url(url_ix)
    assert accn_ix == "0000950170-23-035122"

    # 4. CIK extraction ignores query parameters
    url_cik_query = (
        "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft.htm?sponsor_cik=0001318605"
    )
    extracted_cik = extract_cik_from_url(url_cik_query)
    assert extracted_cik == "789019"
    assert extracted_cik != "1318605"


# ==============================================================================
# 4. Full Production Orchestration Engine End-to-End Test
# ==============================================================================


def test_production_orchestration_engine_negative_path():
    """Verify that an invalid SEC source injected into the engine prevents verified status."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db = Database(db_path=tmp.name)

    mock_search = MagicMock()
    mock_search.search.return_value = HybridSearchResponse(
        query="Apple margins",
        retrieval_mode="hybrid_rrf",
        status="success",
        total_results=1,
        results=[
            HybridSearchResult(
                chunk_id="chunk_aapl_1",
                ticker="AAPL",
                company_name="Apple Inc.",
                cik="0000320193",
                accession_number="0000320193-23-000106",
                filing_type="10-K",
                filing_date="2023-11-03",
                section_identifier="ITEM_1",
                section_title="Business",
                chunk_text="Apple designs, manufactures and markets smartphones.",
                source_url="https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm",
                retrieval_sources=["hybrid"],
                rrf_score=0.033,
            )
        ],
        diagnostics={},
        warnings=[],
    )

    mock_reranker = MagicMock()
    mock_reranker.rerank.side_effect = lambda query, candidates, top_k: (candidates, {})

    # Mock calculation service providing a calculation with an unapproved non-SEC source URL
    mock_calc_svc = MagicMock()
    calc_summary = MagicMock()
    calc_summary.calculations = [
        MagicMock(
            model_dump=lambda: {
                "calculation_id": "c_gm_2023",
                "ticker": "AAPL",
                "cik": "0000320193",
                "company_name": "Apple Inc.",
                "metric_name": "gross_profit_margin",
                "calculated_value": 44.13,
                "unit": "percentage",
                "period_type": "annual",
                "period_end": "2023-09-30",
                "fiscal_year": 2023,
                "fiscal_period": "FY",
                "formula_name": "Gross Profit Margin",
                "formula_expression": "(Gross Profit / Revenue) * 100",
                "status": "calculated",
                "input_observations": [
                    {
                        "metric_name": "revenue",
                        "value": 383285000000.0,
                        "period_start": "2022-10-01",
                        "period_end": "2023-09-30",
                        "accession_number": "0000320193-23-000106",
                        "source_url": "https://unauthorized-domain.com/aapl.htm",  # Unapproved host
                    }
                ],
                "inputs": [
                    {
                        "input_name": "revenue",
                        "value": 383285000000.0,
                        "accession_number": "0000320193-23-000106",
                        "source_url": "https://unauthorized-domain.com/aapl.htm",  # Unapproved host
                    }
                ],
            },
            calculation_id="c_gm_2023",
            metric_name="gross_profit_margin",
            calculated_value=44.13,
            unit="percentage",
            fiscal_year=2023,
            fiscal_period="FY",
            formula_name="Gross Profit Margin",
            formula_expression="(Gross Profit / Revenue) * 100",
            status="calculated",
            company_name="Apple Inc.",
        )
    ]
    mock_calc_svc.calculate_company_metrics.return_value = calc_summary

    planner = ResearchPlanner()
    research = ResearchAgent(search_service=mock_search, cross_encoder=mock_reranker)
    analyst = FinancialAnalystAgent(calculation_service=mock_calc_svc)
    coordinator = ResearchCoordinator()
    report_agent = ReportAgent()
    verifier = VerificationAgent()
    supervisor = SupervisorAgent()

    engine = FinovaOrchestrationEngine(
        database=db,
        supervisor_agent=supervisor,
        research_planner=planner,
        research_agent=research,
        financial_analyst_agent=analyst,
        research_coordinator=coordinator,
        report_agent=report_agent,
        verification_agent=verifier,
    )

    request = ReportGenerationRequest(
        question="Produce a financial research brief on Apple Inc. for FY2023 covering gross profit margin.",
        ticker="AAPL",
        company_name="Apple Inc.",
        reporting_period="FY2023",
        output_format="markdown",
    )

    response = engine.run_report(request)

    assert isinstance(response, ReportGenerationResponse)
    # 1. Report generation succeeds (distinct from verification status)
    assert response.status.lower() == "completed"

    # 2. Verification status MUST NOT be 'verified' or 'verified_with_warnings'
    assert response.verification_status != "verified"
    assert response.verification_status != "verified_with_warnings"
    assert response.verification_status in ("partially_verified", "unverified", "rejected")

    # 3. Report object, metadata, and response agree
    assert response.report is not None
    assert response.report.verification_status == response.verification_status
    if response.report.metadata:
        assert response.report.metadata.verification_status == response.verification_status

    # 4. Markdown content header agrees with reconciled status
    assert response.markdown_content is not None
    assert (
        f"**Verification Status:** `{response.verification_status.upper()}`"
        in response.markdown_content
    )

    # 5. Persisted SQLite record agrees with reconciled status
    saved_db_rep = db.get_research_report(response.report_id)
    assert saved_db_rep is not None
    assert saved_db_rep["verification_status"] == response.verification_status


def test_reconcile_claim_set_status_helper():
    """Verify the production reconcile_claim_set_status function."""
    claims = [
        {"claim_id": "c1", "is_verifiable": True, "outcome": "supported"},
        {"claim_id": "c2", "is_verifiable": True, "outcome": "supported"},
        {"claim_id": "c3", "is_verifiable": False, "outcome": "not_verifiable"},
    ]
    # Clean run
    status, metrics = reconcile_claim_set_status(claims, provenance_failures=0)
    assert status == "verified"
    assert metrics["substantive_claims"] == 2
    assert metrics["supported_claims"] == 2

    # With provenance failure
    status_fail, metrics_fail = reconcile_claim_set_status(claims, provenance_failures=1)
    assert status_fail == "partially_verified"
    assert status_fail != "verified"
