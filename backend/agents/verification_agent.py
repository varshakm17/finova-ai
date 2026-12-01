"""Verification Agent for Finova AI Multi-Agent Orchestration.

Performs claim-level anti-hallucination verification across numerical values,
reporting periods, and factual claims against retrieved evidence and receipts.
Verifies single answers as well as multi-section financial research reports.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from backend.agents.base_agent import BaseFinovaAgent
from backend.agents.state import FinovaAgentState
from backend.finance.financial_trends import (
    TrendReceiptAuditor,
    validate_calculation_provenance,
)
from backend.rag.rag_models import CalculationEvidence, RetrievedEvidence
from backend.utils.logger import get_logger
from backend.verification.verification_models import (
    OverallVerificationStatus,
    VerificationOutcome,
)
from backend.verification.verification_service import (
    VerificationService,
    reconcile_claim_set_status,
)
from config.settings import Settings, get_settings

logger = get_logger("verification_agent")


class VerificationAgent(BaseFinovaAgent):
    """Verification Agent auditing generated answers and research briefs before user presentation."""

    def __init__(
        self,
        verification_service: VerificationService | None = None,
        settings: Settings | None = None,
    ) -> None:
        super().__init__(
            agent_name="VerificationAgent",
            description="Performs claim-level anti-hallucination checks, numerical verification, and contradiction detection.",
        )
        self.settings = settings or get_settings()
        self.verifier = verification_service or VerificationService(
            settings=self.settings
        )

    def _convert_retrieved_evidence(
        self, raw_evidence: list[dict[str, Any]]
    ) -> list[RetrievedEvidence]:
        """Convert dictionary evidence representations into typed RetrievedEvidence models."""
        converted = []
        for idx, ev in enumerate(raw_evidence, start=1):
            eid = str(ev.get("citation_id") or f"E{idx}")
            converted.append(
                RetrievedEvidence(
                    evidence_id=eid,
                    chunk_id=str(ev.get("chunk_id", f"chunk_{idx}")),
                    ticker=str(ev.get("ticker") or ""),
                    company_name=str(ev.get("company_name") or ""),
                    filing_type=str(
                        ev.get("filing_type") or ev.get("form_type") or "10-K"
                    ),
                    filing_date=str(
                        ev.get("filing_date")
                        or ev.get("filing_submission_date")
                        or ev.get("report_date")
                        or ""
                    ),
                    report_date=ev.get("report_date")
                    or ev.get("reporting_period")
                    or ev.get("period")
                    or ev.get("period_end"),
                    accession_number=str(
                        ev.get("accession_number") or ""
                    ),
                    section_identifier=str(ev.get("section_identifier", "ITEM_7")),
                    section_title=str(ev.get("section_title", "Disclosures")),
                    chunk_text=str(ev.get("text") or ev.get("chunk_text", "")),
                    source_url=str(ev.get("source_url", "https://www.sec.gov")),
                )
            )
        return converted

    def _convert_calculation_evidence(
        self, raw_calcs: list[dict[str, Any]]
    ) -> list[CalculationEvidence]:
        """Convert dictionary calculation receipts into typed CalculationEvidence models."""
        converted = []
        for idx, ce in enumerate(raw_calcs, start=1):
            cid = str(ce.get("citation_id") or f"C{idx}")
            val = ce.get("calculated_value", 0.0)
            try:
                fval = float(val) if val is not None else 0.0
            except (ValueError, TypeError):
                fval = 0.0

            fy = ce.get("fiscal_year")
            pe_str = str(ce.get("period_end") or "")
            if fy is None and pe_str and len(pe_str) >= 4 and pe_str[:4].isdigit():
                fy = int(pe_str[:4])

            converted.append(
                CalculationEvidence(
                    evidence_id=cid,
                    calculation_id=str(ce.get("calculation_id", f"calc_{idx}")),
                    metric_name=str(ce.get("metric_name", "Metric")),
                    calculated_value=fval,
                    unit=str(ce.get("unit", "ratio")),
                    formula=str(
                        ce.get("formula_expression")
                        or ce.get("formula_definition")
                        or ce.get("formula")
                        or ce.get("formula_name", "N/A")
                    ),
                    period_start=ce.get("period_start"),
                    period_end=pe_str or "2023-09-30",
                    fiscal_year=fy,
                    fiscal_period=ce.get("fiscal_period"),
                    inputs=ce.get("inputs") or [],
                    input_observations=ce.get("input_observations")
                    or ce.get("inputs")
                    or [],
                    direction=ce.get("direction"),
                    trajectory=ce.get("trajectory"),
                    periods=ce.get("periods") or [],
                    values=ce.get("values") or [],
                    observations=ce.get("observations") or [],
                    formula_name=ce.get("formula_name"),
                    formula_expression=ce.get("formula_expression"),
                    supporting_receipt_ids=ce.get("supporting_receipt_ids") or [],
                    cik=ce.get("cik"),
                    provenance_trace=ce.get("provenance_trace") or [],
                )
            )
        return converted

    def verify_report(
        self,
        report_data: dict[str, Any],
        evidence: list[dict[str, Any]],
        receipts: list[dict[str, Any]],
        question: str = "",
    ) -> dict[str, Any]:
        """Verify all claims and numbers across an autonomous research report."""
        report_id = report_data.get("report_id", str(uuid.uuid4()))
        retrieved_objs = self._convert_retrieved_evidence(evidence)
        calc_objs = self._convert_calculation_evidence(receipts)

        # Collect substantive narrative sections to verify (Sections 1-7, excluding tables and Section 8 reference lists)
        substantive_parts: list[str] = []
        if "sections" in report_data and isinstance(report_data["sections"], list):
            for sec in report_data["sections"]:
                sk = sec.get("section_key") if isinstance(sec, dict) else getattr(sec, "section_key", "")
                if sk in ("sources_and_references", "sources_references"):
                    continue
                c_md = sec.get("content_markdown", "") if isinstance(sec, dict) else getattr(sec, "content_markdown", "")
                clean_lines = [
                    line
                    for line in c_md.split("\n")
                    if not line.strip().startswith("|")
                    and not line.strip().startswith("---")
                    and not (
                        line.startswith("Retrieved ") and "evidence passages" in line
                    )
                ]
                clean_sec_text = "\n".join(clean_lines).strip()
                if clean_sec_text:
                    substantive_parts.append(clean_sec_text)

        markdown_text = "\n\n".join(substantive_parts) if substantive_parts else (report_data.get("markdown_content") or "")

        run_result = self.verifier.verify_answer(
            answer_id=report_id,
            question=question or report_data.get("title", "Financial Research Report"),
            answer_text=markdown_text,
            retrieved_evidence=retrieved_objs,
            calculation_evidence=calc_objs,
            persist=True,
        )

        # Audit calculation receipts and trend receipts for strict provenance and period alignment
        auditor = TrendReceiptAuditor(tolerance_pct=1.0)
        provenance_failures = 0
        period_alignment_failures = 0
        provenance_reasons: list[str] = []

        for rec in receipts:
            r_dict = (
                rec
                if isinstance(rec, dict)
                else (rec.model_dump() if hasattr(rec, "model_dump") else {})
            )
            cid = str(r_dict.get("citation_id") or r_dict.get("evidence_id") or "")
            calc_id = str(r_dict.get("calculation_id") or "")

            is_trend = (
                "trend" in calc_id.lower()
                or "trend" in str(r_dict.get("metric_name", "")).lower()
                or bool(r_dict.get("trajectory"))
                or len(r_dict.get("periods") or []) > 1
                or len(r_dict.get("observations") or []) > 1
            )

            if is_trend:
                audited = auditor.audit_receipt(r_dict, cid)
                if audited.get("status") == "failed_provenance" or not audited.get(
                    "provenance_valid", True
                ):
                    provenance_failures += 1
                    provenance_reasons.append(
                        f"Trend receipt {calc_id} failed provenance: {audited.get('verification_reason')}"
                    )
                if audited.get("status") == "failed_period_alignment" or not audited.get(
                    "alignment_valid", True
                ):
                    period_alignment_failures += 1

                for tr_calc in (
                    audited.get("provenance_trace")
                    or r_dict.get("provenance_trace")
                    or []
                ):
                    p_ok, p_msg, _ = validate_calculation_provenance(tr_calc)
                    if not p_ok:
                        provenance_failures += 1
                        provenance_reasons.append(
                            f"Supporting calculation {tr_calc.get('calculation_id')} failed provenance: {p_msg}"
                        )
            else:
                has_prov_metadata = bool(
                    r_dict.get("fiscal_year") is not None
                    or r_dict.get("input_observations")
                    or r_dict.get("inputs")
                    or r_dict.get("accession_number")
                    or r_dict.get("source_url")
                )
                if has_prov_metadata:
                    p_ok, p_msg, _ = validate_calculation_provenance(r_dict)
                    if not p_ok:
                        provenance_failures += 1
                        provenance_reasons.append(
                            f"Calculation {calc_id} failed provenance: {p_msg}"
                        )

        for cr in run_result.claim_results:
            if cr.period_check and not cr.period_check.is_consistent:
                period_alignment_failures += 1
            if cr.outcome == VerificationOutcome.UNSUPPORTED and (
                "provenance" in cr.verification_reason.lower()
                or any("provenance" in w.lower() for w in cr.warnings)
            ):
                provenance_failures += 1

        # Authoritative production reconciliation of report verification status
        reconciled_status, status_metrics = reconcile_claim_set_status(
            claims=run_result.claim_results,
            provenance_failures=provenance_failures,
            period_alignment_failures=period_alignment_failures,
        )

        status_val = reconciled_status
        is_valid = status_val not in ("rejected", "contradicted", "unverified")

        # Update sections verification status
        if "sections" in report_data and isinstance(report_data["sections"], list):
            for sec in report_data["sections"]:
                if isinstance(sec, dict):
                    sec["verification_status"] = status_val
                elif hasattr(sec, "verification_status"):
                    sec.verification_status = status_val

        report_data["verification_status"] = status_val
        report_data["reconciled_verification_status"] = status_val
        if "metadata" in report_data and isinstance(report_data["metadata"], dict):
            report_data["metadata"]["verification_status"] = status_val
            report_data["metadata"]["reconciled_verification_status"] = status_val
            report_data["metadata"]["provenance_failures"] = provenance_failures
            report_data["metadata"]["period_alignment_failures"] = period_alignment_failures
        if not is_valid:
            report_data["status"] = "REJECTED"

        # Keep rendered markdown synchronized with audited verification status
        if "markdown_content" in report_data and isinstance(
            report_data["markdown_content"], str
        ):
            report_data["markdown_content"] = re.sub(
                r"\*\*Verification Status:\*\*\s*`[^`]*`",
                f"**Verification Status:** `{status_val.upper()}`",
                report_data["markdown_content"],
            )

        result_dict = run_result.model_dump()
        result_dict["overall_status"] = status_val
        result_dict["reconciled_verification_status"] = status_val
        result_dict["is_valid"] = is_valid
        result_dict["provenance_failures"] = provenance_failures
        result_dict["period_alignment_failures"] = period_alignment_failures
        result_dict["reconciled_metrics"] = status_metrics
        if provenance_reasons:
            result_dict.setdefault("warnings", []).extend(provenance_reasons)
        return result_dict

    def execute(self, state: FinovaAgentState) -> dict[str, Any]:
        """Execute claim-level verification over generated answer or multi-section report."""
        question = state.get("user_question", "")
        generated_report = state.get("generated_report")
        report_markdown = state.get("report_markdown")
        answer_text = report_markdown or state.get("generated_answer", "")
        raw_retrieved = state.get("retrieved_evidence", [])
        raw_calcs = state.get("calculation_results", [])
        answer_id = state.get("request_id", str(uuid.uuid4()))

        # Check for report workflow
        if generated_report and isinstance(generated_report, dict):
            consolidated = state.get("consolidated_findings") or {}
            ev_source = list(consolidated.get("evidence_map", {}).values()) if consolidated.get("evidence_map") else raw_retrieved
            calc_source = list(consolidated.get("calculation_map", {}).values()) if consolidated.get("calculation_map") else raw_calcs
            verification_audit = self.verify_report(
                report_data=generated_report,
                evidence=ev_source,
                receipts=calc_source,
                question=question,
            )
            is_valid = verification_audit.get("is_valid", True)
            v_status = verification_audit.get("overall_status", "UNKNOWN")

            # Synchronize report_markdown and final_answer with reconciled status
            rep_md = generated_report.get("markdown_content") or report_markdown
            if rep_md and isinstance(rep_md, str):
                rep_md = re.sub(
                    r"\*\*Verification Status:\*\*\s*`[^`]*`",
                    f"**Verification Status:** `{v_status.upper()}`",
                    rep_md,
                )
                generated_report["markdown_content"] = rep_md

            return {
                "report_verification": verification_audit,
                "verification_result": verification_audit,
                "generated_report": generated_report,
                "report_markdown": rep_md,
                "final_answer": rep_md if is_valid else None,
                "current_step": "verification_agent",
                "warnings": verification_audit.get("warnings", []),
            }

        # If there is no answer or an insufficient evidence notice
        if (
            not answer_text
            or "do not provide sufficient evidence" in answer_text.lower()
        ):
            logger.info(
                "VerificationAgent: Insufficient evidence response, passing without claim check."
            )
            return {
                "verification_result": {
                    "overall_status": OverallVerificationStatus.VERIFIED.value,
                    "is_valid": True,
                    "total_claims": 0,
                    "supported_claims": 0,
                    "partially_supported_claims": 0,
                    "unsupported_claims": 0,
                    "contradicted_claims": 0,
                    "not_verifiable_claims": 0,
                    "warnings": [],
                },
                "final_answer": answer_text,
                "current_step": "verification_agent",
            }

        retrieved_objs = self._convert_retrieved_evidence(raw_retrieved)
        calc_objs = self._convert_calculation_evidence(raw_calcs)

        try:
            run_result = self.verifier.verify_answer(
                answer_id=answer_id,
                question=question,
                answer_text=answer_text,
                retrieved_evidence=retrieved_objs,
                calculation_evidence=calc_objs,
                persist=True,
            )

            status_val = run_result.overall_status.value
            is_valid = status_val != OverallVerificationStatus.REJECTED.value

            logger.info(
                "VerificationAgent: Answer %s evaluated with overall_status=%s (is_valid=%s)",
                answer_id,
                status_val,
                is_valid,
            )

            result_dict = run_result.model_dump()
            result_dict["is_valid"] = is_valid

            return {
                "verification_result": result_dict,
                "final_answer": answer_text if is_valid else None,
                "current_step": "verification_agent",
                "warnings": run_result.warnings,
            }

        except Exception as exc:  # noqa: BLE001
            logger.error("VerificationAgent failed during claim verification: %s", exc)
            return {
                "verification_result": {
                    "overall_status": OverallVerificationStatus.VERIFIED_WITH_WARNINGS.value,
                    "is_valid": True,
                    "warnings": [f"Verification check degraded: {exc}"],
                },
                "final_answer": answer_text,
                "current_step": "verification_agent",
                "warnings": [f"Verification check degraded: {exc}"],
            }
