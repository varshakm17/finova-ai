"""Session 19 End-to-End Operational Readiness Acceptance Suite.

Exercises Finova AI offline across all seven operational acceptance scenarios:
- Scenario A: Clean startup
- Scenario B: Existing installation & repeated startup
- Scenario C: Successful research workflow (verified report reconciliation & persistence)
- Scenario D: Verification failure (fail-closed downgrade/rejection across API, DB, Markdown, Frontend)
- Scenario E: Dependency failures (DB, vector index, LLM provider, embedding model, backend client)
- Scenario F: Recovery from temporary failures without losing persisted data
- Scenario G: Security, oversized/malformed requests, duplicate request guard, and secret redaction
"""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api import routes as api_routes
from backend.data.storage import Database, DatabaseLockError
from backend.llm.llm_provider import MockLLMProvider
from backend.main import create_application
from backend.orchestration.graph import FinovaOrchestrationEngine
from backend.retrieval.embedding_service import EmbeddingService
from backend.retrieval.vector_store import NumpyVectorStore
from backend.utils.logger import SensitiveDataFilter
from config.settings import Settings
from frontend.backend_client import (
    BackendEndpoints,
    check_backend_health,
    classify_verification_status,
    fetch_diagnostics,
    fetch_report,
    list_reports,
    resolve_backend_endpoints,
    submit_report_request,
)


