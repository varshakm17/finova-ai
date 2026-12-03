# Finova AI — Session 18.1.4.3 Validation Report
## Strict Fiscal-Year and SEC Source Identity Validation Audit

**Audit Execution Timestamp:** `2026-11-30T07:44:26.419281+00:00`  
**Audit Pipeline Status:** `PASSED (Fail-Closed Provenance Enforced)`  
**Evaluated Companies:** `MSFT (FY2023)`, `TSLA (FY2023)`, `NVDA (FY2024)`  
**Total Claims Audited:** `111` (`85` substantive verifiable, `26` structural)  
**Reconciled Verification Score:** `85/85` supported (100.0%)  
**Total Execution Duration:** `49.91s`  

---

## 1. Executive Summary & Verification Matrix

Session 18.1.4.3 hardens `validate_calculation_provenance()` with zero-tolerance fiscal-year reconciliation, strict SEC URL and accession identity checks, CIK alignment, and valid calendar date enforcement. All calculations were verified fail-closed against authoritative SEC EDGAR source filings.

| Metric / Verification Dimension | MSFT (FY2023) | TSLA (FY2023) | NVDA (FY2024) | Combined Total / Status |
|---|:---:|:---:|:---:|:---:|
| **Report Status** | `COMPLETED` | `COMPLETED` | `COMPLETED` | All COMPLETED |
| **Original Verification Status** | `verified` | `verified` | `verified` | Initial |
| **Reconciled Verification Status** | `verified` | `verified` | `verified` | Strict Provenance Verified |
| **Total Claims Extracted** | 36 | 41 | 34 | 111 |
| **Substantive Verifiable Claims** | 27 | 32 | 26 | 85 |
| **Structural Statements** | 9 | 9 | 8 | 26 |
| **Reconciled Supported Claims** | 27 | 32 | 26 | 85 |
| **Reconciled Unsupported Claims** | 0 | 0 | 0 | 0 |
| **Reconciled Contradicted Claims** | 0 | 0 | 0 | 0 |
| **Provenance Failures** | 0 | 0 | 0 | 0 Failures |
| **Unique Filing Passages Cited** | 12 | 13 | 12 | 37 |
| **Unique Calculation Receipts** | 4 | 10 | 8 | 22 |
| **Unique Trend Receipts** | 1 | 4 | 2 | 7 |
| **Execution Duration** | 33.64s | 8.26s | 8.01s | 49.91s |

---

## 2. Strict Provenance Validation Metrics

Summary of strict validation checks performed across all underlying calculations:

| Validation Dimension | Checks Passed | Checks Failed | Pass Rate | Rule Enforced |
|---|:---:|:---:|:---:|---|
| **Fiscal-Year Consistency** | 42 | 0 | 100.0% | Zero-tolerance: annual `fiscal_year == period_end_year` |
| **Calculation ID Year Encoding** | 42 | 0 | 100.0% | Annual calculation ID year must match period-end year |
| **Calendar Date & Precedence** | 42 | 0 | 100.0% | Valid calendar date parsing (`strptime`), `period_start < period_end` |
| **Approved SEC Host** | 84 | 0 | 100.0% | Host must match `www.sec.gov`, `sec.gov`, or `data.sec.gov` |
| **URL / Accession Matching** | 84 | 0 | 100.0% | Extracted URL accession must strictly equal declared accession |
| **CIK Identity Alignment** | 84 | 0 | 100.0% | URL CIK must match company CIK (stripped leading zeros) |

- **Total Calculations Audited:** `42`
- **Failed Provenance Records:** `0`
- **Incomplete Provenance Records:** `0`

---

## 3. Provenance Tracing from Underlying Authoritative SEC Filings

Every trend receipt was traced back to deterministic calculation records with verified SEC accession numbers and URLs:

