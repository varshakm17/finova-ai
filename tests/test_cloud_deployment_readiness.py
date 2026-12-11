"""Cloud Deployment Readiness & Security Tests (Phase B)."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.api import routes as routes_mod
from backend.llm import DisabledLLMProvider, get_llm_provider
from backend.main import create_application
from config.settings import Settings, validate_startup_configuration
from frontend.backend_client import (
    BackendEndpoints,
    is_remote_backend,
    resolve_backend_endpoints,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _cloud_settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "_env_file": None,
        "APP_ENV": "production",
        "DEBUG": False,
        "DOCS_ENABLED": True,
        "LLM_PROVIDER": "disabled",
        "RERANKER_ENABLED": False,
        "EMBEDDING_BACKEND": "numpy",
        "MAX_CONCURRENT_HEAVY_JOBS": 1,
        "RATE_LIMIT_ENABLED": True,
        "RATE_LIMIT_REQUESTS_PER_MINUTE": 60,
        "CORS_ORIGINS": ["https://finova-ai.streamlit.app"],
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'cloud.db').as_posix()}",
        "LOG_FILE_PATH": str(tmp_path / "logs" / "cloud.log"),
        "FILINGS_STORAGE_DIR": str(tmp_path / "filings"),
        "EMBEDDING_INDEX_DIR": str(tmp_path / "indexes"),
        "BM25_INDEX_DIR": str(tmp_path / "indexes" / "bm25"),
        "SEC_USER_AGENT": "",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_disabled_llm_provider_never_fabricates_output(tmp_path: Path) -> None:
    cfg = _cloud_settings(tmp_path)
    provider = get_llm_provider(settings=cfg)

    assert isinstance(provider, DisabledLLMProvider)
    assert provider.provider_name == "disabled"
    assert provider.model_name == "disabled"
    assert provider.health_check() is False
    info = provider.get_model_info()
    assert info["available"] is False

    with pytest.raises(RuntimeError, match="LLM_PROVIDER=disabled"):
        provider.generate("What was MSFT revenue?")

    audit = validate_startup_configuration(cfg, strict_production=True)
    assert audit["valid"] is True
    assert any("LLM_PROVIDER=disabled" in w for w in audit["warnings"])


def test_cloud_production_readiness_redacts_paths_and_reports_disabled_llm(
    tmp_path: Path,
) -> None:
    cfg = _cloud_settings(tmp_path, SEC_USER_AGENT="FinovaAI/1.0 ops@finova-research.org")
    app = create_application(cfg)

    disabled = get_llm_provider(settings=cfg)
    with patch.object(routes_mod, "_llm_provider", disabled):
        with TestClient(app) as client:
            live = client.get("/health/live")
            ready = client.get("/api/v1/health/ready")
            diag = client.get("/api/v1/diagnostics")
            docs = client.get("/docs")

            assert live.status_code == 200
            assert live.json()["status"] == "alive"

            assert ready.status_code == 200
            rjson = ready.json()
            assert rjson["ready"] is True
            assert rjson["readiness_state"] == "READY_DEGRADED"
            assert rjson["optional_dependencies"]["llm_provider"]["status"] == "Disabled"
            assert rjson["optional_dependencies"]["llm_provider"]["reachable"] is False

            assert diag.status_code == 200
            djson = diag.json()
            assert djson["llm_provider"]["status"] == "Disabled"
            assert djson["llm_provider"]["base_url"] is None
            assert docs.status_code == 200

            health = client.get("/api/v1/health")
            assert health.status_code == 200
            sec_sub = health.json()["subsystems"]["sec_client"]
            assert sec_sub["filings_cache_directory"] == "[redacted_in_production]"


def test_rate_limit_middleware_protects_api_while_exempting_health(
    tmp_path: Path,
) -> None:
    cfg = _cloud_settings(tmp_path, RATE_LIMIT_ENABLED=True, RATE_LIMIT_REQUESTS_PER_MINUTE=2)
    app = create_application(cfg)

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/").status_code == 200
        # Third hit to non-liveness root should trigger HTTP 429
        # Wait: '/' is exempt so Render/root probes pass; test '/api/v1/llm/status' instead!
        assert client.get("/api/v1/llm/status").status_code == 200
        assert client.get("/api/v1/llm/status").status_code == 200
        blocked = client.get("/api/v1/llm/status")
        assert blocked.status_code == 429
        assert "retry-after" in blocked.headers

        # Liveness and readiness probes must remain exempt even when rate limited
        assert client.get("/health/live").status_code == 200
        assert client.get("/api/v1/health/live").status_code == 200
        assert client.get("/api/v1/health/ready").status_code == 200


def test_heavy_job_concurrency_guard_returns_503_when_saturated(tmp_path: Path) -> None:
    cfg = _cloud_settings(tmp_path, MAX_CONCURRENT_HEAVY_JOBS=1, RATE_LIMIT_ENABLED=False)
    app = create_application(cfg)

    entered = threading.Event()
    release = threading.Event()

    def _slow_ask(_req):
        entered.set()
        release.wait(timeout=3.0)
        raise ValueError("stop")

    with patch.object(routes_mod._rag_service, "ask", side_effect=_slow_ask):
        with TestClient(app) as client:
            results: list[int] = []

            def _bg() -> None:
                resp = client.post(
                    "/api/v1/research/ask",
                    json={"question": "What was Microsoft revenue?", "ticker": "MSFT"},
                )
                results.append(resp.status_code)

            t = threading.Thread(target=_bg, daemon=True)
            t.start()
            assert entered.wait(timeout=2.0)

            busy = client.post(
                "/api/v1/research/ask",
                json={"question": "What was Apple revenue?", "ticker": "AAPL"},
            )
            assert busy.status_code == 503
            assert "busy processing" in busy.json()["message"].lower()

            release.set()
            t.join(timeout=3.0)


def test_frontend_resolves_streamlit_secrets_and_detects_remote_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BACKEND_API_URL", raising=False)
    with patch(
        "frontend.backend_client._read_streamlit_secret",
        return_value="https://finova-ai-backend.onrender.com/api/v1/",
    ):
        ep = resolve_backend_endpoints(settings=Settings(_env_file=None))

    assert ep.base_url == "https://finova-ai-backend.onrender.com"
    assert ep.api_v1_url == "https://finova-ai-backend.onrender.com/api/v1"
    assert ep.configured_from == "streamlit_secrets"
    assert is_remote_backend(ep) is True

    local_ep = BackendEndpoints(
        base_url="http://127.0.0.1:8000",
        api_v1_url="http://127.0.0.1:8000/api/v1",
        health_url="http://127.0.0.1:8000/api/v1/health",
        root_health_url="http://127.0.0.1:8000/health",
        configured_from="default",
    )
    assert is_remote_backend(local_ep) is False


def test_cloud_deployment_artifacts_and_disclaimers_present() -> None:
    render_yaml = (PROJECT_ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "plan: free" in render_yaml
    assert "uvicorn backend.main:app --host 0.0.0.0 --port $PORT" in render_yaml
    assert "healthCheckPath: /health/live" in render_yaml
    assert "LLM_PROVIDER" in render_yaml and "disabled" in render_yaml

    assert "3.11" in (PROJECT_ROOT / "runtime.txt").read_text(encoding="utf-8")
    assert (PROJECT_ROOT / ".streamlit" / "config.toml").exists()
    assert (PROJECT_ROOT / ".streamlit" / "secrets.toml.example").exists()
    assert (PROJECT_ROOT / "docs" / "free-cloud-deployment.md").exists()

    fe_reqs = (PROJECT_ROOT / "frontend" / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "streamlit" in fe_reqs
    assert "httpx" in fe_reqs
    assert "sentence-transformers" not in fe_reqs
    assert "faiss-cpu" not in fe_reqs

    app_py = (PROJECT_ROOT / "frontend" / "app.py").read_text(encoding="utf-8").lower()
    assert "not financial" in app_py