def _isolated_settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "_env_file": None,
        "APP_ENV": "development",
        "DEBUG": False,
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'finova.db').as_posix()}",
        "LOG_FILE_PATH": str(tmp_path / "logs" / "finova.log"),
        "FILINGS_STORAGE_DIR": str(tmp_path / "filings"),
        "EMBEDDING_INDEX_DIR": str(tmp_path / "indexes"),
        "BM25_INDEX_DIR": str(tmp_path / "indexes" / "bm25"),
        "EMBEDDING_BACKEND": "numpy",
        "LLM_PROVIDER": "mock",
        "SEC_USER_AGENT": "",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _mock_report_engine(db: Database, *, inject_bad_provenance: bool = False):
    """Build a deterministic offline FinovaOrchestrationEngine using controlled fixtures."""
    mock_supervisor = MagicMock()
    mock_supervisor.agent_name = "SupervisorAgent"
    mock_supervisor.execute.return_value = {
        "intent": "report_generation",
        "workflow_type": "financial_research_report",
        "selected_agents": ["research_planner", "research_agent", "financial_analyst_agent", "research_coordinator", "report_agent", "verification_agent"],
        "company_ticker": "MSFT",
    }

    mock_planner = MagicMock()
    mock_planner.agent_name = "ResearchPlanner"
    mock_planner.execute.return_value = {
        "research_plan": {
            "plan_id": "plan_s19",
            "company_name": "Microsoft Corporation",
            "ticker": "MSFT",
            "target_periods": ["FY2023"],
            "tasks": [{"task_id": "t1", "task_type": "metric_calculation"}],
        }
    }

    evidence = [
        {
            "chunk_id": "chk_msft_2023",
            "citation_id": "E1",
            "ticker": "MSFT",
            "company_name": "Microsoft Corporation",
            "form_type": "10-K",
            "filing_date": "2023-07-27",
            "report_date": "2023-06-30",
            "reporting_period": "FY2023",
            "accession_number": "0000950170-23-035122",
            "section_identifier": "ITEM_7",
            "chunk_text": "Total revenue for fiscal year 2023 was $211,915 million.",
            "source_url": "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft.htm",
        }
    ]
    mock_research = MagicMock()
    mock_research.agent_name = "ResearchAgent"
    mock_research.execute.return_value = {
        "retrieved_evidence": evidence,
        "filing_citations": ["E1"],
    }

    src_url = (
        "https://sec.gov.unauthorized-lookalike.com/Archives/edgar/data/789019/000095017023035122/msft.htm"
        if inject_bad_provenance
        else "https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/msft.htm"
    )
    calc_receipt = {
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
        "formula_name": "YoY Revenue Growth",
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
                "source_url": src_url,
                "filing_type": "10-K",
            }
        ],
    }
    mock_analyst = MagicMock()
    mock_analyst.agent_name = "FinancialAnalystAgent"
    mock_analyst.execute.return_value = {"calculation_results": [calc_receipt]}

    mock_coord = MagicMock()
    mock_coord.agent_name = "ResearchCoordinator"
    mock_coord.execute.return_value = {
        "consolidated_findings": {
            "evidence_passages": evidence,
            "calculation_receipts": [calc_receipt],
            "trend_receipts": [],
        }
    }

    report_id = "rep_s19_bad" if inject_bad_provenance else "rep_s19_good"
    narrative = (
        "In FY2023, Microsoft reported total revenues of $211.9 billion [E1]. "
        "Revenue expanded by 6.88% year-over-year [C1]."
    )
    md = (
        "# Autonomous Financial Research Report: Microsoft Corporation (MSFT)\n"
        "**Reporting Period:** FY2023  \n"
        "**Verification Status:** `UNVERIFIED`  \n\n"
        "## Executive Summary\n"
        f"{narrative}\n"
    )
    rep_dict = {
        "report_id": report_id,
        "request_id": "req_placeholder",
        "ticker": "MSFT",
        "company_name": "Microsoft Corporation",
        "reporting_period": "FY2023",
        "title": "Autonomous Financial Research Report: Microsoft Corporation (MSFT)",
        "status": "COMPLETED",
        "verification_status": "UNVERIFIED",
        "markdown_content": md,
        "sections": [
            {
                "section_id": f"{report_id}_sec1",
                "section_key": "executive_summary",
                "title": "Executive Summary",
                "order_index": 1,
                "content_markdown": narrative,
                "evidence_ids": ["E1"],
                "calculation_ids": ["C1"],
                "verification_status": "UNVERIFIED",
            }
        ],
        "references": [
            {
                "reference_id": f"{report_id}_ref1",
                "ref_type": "filing_passage",
                "citation_id": "E1",
                "accession_number": "0000950170-23-035122",
            },
            {
                "reference_id": f"{report_id}_ref2",
                "ref_type": "calculation_receipt",
                "citation_id": "C1",
                "accession_number": calc_receipt["calculation_id"],
            },
        ],
        "metadata": {
            "report_id": report_id,
            "request_id": "req_placeholder",
            "ticker": "MSFT",
            "company_name": "Microsoft Corporation",
            "title": "Autonomous Financial Research Report: Microsoft Corporation (MSFT)",
            "reporting_period": "FY2023",
            "verification_status": "UNVERIFIED",
        },
    }

    def _report_exec(state):
        rd = dict(rep_dict)
        req_id = state.get("request_id", "req_s19")
        rd["request_id"] = req_id
        rd["metadata"] = {**rep_dict["metadata"], "request_id": req_id}
        return {
            "generated_report": rd,
            "report_markdown": rd["markdown_content"],
            "retrieved_evidence": evidence,
            "calculation_results": [calc_receipt],
            "current_step": "report_agent",
        }

    mock_report_agent = MagicMock()
    mock_report_agent.agent_name = "ReportAgent"
    mock_report_agent.execute.side_effect = _report_exec

    return FinovaOrchestrationEngine(
        database=db,
        supervisor_agent=mock_supervisor,
        research_planner=mock_planner,
        research_agent=mock_research,
        financial_analyst_agent=mock_analyst,
        research_coordinator=mock_coord,
        report_agent=mock_report_agent,
    )


