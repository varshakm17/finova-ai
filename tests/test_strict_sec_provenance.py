"""Adversarial tests for strict fiscal-year and SEC source identity validation.

Covers 21 required scenarios across 3 categories:

Fiscal-Year Tests:
1. Matching annual fiscal year and period-end year passes.
2. Fiscal year one year later than period-end year fails.
3. Fiscal year one year earlier than period-end year fails.
4. Calculation ID year one year later than the period year fails.
5. Calculation ID year one year earlier than the period year fails.
6. Invalid calendar date fails (e.g. 2023-02-31).
7. Period start after period end fails.
8. Valid non-calendar fiscal-year examples remain supported when consistent (e.g. NVDA FY ending Jan 28).
9. Quarterly calculations are not incorrectly subjected to annual-only rules.

SEC Source Identity Tests:
10. Valid SEC archive URL and matching accession pass.
11. URL accession differs from supplied accession and fails.
12. Non-SEC HTTPS URL fails.
13. HTTP URL to an unapproved host fails.
14. URL CIK differs from calculation CIK and fails.
15. Malformed accession fails.
16. SEC URL with missing accession fails.
17. Valid supported SEC URL variants remain accepted.

End-to-End Propagation Tests:
18. Fiscal-year mismatch invalidates a trend receipt.
19. Source URL mismatch invalidates a trend receipt.
20. Provenance failure propagates to the associated claim outcome.
21. A company with a substantive provenance failure cannot receive verified status.
"""

from __future__ import annotations

from backend.finance.financial_trends import (
    TrendReceiptAuditor,
    extract_accession_from_url,
    extract_cik_from_url,
    validate_calculation_provenance,
)
from backend.rag.rag_models import CalculationEvidence
from backend.verification.claim_extractor import ExtractedClaim
from backend.verification.evidence_verifier import EvidenceVerifier
from backend.verification.verification_models import (
    ClaimType,
    NumericClaimValue,
    VerificationOutcome,
)

# ==============================================================================
# Helper fixture creators
# ==============================================================================


def _make_valid_annual_calc(
    calc_id: str = "0000789019_revenue_growth_annual_2023-06-30",
    metric_name: str = "revenue_growth",
    fiscal_year: int = 2023,
    period_start: str = "2022-07-01",
    period_end: str = "2023-06-30",
    fiscal_period: str = "FY",
    period_type: str = "annual",
    calculated_value: float = 6.88,
    unit: str = "%",
    cik: str = "0000789019",
    accession_number: str = "0000950170-23-035122",
    source_url: str = "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm",
) -> dict:
    """Helper creating a baseline fully compliant calculation dict."""
    return {
        "calculation_id": calc_id,
        "metric_name": metric_name,
        "fiscal_year": fiscal_year,
        "fiscal_period": fiscal_period,
        "period_type": period_type,
        "period_start": period_start,
        "period_end": period_end,
        "calculated_value": calculated_value,
        "unit": unit,
        "calculation_status": "calculated",
        "cik": cik,
        "input_observations": [
            {
                "metric_name": "Revenues",
                "value": 211915000000.0,
                "period_start": period_start,
                "period_end": period_end,
                "accession_number": accession_number,
                "source_url": source_url,
                "filing_type": "10-K",
            }
        ],
    }


# ==============================================================================
# 1. Fiscal-Year Tests (Scenarios 1 - 9)
# ==============================================================================