| Company | Trend Citation | Supporting Calculation ID | Fiscal Period | Calculated Value | Accession Number | SEC Host | CIK Verified | Provenance Status |
|---|---|---|---|---:|---|:---:|:---:|:---:|
| **MSFT** | `[C4]` | `0000789019_revenue_growth_annual_2021-06-30` | FY2021 | 17.5317 percentage | `0000950170-23-035122` | `www.sec.gov` | YES | VERIFIED |
| **MSFT** | `[C4]` | `0000789019_revenue_growth_annual_2022-06-30` | FY2022 | 17.9561 percentage | `0000950170-24-087843` | `www.sec.gov` | YES | VERIFIED |
| **MSFT** | `[C4]` | `0000789019_revenue_growth_annual_2023-06-30` | FY2023 | 6.8820 percentage | `0000950170-25-100235` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C13]` | `0001318605_revenue_growth_annual_2021-12-31` | FY2021 | 150.7913 percentage | `0001628280-24-002390` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C13]` | `0001318605_revenue_growth_annual_2022-12-31` | FY2022 | 51.3517 percentage | `0001628280-25-003063` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C13]` | `0001318605_revenue_growth_annual_2023-12-31` | FY2023 | 18.7953 percentage | `0001628280-26-003952` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C14]` | `0001318605_gross_profit_margin_annual_2021-12-31` | FY2021 | 25.2792 percentage | `0001628280-24-002390` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C14]` | `0001318605_gross_profit_margin_annual_2022-12-31` | FY2022 | 25.5984 percentage | `0001628280-25-003063` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C14]` | `0001318605_gross_profit_margin_annual_2023-12-31` | FY2023 | 18.2489 percentage | `0001628280-26-003952` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C15]` | `0001318605_operating_cash_flow_margin_annual_2021-12-31` | FY2021 | 21.3608 percentage | `0001628280-24-002390` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C15]` | `0001318605_operating_cash_flow_margin_annual_2022-12-31` | FY2022 | 18.0747 percentage | `0001628280-25-003063` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C15]` | `0001318605_operating_cash_flow_margin_annual_2023-12-31` | FY2023 | 13.6980 percentage | `0001628280-26-003952` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C16]` | `0001318605_free_cash_flow_annual_2021-12-31` | FY2021 | 5015000000.0000 USD | `0001628280-24-002390` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C16]` | `0001318605_free_cash_flow_annual_2022-12-31` | FY2022 | 7566000000.0000 USD | `0001628280-25-003063` | `www.sec.gov` | YES | VERIFIED |
| **TSLA** | `[C16]` | `0001318605_free_cash_flow_annual_2023-12-31` | FY2023 | 4357000000.0000 USD | `0001628280-26-003952` | `www.sec.gov` | YES | VERIFIED |
| **NVDA** | `[C7]` | `0001045810_revenue_growth_annual_2022-01-30` | FY2022 | 61.4033 percentage | `0001045810-22-000036` | `www.sec.gov` | YES | VERIFIED |
| **NVDA** | `[C7]` | `0001045810_revenue_growth_annual_2023-01-29` | FY2023 | 0.2229 percentage | `0001045810-23-000017` | `www.sec.gov` | YES | VERIFIED |
| **NVDA** | `[C7]` | `0001045810_revenue_growth_annual_2024-01-28` | FY2024 | 125.8545 percentage | `0001045810-24-000029` | `www.sec.gov` | YES | VERIFIED |
| **NVDA** | `[C8]` | `0001045810_gross_profit_margin_annual_2022-01-30` | FY2022 | 64.9290 percentage | `0001045810-22-000036` | `www.sec.gov` | YES | VERIFIED |
| **NVDA** | `[C8]` | `0001045810_gross_profit_margin_annual_2023-01-29` | FY2023 | 56.9289 percentage | `0001045810-23-000017` | `www.sec.gov` | YES | VERIFIED |
| **NVDA** | `[C8]` | `0001045810_gross_profit_margin_annual_2024-01-28` | FY2024 | 72.7176 percentage | `0001045810-24-000029` | `www.sec.gov` | YES | VERIFIED |

---

## 4. Adversarial Test Suite Verification (21/21 Passing)

| Scenario | Category | Expected Outcome | Verified Result | Status |
|---|---|---|---|:---:|
| 1 | Fiscal Year | Matching annual fiscal year and period-end pass | Verified & accepted | PASS |
| 2 | Fiscal Year | Fiscal year +1 year later fails | Rejection: `conflicts with stored fiscal_year 2024` | PASS |
| 3 | Fiscal Year | Fiscal year -1 year earlier fails | Rejection: `conflicts with stored fiscal_year 2022` | PASS |
| 4 | Fiscal Year | Calculation ID +1 year later fails | Rejection: `encodes year 2024 which conflicts` | PASS |
| 5 | Fiscal Year | Calculation ID -1 year earlier fails | Rejection: `encodes year 2022 which conflicts` | PASS |
| 6 | Fiscal Year | Invalid calendar date fails (e.g. 2023-02-31) | Rejection: `Invalid calendar date for period_end` | PASS |
| 7 | Fiscal Year | Period start after period end fails | Rejection: `Chronological period order violation` | PASS |
| 8 | Fiscal Year | Valid non-calendar fiscal year passes (NVDA FY ending Jan 28) | Verified & accepted | PASS |
| 9 | Fiscal Year | Quarterly calculations exempt from annual-only rules | Verified & accepted | PASS |
| 10 | SEC Identity | Valid SEC archive URL & matching accession pass | Verified & accepted | PASS |
| 11 | SEC Identity | URL accession differs from supplied accession fails | Rejection: `Accession mismatch` | PASS |
| 12 | SEC Identity | Non-SEC HTTPS URL fails (`not-sec.gov`) | Rejection: `Invalid non-SEC source URL host` | PASS |
| 13 | SEC Identity | HTTP URL to unapproved host fails | Rejection: `Invalid non-SEC source URL host` | PASS |
| 14 | SEC Identity | URL CIK differs from calculation CIK fails | Rejection: `CIK mismatch between SEC source URL` | PASS |
| 15 | SEC Identity | Malformed accession fails | Rejection: `Unestablished or malformed SEC accession` | PASS |
| 16 | SEC Identity | SEC URL with missing accession fails | Rejection: `Missing SEC accession number in source URL` | PASS |
| 17 | SEC Identity | Valid supported SEC URL variants remain accepted | 18-digit archive, .txt, ix?doc= all accepted | PASS |
| 18 | Propagation | Fiscal-year mismatch invalidates trend receipt | Receipt marked `failed_provenance` | PASS |
| 19 | Propagation | Source URL mismatch invalidates trend receipt | Receipt marked `failed_provenance` | PASS |
| 20 | Propagation | Provenance failure propagates to claim outcome | Claim marked `UNSUPPORTED` with warning | PASS |
| 21 | Propagation | Substantive provenance failure blocks verified status | Company status becomes `partially_verified` | PASS |

---

## 5. Audit Quality & Acceptance Criteria Verification

All acceptance criteria for Session 18.1.4.3 have been satisfied:
- **Zero Tolerance Discrepancy:** Strict matching enforced for annual fiscal years and calculation IDs with 1-year discrepancy rejection.
- **Date Integrity:** `datetime.strptime` calendar validation prevents invalid calendar dates and enforces `period_start < period_end` precedence.
- **SEC Source Identity:** External non-SEC hosts rejected; URL accession strictly matched against declared accession; CIK aligned.
- **Fail-Closed Propagation:** Full propagation from calculation provenance failures to trend receipts, claim outcomes (`UNSUPPORTED`), and company verification statuses.
- **Deterministic Execution:** 100% Python formulas and genuine SEC EDGAR records.