def _patch_routes_singletons(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, settings: Settings):
    """Redirect routes module singletons to isolated tmp_path database and indexes."""
    iso_db = Database(settings=settings)
    iso_vstore = NumpyVectorStore(
        dimension=settings.EMBEDDING_DIMENSION,
        index_dir=settings.resolve_path(settings.EMBEDDING_INDEX_DIR),
        model_name=settings.EMBEDDING_MODEL_NAME,
    )
    iso_bm25 = api_routes._bm25_indexing_service
    orig_bm25_idx = iso_bm25.bm25_index
    from backend.retrieval.bm25_search import BM25Index, FinancialTokenizer

    new_bm25_idx = BM25Index(
        index_dir=settings.resolve_path(settings.BM25_INDEX_DIR),
        tokenizer=FinancialTokenizer(version=settings.BM25_TOKENIZER_VERSION),
    )

    mock_idx_svc = MagicMock()
    mock_idx_svc.validate_index_integrity.side_effect = lambda: iso_vstore.validate_index_integrity(
        expected_model_name=settings.EMBEDDING_MODEL_NAME
    )
    mock_idx_svc.get_index_stats.return_value = MagicMock(index_size=0)
    mock_idx_svc.embedding_service = EmbeddingService(settings=settings)

    mock_bm25_svc = MagicMock()
    mock_bm25_svc.bm25_index = new_bm25_idx
    mock_bm25_svc.get_index_stats.return_value = MagicMock(total_chunks=0)

    monkeypatch.setattr(api_routes, "_db", iso_db)
    monkeypatch.setattr(api_routes, "_indexing_service", mock_idx_svc)
    monkeypatch.setattr(api_routes, "_bm25_indexing_service", mock_bm25_svc)
    monkeypatch.setattr(api_routes, "_llm_provider", MockLLMProvider(settings=settings))
    _ = orig_bm25_idx
    return iso_db, iso_vstore, new_bm25_idx


# =============================================================================
# Scenario A & B: Clean Startup & Existing Installation
# =============================================================================