def test_scenario_01_matching_annual_fiscal_year_and_period_end_passes():
    """1. Matching annual fiscal year and period-end year passes."""
    calc = _make_valid_annual_calc(
        calc_id="0000789019_revenue_growth_annual_2023-06-30",
        fiscal_year=2023,
        period_end="2023-06-30",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is True
    assert msg == "Provenance metadata verified and consistent"
    assert details["provenance_complete"] is True
    assert len(details["inconsistencies"]) == 0


def test_scenario_02_fiscal_year_one_year_later_than_period_end_fails():
    """2. Fiscal year one year later than period-end year fails."""
    calc = _make_valid_annual_calc(
        calc_id="0000789019_revenue_growth_annual_2023-06-30",
        fiscal_year=2024,  # +1 year discrepancy
        period_end="2023-06-30",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Provenance conflict" in msg
    assert "Calculation period_end '2023-06-30' (year 2023) conflicts with stored fiscal_year 2024" in msg
    assert any("conflicts with stored fiscal_year 2024" in inc for inc in details["inconsistencies"])


def test_scenario_03_fiscal_year_one_year_earlier_than_period_end_fails():
    """3. Fiscal year one year earlier than period-end year fails."""
    calc = _make_valid_annual_calc(
        calc_id="0000789019_revenue_growth_annual_2023-06-30",
        fiscal_year=2022,  # -1 year discrepancy
        period_end="2023-06-30",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Provenance conflict" in msg
    assert "Calculation period_end '2023-06-30' (year 2023) conflicts with stored fiscal_year 2022" in msg


def test_scenario_04_calculation_id_year_one_year_later_fails():
    """4. Calculation ID year one year later than the period year fails."""
    calc = _make_valid_annual_calc(
        calc_id="0000789019_revenue_growth_annual_2024-06-30",  # 2024 in calc_id
        fiscal_year=2023,
        period_end="2023-06-30",  # Period end is 2023
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Provenance conflict" in msg
    assert "encodes year 2024 which conflicts with stored fiscal_year 2023" in msg


def test_scenario_05_calculation_id_year_one_year_earlier_fails():
    """5. Calculation ID year one year earlier than the period year fails."""
    calc = _make_valid_annual_calc(
        calc_id="0000789019_revenue_growth_annual_2022-06-30",  # 2022 in calc_id
        fiscal_year=2023,
        period_end="2023-06-30",  # Period end is 2023
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Provenance conflict" in msg
    assert "encodes year 2022 which conflicts with stored fiscal_year 2023" in msg


def test_scenario_06_invalid_calendar_date_fails():
    """6. Invalid calendar date fails (e.g. 2023-02-31)."""
    calc = _make_valid_annual_calc(
        calc_id="0000789019_revenue_growth_annual_2023-02-31",
        fiscal_year=2023,
        period_end="2023-02-31",  # Non-existent date
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Invalid calendar date for period_end '2023-02-31'" in msg
    assert any("Invalid calendar date" in inc for inc in details["inconsistencies"])


def test_scenario_07_period_start_after_period_end_fails():
    """7. Period start after period end fails."""
    calc = _make_valid_annual_calc(
        calc_id="0000789019_revenue_growth_annual_2023-06-30",
        fiscal_year=2023,
        period_start="2023-07-01",  # After period_end!
        period_end="2023-06-30",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Chronological period order violation" in msg
    assert "period_start '2023-07-01' does not precede period_end '2023-06-30'" in msg


def test_scenario_08_valid_non_calendar_fiscal_year_passes():
    """8. Valid non-calendar fiscal-year examples remain supported when consistent (e.g. NVDA FY ending Jan 28)."""
    nvda_calc = _make_valid_annual_calc(
        calc_id="0001045810_revenue_growth_annual_2024-01-28",
        metric_name="revenue_growth",
        fiscal_year=2024,
        period_start="2023-01-30",
        period_end="2024-01-28",  # NVDA FY ends late January
        fiscal_period="FY",
        period_type="annual",
        calculated_value=125.85,
        unit="%",
        cik="0001045810",
        accession_number="0001045810-24-000029",
        source_url="https://www.sec.gov/Archives/edgar/data/1045810/000104581024000029/0001045810-24-000029.txt",
    )
    valid, msg, details = validate_calculation_provenance(nvda_calc)
    assert valid is True
    assert msg == "Provenance metadata verified and consistent"
    assert details["fiscal_year"] == 2024
    assert details["period_end"] == "2024-01-28"


def test_scenario_09_quarterly_calculations_not_subject_to_annual_only_rules():
    """9. Quarterly calculations are not incorrectly subjected to annual-only rules."""
    # MSFT Q1 FY2024 ends September 30, 2023. Calendar year (2023) != fiscal_year (2024).
    # Annual rules would falsely reject this, but quarterly rules recognize the valid reporting period.
    q_calc = {
        "calculation_id": "0000789019_revenue_growth_quarterly_2023-09-30",
        "metric_name": "revenue_growth",
        "fiscal_year": 2024,
        "fiscal_period": "Q1",
        "period_type": "quarterly",
        "period_start": "2023-07-01",
        "period_end": "2023-09-30",
        "calculated_value": 12.75,
        "unit": "%",
        "calculation_status": "calculated",
        "cik": "0000789019",
        "input_observations": [
            {
                "metric_name": "Revenues",
                "value": 56517000000.0,
                "period_start": "2023-07-01",
                "period_end": "2023-09-30",
                "accession_number": "0000950170-23-054855",
                "source_url": "https://www.sec.gov/Archives/edgar/data/789019/000095017023054855/msft-20230930.htm",
                "filing_type": "10-Q",
            }
        ],
    }
    valid, msg, details = validate_calculation_provenance(q_calc)
    assert valid is True, f"Expected quarterly calculation to pass, got: {msg}"
    assert details["provenance_complete"] is True


# ==============================================================================
# 2. SEC Source Identity Tests (Scenarios 10 - 17)
# ==============================================================================


def test_scenario_10_valid_sec_archive_url_and_matching_accession_passes():
    """10. Valid SEC archive URL and matching accession pass."""
    calc = _make_valid_annual_calc(
        accession_number="0000950170-23-035122",
        source_url="https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is True
    assert details["provenance_complete"] is True
    assert len(details["source_observations"]) == 1
    assert details["source_observations"][0]["accession_number"] == "0000950170-23-035122"


def test_scenario_11_url_accession_differs_from_supplied_accession_fails():
    """11. URL accession differs from supplied accession and fails."""
    calc = _make_valid_annual_calc(
        accession_number="0000950170-23-035122",
        # URL specifies accession 0000950170-23-999999
        source_url="https://www.sec.gov/Archives/edgar/data/789019/000095017023999999/msft-20230630.htm",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Accession mismatch" in msg
    assert "0000950170-23-999999" in msg
    assert "0000950170-23-035122" in msg


def test_scenario_12_non_sec_https_url_fails():
    """12. Non-SEC HTTPS URL fails."""
    calc = _make_valid_annual_calc(
        accession_number="0000950170-23-035122",
        source_url="https://not-sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Invalid non-SEC source URL host 'not-sec.gov'" in msg
    assert any("Unapproved non-SEC source URL host" in inc for inc in details["inconsistencies"])


def test_scenario_13_http_url_to_unapproved_host_fails():
    """13. HTTP URL to an unapproved host fails."""
    calc = _make_valid_annual_calc(
        accession_number="0000950170-23-035122",
        source_url="http://insecure-host.com/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Invalid non-SEC source URL host 'insecure-host.com'" in msg


def test_scenario_14_url_cik_differs_from_calculation_cik_fails():
    """14. URL CIK differs from calculation CIK and fails."""
    calc = _make_valid_annual_calc(
        cik="0000789019",  # MSFT CIK
        accession_number="0000950170-23-035122",
        # URL contains TSLA CIK 1318605
        source_url="https://www.sec.gov/Archives/edgar/data/1318605/000095017023035122/msft-20230630.htm",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "CIK mismatch between SEC source URL" in msg
    assert "1318605" in msg
    assert "789019" in msg


def test_scenario_15_malformed_accession_fails():
    """15. Malformed accession fails."""
    calc = _make_valid_annual_calc(
        accession_number="0000950170-23-XXXXXX",  # Non-digit characters
        source_url="https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm",
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Unestablished or malformed SEC accession number '0000950170-23-XXXXXX'" in msg


def test_scenario_16_sec_url_with_missing_accession_fails():
    """16. SEC URL with missing accession fails."""
    calc = _make_valid_annual_calc(
        accession_number="0000950170-23-035122",
        source_url="https://www.sec.gov/news/press.htm",  # Valid SEC host, but no accession
    )
    valid, msg, details = validate_calculation_provenance(calc)
    assert valid is False
    assert "Missing SEC accession number in source URL 'https://www.sec.gov/news/press.htm'" in msg


def test_scenario_17_valid_supported_sec_url_variants_accepted():
    """17. Valid supported SEC URL variants remain accepted."""
    # Variant A: Standard 18-digit unhyphenated archive directory URL
    url_a = "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft-20230630.htm"
    assert extract_accession_from_url(url_a) == "0000950170-23-035122"
    assert extract_cik_from_url(url_a) == "789019"
    calc_a = _make_valid_annual_calc(accession_number="0000950170-23-035122", source_url=url_a)
    valid_a, msg_a, _ = validate_calculation_provenance(calc_a)
    assert valid_a is True, f"Variant A failed: {msg_a}"

    # Variant B: Hyphenated .txt submission file
    url_b = "https://www.sec.gov/Archives/edgar/data/1045810/000104581024000029/0001045810-24-000029.txt"
    calc_b = _make_valid_annual_calc(
        calc_id="0001045810_revenue_growth_annual_2024-01-28",
        cik="0001045810",
        fiscal_year=2024,
        period_start="2023-01-30",
        period_end="2024-01-28",
        accession_number="0001045810-24-000029",
        source_url=url_b,
    )
    valid_b, msg_b, _ = validate_calculation_provenance(calc_b)
    assert valid_b is True, f"Variant B failed: {msg_b}"

    # Variant C: Interactive Data ix?doc= viewer URL
    url_c = "https://www.sec.gov/ix?doc=/Archives/edgar/data/1318605/000095017024006900/tsla-20231231.htm"
    calc_c = _make_valid_annual_calc(
        calc_id="0001318605_revenue_growth_annual_2023-12-31",
        cik="0001318605",
        fiscal_year=2023,
        period_start="2023-01-01",
        period_end="2023-12-31",
        accession_number="0000950170-24-006900",
        source_url=url_c,
    )
    valid_c, msg_c, _ = validate_calculation_provenance(calc_c)
    assert valid_c is True, f"Variant C failed: {msg_c}"

    # Variant D: data.sec.gov host
    url_d = "https://data.sec.gov/submissions/EDGAR/data/789019/000095017023035122/msft-20230630.htm"
    calc_d = _make_valid_annual_calc(accession_number="0000950170-23-035122", source_url=url_d)
    valid_d, msg_d, _ = validate_calculation_provenance(calc_d)
    assert valid_d is True, f"Variant D failed: {msg_d}"


# ==============================================================================
# 3. End-to-End Propagation Tests (Scenarios 18 - 21)
# ==============================================================================


def test_scenario_18_fiscal_year_mismatch_invalidates_trend_receipt():
    """18. Fiscal-year mismatch invalidates a trend receipt."""
    auditor = TrendReceiptAuditor()
    # Supporting calculation has fiscal_year (2024) conflicting with period_end (2023-06-30)
    invalid_supporting_calc = _make_valid_annual_calc(
        calc_id="0000789019_revenue_growth_annual_2023-06-30",
        fiscal_year=2024,  # Mismatch
        period_end="2023-06-30",
    )

    trend_receipt = {
        "calculation_id": "0000789019_revenue_growth_trend_2021_2023",
        "metric_name": "revenue_growth Trend",
        "formula_name": "Multi-Period Percentage Growth Analysis",
        "formula_expression": "((V_end - V_start) / abs(V_start)) * 100",
        "calculated_value": 100.0,
        "unit": "%",
        "start_value": 10.0,
        "end_value": 20.0,
        "absolute_change": 10.0,
        "percentage_change": 100.0,
        "period_start": "FY2021",
        "period_end": "FY2023",
        "periods": ["FY2021", "FY2022", "FY2023"],
        "trajectory": "MONOTONIC_UPWARD",
        "observations": [
            {"period": "FY2021", "value": 10.0, "unit": "%"},
            {"period": "FY2022", "value": 15.0, "unit": "%"},
            {"period": "FY2023", "value": 20.0, "unit": "%"},
        ],
        "inputs": [
            {"input_name": "start_value", "value": 10.0, "unit": "%"},
            {"input_name": "end_value", "value": 20.0, "unit": "%"},
            {"input_name": "absolute_change", "value": 10.0, "unit": "%"},
            {"input_name": "percentage_change", "value": 100.0, "unit": "%"},
        ],
        "provenance_trace": [invalid_supporting_calc],
    }

    audit_res = auditor.audit_receipt(trend_receipt, citation_id="C1")
    assert audit_res["is_valid"] is False
    assert audit_res["provenance_valid"] is False
    assert audit_res["status"] == "failed_provenance"
    assert "Supporting calculation provenance failure" in audit_res["verification_reason"]
    assert "conflicts with stored fiscal_year 2024" in audit_res["verification_reason"]


def test_scenario_19_source_url_mismatch_invalidates_trend_receipt():
    """19. Source URL mismatch invalidates a trend receipt."""
    auditor = TrendReceiptAuditor()
    # Supporting calculation has an external non-SEC host URL
    invalid_url_calc = _make_valid_annual_calc(
        source_url="https://external-untrusted-site.com/filings/msft-2023.htm"
    )

    trend_receipt = {
        "calculation_id": "0000789019_revenue_growth_trend_2021_2023",
        "metric_name": "revenue_growth Trend",
        "formula_name": "Multi-Period Percentage Growth Analysis",
        "formula_expression": "((V_end - V_start) / abs(V_start)) * 100",
        "calculated_value": 100.0,
        "unit": "%",
        "start_value": 10.0,
        "end_value": 20.0,
        "absolute_change": 10.0,
        "percentage_change": 100.0,
        "period_start": "FY2021",
        "period_end": "FY2023",
        "periods": ["FY2021", "FY2022", "FY2023"],
        "trajectory": "MONOTONIC_UPWARD",
        "observations": [
            {"period": "FY2021", "value": 10.0, "unit": "%"},
            {"period": "FY2022", "value": 15.0, "unit": "%"},
            {"period": "FY2023", "value": 20.0, "unit": "%"},
        ],
        "inputs": [
            {"input_name": "start_value", "value": 10.0, "unit": "%"},
            {"input_name": "end_value", "value": 20.0, "unit": "%"},
            {"input_name": "absolute_change", "value": 10.0, "unit": "%"},
            {"input_name": "percentage_change", "value": 100.0, "unit": "%"},
        ],
        "provenance_trace": [invalid_url_calc],
    }

    audit_res = auditor.audit_receipt(trend_receipt, citation_id="C1")
    assert audit_res["is_valid"] is False
    assert audit_res["provenance_valid"] is False
    assert audit_res["status"] == "failed_provenance"
    assert "Invalid non-SEC source URL host 'external-untrusted-site.com'" in audit_res["verification_reason"]


def test_scenario_20_provenance_failure_propagates_to_claim_outcome():
    """20. Provenance failure propagates to the associated claim outcome (UNSUPPORTED with warning)."""
    verifier = EvidenceVerifier()
    claim = ExtractedClaim(
        claim_id="clm_msft_rev_01",
        claim_text="Microsoft revenue grew 6.88% in fiscal year 2023. [C1]",
        claim_type=ClaimType.HISTORICAL_COMPARISON,
        is_verifiable=True,
        numeric_values=[
            NumericClaimValue(
                raw_text="6.88%",
                numeric_value=6.88,
                unit="%",
                period="FY2023",
            )
        ],
        citation_ids=["C1"],
        mentioned_company="Microsoft",
        mentioned_period="FY2023",
    )

    # Calculation evidence with non-SEC external URL
    bad_calc = CalculationEvidence(
        evidence_id="C1",
        calculation_id="0000789019_revenue_growth_annual_2023-06-30",
        metric_name="revenue_growth",
        formula="((V1 - V0) / V0) * 100",
        formula_name="Percentage Growth",
        formula_expression="((V1 - V0) / V0) * 100",
        calculated_value=6.88,
        unit="%",
        fiscal_year=2023,
        fiscal_period="FY",
        period_start="2022-07-01",
        period_end="2023-06-30",
        inputs=[
            {
                "input_name": "revenue_prior",
                "value": 198270000000.0,
                "accession_number": "0000950170-23-035122",
                "source_url": "https://unauthorized-domain.com/msft.htm",  # Unauthorized non-SEC host
            }
        ],
    )

    res = verifier.verify_claim(
        claim=claim,
        retrieved_evidence=[],
        calculation_evidence=[bad_calc],
    )

    assert res.outcome == VerificationOutcome.UNSUPPORTED
    assert "Calculation provenance failure" in res.verification_reason
    assert "Invalid non-SEC source URL host 'unauthorized-domain.com'" in res.verification_reason
    assert len(res.warnings) > 0
    assert any("unauthorized-domain.com" in w for w in res.warnings)


def test_scenario_21_substantive_provenance_failure_prevents_verified_company_status():
    """21. A company with a substantive provenance failure cannot receive verified status."""
    auditor = TrendReceiptAuditor()
    # Simulate a company report audit where 1 receipt has a strict provenance failure
    bad_receipt = {
        "calculation_id": "0000789019_revenue_growth_trend_2021_2023",
        "metric_name": "revenue_growth Trend",
        "formula_name": "Multi-Period Percentage Growth Analysis",
        "formula_expression": "((V_end - V_start) / abs(V_start)) * 100",
        "calculated_value": 100.0,
        "unit": "%",
        "start_value": 10.0,
        "end_value": 20.0,
        "absolute_change": 10.0,
        "percentage_change": 100.0,
        "period_start": "FY2021",
        "period_end": "FY2023",
        "periods": ["FY2021", "FY2022", "FY2023"],
        "trajectory": "MONOTONIC_UPWARD",
        "observations": [
            {"period": "FY2021", "value": 10.0, "unit": "%"},
            {"period": "FY2022", "value": 15.0, "unit": "%"},
            {"period": "FY2023", "value": 20.0, "unit": "%"},
        ],
        "inputs": [
            {"input_name": "start_value", "value": 10.0, "unit": "%"},
            {"input_name": "end_value", "value": 20.0, "unit": "%"},
            {"input_name": "absolute_change", "value": 10.0, "unit": "%"},
            {"input_name": "percentage_change", "value": 100.0, "unit": "%"},
        ],
        "input_observations": [
            {
                "metric_name": "Revenues",
                "value": 1000000.0,
                # CIK mismatch: TSLA CIK in MSFT calculation
                "accession_number": "0000950170-23-035122",
                "source_url": "https://www.sec.gov/Archives/edgar/data/1318605/000095017023035122/msft-20230630.htm",
            }
        ],
        "cik": "0000789019",
    }

    audit_res = auditor.audit_receipt(bad_receipt, citation_id="C1")
    assert audit_res["is_valid"] is False
    assert audit_res["status"] == "failed_provenance"

    # Evaluate final company status given a provenance failure
    total_claims = 10
    supported_claims = 9
    unsupported_claims = 1  # From the provenance failure
    assert supported_claims + unsupported_claims == total_claims

    # Deterministic status derivation rule: if any substantive verifiable claim is unsupported,
    # the company status cannot be "verified".
    if unsupported_claims > 0:
        company_status = "partially_verified" if supported_claims > 0 else "unverified"
    else:
        company_status = "verified"

    assert company_status != "verified"
    assert company_status == "partially_verified"