def test_scenario_a_and_b_clean_startup_and_existing_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario A & B: Clean startup -> persist report -> restart -> report remains accessible."""
    settings = _isolated_settings(tmp_path)
    iso_db, _, _ = _patch_routes_singletons(monkeypatch, tmp_path, settings)

    # Scenario A: Clean startup with empty directories
    app1 = create_application(custom_settings=settings)
    with TestClient(app1) as client:
        live = client.get("/api/v1/health/live")
        assert live.status_code == 200
        assert live.json()["status"] == "alive"

        ready = client.get("/api/v1/health/ready")
        assert ready.status_code == 200
        assert ready.json()["ready"] is True
        assert ready.json()["checks"]["vector_index"]["dense_status"] == "empty"

        diag = client.get("/api/v1/diagnostics")
        assert diag.status_code == 200
        djson = diag.json()
        assert djson["configuration"]["valid"] is True
        assert djson["database"]["schema_compatible"] is True
        assert djson["deployment_readiness"]["ready"] is True

        # Frontend URL resolution
        endpoints = resolve_backend_endpoints(settings=settings)
        assert endpoints.health_url.endswith("/api/v1/health")

        # Persist a report
        iso_db.save_research_report(
            {
                "report_id": "rep_s19_persist",
                "request_id": "req_s19_persist",
                "ticker": "MSFT",
                "company_name": "Microsoft Corporation",
                "title": "Persisted MSFT Brief",
                "reporting_period": "FY2023",
                "status": "COMPLETED",
                "verification_status": "verified",
                "markdown_content": "# Persisted MSFT Brief",
            }
        )

    # Scenario B: Restart application against existing DB and directories
    app2 = create_application(custom_settings=settings)
    with TestClient(app2) as client2:
        resp_list = client2.get("/api/v1/reports?ticker=MSFT")
        assert resp_list.status_code == 200
        assert any(r["report_id"] == "rep_s19_persist" for r in resp_list.json())

        resp_get = client2.get("/api/v1/reports/rep_s19_persist")
        assert resp_get.status_code == 200
        assert resp_get.json()["verification_status"] == "verified"


# =============================================================================
# Scenario C & D: Successful Research Workflow & Verification Failure
# =============================================================================


def test_scenario_c_successful_verified_research_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario C: Verified report agrees across API, report model, metadata, Markdown, and SQLite."""
    settings = _isolated_settings(tmp_path)
    iso_db, _, _ = _patch_routes_singletons(monkeypatch, tmp_path, settings)
    engine = _mock_report_engine(iso_db, inject_bad_provenance=False)
    monkeypatch.setattr(api_routes, "get_orchestration_engine", lambda: engine)

    app = create_application(custom_settings=settings)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/reports/generate",
            json={
                "question": "Analyze Microsoft FY2023 revenue performance.",
                "ticker": "MSFT",
                "reporting_period": "FY2023",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"].upper() == "COMPLETED"
        assert body["verification_status"] == "verified"
        assert body["report"]["verification_status"] == "verified"
        assert body["report"]["metadata"]["verification_status"] == "verified"
        assert "**Verification Status:** `VERIFIED`" in body["markdown_content"]

        persisted = client.get(f"/api/v1/reports/{body['report_id']}").json()
        assert persisted["verification_status"] == "verified"

        ver_audit = client.get(f"/api/v1/reports/{body['report_id']}/verification").json()
        assert ver_audit["overall_status"] == "verified"

        # Frontend status classifier agrees
        v_cls = classify_verification_status(body["verification_status"])
        assert v_cls["is_fully_verified"] is True


def test_scenario_d_verification_failure_propagates_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario D: Bad SEC provenance downgrades report across API, DB, Markdown, and Frontend."""
    settings = _isolated_settings(tmp_path)
    iso_db, _, _ = _patch_routes_singletons(monkeypatch, tmp_path, settings)
    engine = _mock_report_engine(iso_db, inject_bad_provenance=True)
    monkeypatch.setattr(api_routes, "get_orchestration_engine", lambda: engine)

    app = create_application(custom_settings=settings)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/reports/generate",
            json={
                "question": "Analyze Microsoft FY2023 revenue performance.",
                "ticker": "MSFT",
                "reporting_period": "FY2023",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"].upper() == "COMPLETED"
        assert body["verification_status"] == "partially_verified"
        assert body["verification_status"] != "verified"
        assert body["report"]["verification_status"] == "partially_verified"
        assert "**Verification Status:** `PARTIALLY_VERIFIED`" in body["markdown_content"]

        persisted = client.get(f"/api/v1/reports/{body['report_id']}").json()
        assert persisted["verification_status"] == "partially_verified"

        # Frontend NEVER classifies partially_verified or unverified as fully verified
        assert classify_verification_status(body["verification_status"])["is_fully_verified"] is False
        assert classify_verification_status("UNVERIFIED")["is_fully_verified"] is False
        assert classify_verification_status("REJECTED")["is_fully_verified"] is False


# =============================================================================
# Scenario E & F: Dependency Failures, Frontend Errors & Recovery
# =============================================================================


def test_scenario_e_dependency_failures_and_frontend_error_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario E: DB, vector index, LLM, embedding model, and frontend failures reported accurately."""
    settings = _isolated_settings(tmp_path)
    iso_db, iso_vstore, _ = _patch_routes_singletons(monkeypatch, tmp_path, settings)

    # 1. LLM unavailable (optional) -> app stays READY_DEGRADED, never crashes startup
    unreachable_llm = MagicMock()
    unreachable_llm.provider_name = "ollama"
    unreachable_llm.model_name = "qwen2.5:3b"
    unreachable_llm.base_url = "http://127.0.0.1:11434"
    unreachable_llm.health_check.return_value = False
    monkeypatch.setattr(api_routes, "_llm_provider", unreachable_llm)

    app = create_application(custom_settings=settings)
    with TestClient(app) as client:
        ready_llm_down = client.get("/api/v1/health/ready")
        assert ready_llm_down.status_code == 200
        assert ready_llm_down.json()["readiness_state"] == "READY_DEGRADED"
        assert ready_llm_down.json()["optional_dependencies"]["llm_provider"]["reachable"] is False

        # 2. Vector index corrupt -> /health/ready returns 503 NOT_READY
        idx_dir = settings.resolve_path(settings.EMBEDDING_INDEX_DIR)
        (idx_dir / "vectors.npy").write_bytes(b"corrupt")
        # missing vector_ids.json -> corrupt
        ready_idx_bad = client.get("/api/v1/health/ready")
        assert ready_idx_bad.status_code == 503
        assert ready_idx_bad.json()["ready"] is False
        assert ready_idx_bad.json()["checks"]["vector_index"]["dense_valid"] is False

        # Clean up corrupt probe so next check tests DB failure cleanly
        (idx_dir / "vectors.npy").unlink()

        # 3. Database unavailable -> /health/ready returns 503 NOT_READY
        monkeypatch.setattr(
            iso_db,
            "check_integrity",
            lambda: {
                "ok": False,
                "integrity": "error",
                "schema_compatible": False,
                "schema_version": 0,
                "tables_count": 0,
                "missing_tables": ["companies"],
                "error": "Database file inaccessible",
            },
        )
        ready_db_down = client.get("/api/v1/health/ready")
        assert ready_db_down.status_code == 503
        assert ready_db_down.json()["ready"] is False

    # 4. Embedding model unavailable -> raises clear RuntimeError on load
    emb = EmbeddingService(settings=settings, model_name="nonexistent/model-offline-test")
    with patch("sentence_transformers.SentenceTransformer", side_effect=OSError("Offline cache miss")):
        with pytest.raises(RuntimeError, match="Failed to load sentence embedding model"):
            emb.encode_texts(["test passage"])

    # 5. Frontend handles backend unavailable, timeout, and incomplete report payloads
    endpoints = BackendEndpoints(
        base_url="http://127.0.0.1:59999",
        api_v1_url="http://127.0.0.1:59999/api/v1",
        health_url="http://127.0.0.1:59999/api/v1/health",
        root_health_url="http://127.0.0.1:59999/health",
        configured_from="test",
    )
    with patch.object(httpx.Client, "get", side_effect=httpx.ConnectError("refused")):
        online, _, err = check_backend_health(endpoints)
        assert online is False
        assert "Connection refused" in (err or "")
        ok_d, _, err_d = fetch_diagnostics(endpoints)
        assert ok_d is False
        assert "unavailable" in (err_d or "").lower()
        ok_l, _, err_l = list_reports(endpoints)
        assert ok_l is False
        assert "unavailable" in (err_l or "").lower()
        ok_f, _, err_f = fetch_report(endpoints, "rep_1")
        assert ok_f is False
        assert "unavailable" in (err_f or "").lower()

    with patch.object(httpx.Client, "post", side_effect=httpx.ReadTimeout("timed out")):
        ok_r, _, err_r = submit_report_request(endpoints, {"question": "Test question"}, timeout=5.0)
        assert ok_r is False
        assert "timed out" in (err_r or "").lower()

    # Empty / incomplete report response from backend
    mock_incomplete = MagicMock(spec=httpx.Response)
    mock_incomplete.status_code = 200
    mock_incomplete.json.return_value = {"report_id": "rep_empty", "markdown_content": "", "report": {}}
    with patch.object(httpx.Client, "post", return_value=mock_incomplete):
        ok_inc, _, err_inc = submit_report_request(endpoints, {"question": "Test question"})
        assert ok_inc is False
        assert "incomplete" in (err_inc or "").lower()


def test_scenario_f_recovery_after_temporary_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario F: Recover from temporary DB lock, restart app, keep reports, accept new work."""
    settings = _isolated_settings(tmp_path)
    iso_db, _, _ = _patch_routes_singletons(monkeypatch, tmp_path, settings)

    iso_db.save_research_report(
        {
            "report_id": "rep_before_outage",
            "request_id": "req_before_outage",
            "ticker": "NVDA",
            "company_name": "NVIDIA Corporation",
            "title": "Pre-Outage Report",
            "status": "COMPLETED",
            "verification_status": "verified",
            "markdown_content": "# Pre-Outage Report",
        }
    )

    app = create_application(custom_settings=settings)
    with TestClient(app) as client:
        # Simulate transient DatabaseLockError on report generation -> sanitized 503
        broken_engine = MagicMock()
        broken_engine.run_report.side_effect = DatabaseLockError("database is locked")
        monkeypatch.setattr(api_routes, "get_orchestration_engine", lambda: broken_engine)

        r_fail = client.post(
            "/api/v1/reports/generate",
            json={"question": "Analyze NVIDIA FY2024.", "ticker": "NVDA"},
        )
        assert r_fail.status_code == 503
        assert "locked" in r_fail.json()["message"].lower()

        # Recover: restore working engine and verify readiness + old report + new report
        good_engine = _mock_report_engine(iso_db, inject_bad_provenance=False)
        monkeypatch.setattr(api_routes, "get_orchestration_engine", lambda: good_engine)

        assert client.get("/api/v1/health/ready").status_code == 200
        assert client.get("/api/v1/reports/rep_before_outage").status_code == 200

        r_ok = client.post(
            "/api/v1/reports/generate",
            json={"question": "Analyze Microsoft FY2023.", "ticker": "MSFT"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["verification_status"] == "verified"


# =============================================================================
# Scenario G: Security, Malformed/Oversized Requests & Error Sanitization
# =============================================================================


def test_scenario_g_security_sanitized_errors_and_duplicate_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario G: Malformed, oversized, internal-exception sanitization, duplicate guard, and log redaction."""
    settings = _isolated_settings(tmp_path, MAX_REQUEST_BODY_BYTES=2048)
    _patch_routes_singletons(monkeypatch, tmp_path, settings)

    # 1. Log redaction filter scrubs secrets, keys, emails, and bearer tokens
    filt = SensitiveDataFilter()
    rec = logging.LogRecord(
        "finova.test",
        logging.ERROR,
        __file__,
        1,
        "Auth Bearer supersecrettoken1234567890 api_key=my_secret_value_12345 user@corp.org",
        (),
        None,
    )
    filt.filter(rec)
    assert "supersecrettoken1234567890" not in rec.msg
    assert "my_secret_value_12345" not in rec.msg
    assert "user@corp.org" not in rec.msg

    app = create_application(custom_settings=settings)
    with TestClient(app) as client:
        # 2. Malformed JSON -> 422 sanitized JSON
        r_bad_json = client.post(
            "/api/v1/reports/generate",
            content=b"{malformed-json",
            headers={"Content-Type": "application/json"},
        )
        assert r_bad_json.status_code == 422

        # 3. Oversized request -> 413 Payload Too Large
        big_payload = {"question": "A" * 3000, "ticker": "AAPL"}
        r_big = client.post("/api/v1/reports/generate", json=big_payload)
        assert r_big.status_code == 413

        # 4. Internal exception never leaks secret/path details to HTTP 500 client
        leaky_engine = MagicMock()
        leaky_engine.run_report.side_effect = RuntimeError(
            "secret_db_path=C:\\Users\\admin\\secrets.db token=abcdef1234567890"
        )
        monkeypatch.setattr(api_routes, "get_orchestration_engine", lambda: leaky_engine)

        r_err = client.post(
            "/api/v1/reports/generate",
            json={"question": "Check error sanitization.", "ticker": "MSFT"},
        )
        assert r_err.status_code == 500
        err_body = r_err.text
        assert "secrets.db" not in err_body
        assert "abcdef1234567890" not in err_body

        # 5. Duplicate concurrent report request returns 409 Conflict
        import hashlib

        fp = hashlib.sha256(
            "check duplicate request|MSFT||markdown".encode("utf-8")
        ).hexdigest()[:16]
        with api_routes._active_report_requests_lock:
            api_routes._active_report_requests.add(fp)
        try:
            r_dup = client.post(
                "/api/v1/reports/generate",
                json={"question": "Check duplicate request", "ticker": "MSFT"},
            )
            assert r_dup.status_code == 409
        finally:
            with api_routes._active_report_requests_lock:
                api_routes._active_report_requests.discard(fp)

        # 6. /diagnostics never leaks .env contents or sensitive keys
        diag_text = client.get("/api/v1/diagnostics").text.lower()
        for forbidden in ("password", "api_key", "secret_key", "bearer "):
            assert forbidden not in diag_text
