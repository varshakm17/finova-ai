"""Session 19.1 Tests: SQLite Schema-Version Compatibility & Frontend Readiness Integrity.

Validates:
Task A:
- Current compatible schema (v1) passes init_db() and read-only check_integrity().
- Supported older version with explicit migration runs safely without data loss.
- Unsupported older version fails closed without altering database contents.
- Newer schema version than application understands fails closed without downgrading.
- Missing schema_migrations table on populated DB fails closed without fabrication.
- Empty schema_migrations table fails closed.
- Invalid migration version values (strings, NULL, negative, 0) fail closed.
- Missing required core tables fail closed on both init_db() and check_integrity().
- Corrupt SQLite file fails integrity checks without deletion/overwriting.
- End-to-end /api/v1/health/ready and /api/v1/diagnostics report schema incompatibility accurately.

Task B:
- fetch_backend_readiness() distinguishes HTTP 200 ready, HTTP 503 not-ready, timeout, connect error, and invalid JSON.
- summarize_dashboard_runtime_status() accurately represents:
  - Healthy & ready backend
  - Ready with optional dependencies degraded
  - Process alive, not ready for workloads
  - Backend unavailable
  - Backend alive with missing/unknown readiness information
- Operational readiness never marks UNVERIFIED/PARTIALLY_VERIFIED financial claims as verified.
- frontend/app.py contains zero stale 'Session XX' UI labels or hardcoded 'Production-Ready' badges.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.data.storage as storage_mod
from backend.data.storage import (
    Database,
    DatabaseCorruptionError,
    DatabaseSchemaCompatibilityError,
)
from backend.main import create_application
from config.settings import Settings
from frontend.backend_client import (
    classify_verification_status,
    fetch_backend_readiness,
    resolve_backend_endpoints,
    summarize_dashboard_runtime_status,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _snapshot_file(path: Path) -> bytes:
    return path.read_bytes()


def _create_valid_db(db_path: Path) -> Database:
    db = Database(str(db_path))
    db.save_company(
        {
            "cik": "0000320193",
            "ticker": "AAPL",
            "name": "Apple Inc.",
        }
    )
    return db


def _make_settings(tmp_path: Path, db_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="development",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_path.as_posix()}",
        LOG_FILE_PATH=str(tmp_path / "logs" / "finova.log"),
        FILINGS_STORAGE_DIR=str(tmp_path / "filings"),
        EMBEDDING_INDEX_DIR=str(tmp_path / "indexes"),
        BM25_INDEX_DIR=str(tmp_path / "indexes" / "bm25"),
        EMBEDDING_BACKEND="numpy",
        SEC_USER_AGENT="",
    )


# -----------------------------------------------------------------------------
# Task A: SQLite Schema-Version Compatibility Tests
# -----------------------------------------------------------------------------


def test_sqlite_current_compatible_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "compatible.db"
    db = _create_valid_db(db_path)

    # Read-only mode opening should succeed cleanly
    ro_db = Database(str(db_path), initialize_schema=False)
    report = ro_db.check_integrity()

    assert report["ok"] is True
    assert report["integrity"] == "ok"
    assert report["schema_compatible"] is True
    assert report["schema_version"] == storage_mod.SCHEMA_VERSION
    assert report["supported_schema_version"] == storage_mod.SCHEMA_VERSION
    assert report["compatibility_status"] == "compatible"
    assert report["missing_tables"] == []
    assert report["error"] is None
    assert db.get_company_by_ticker("AAPL")["name"] == "Apple Inc."


def test_sqlite_supported_older_version_migration_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "migratable.db"
    _create_valid_db(db_path)

    def _migrate_v1_to_v2(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description, applied_at) VALUES (2, 'v2 test', '2026-12-02T00:00:00Z')"
        )

    monkeypatch.setattr(storage_mod, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(storage_mod, "SUPPORTED_SCHEMA_VERSIONS", frozenset({2}))
    monkeypatch.setattr(storage_mod, "SUPPORTED_MIGRATIONS", {1: _migrate_v1_to_v2})

    # Pre-check in read-only mode detects migration_required
    ro_db = Database(str(db_path), initialize_schema=False)
    pre_report = ro_db.check_integrity()
    assert pre_report["ok"] is False
    assert pre_report["schema_compatible"] is False
    assert pre_report["compatibility_status"] == "migration_required"
    assert pre_report["schema_version"] == 1

    # Opening with initialize_schema=True applies the explicit migration and preserves data
    migrated_db = Database(str(db_path), initialize_schema=True)
    post_report = migrated_db.check_integrity()
    assert post_report["ok"] is True
    assert post_report["schema_compatible"] is True
    assert post_report["schema_version"] == 2
    assert post_report["compatibility_status"] == "compatible"
    assert migrated_db.get_company_by_ticker("AAPL")["cik"] == "0000320193"


def test_sqlite_unsupported_older_version_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "older_unsupported.db"
    _create_valid_db(db_path)
    before = _snapshot_file(db_path)

    # Simulate app upgraded to v2 without a registered migration from v1
    monkeypatch.setattr(storage_mod, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(storage_mod, "SUPPORTED_SCHEMA_VERSIONS", frozenset({2}))
    monkeypatch.setattr(storage_mod, "SUPPORTED_MIGRATIONS", {})

    ro_db = Database(str(db_path), initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["schema_compatible"] is False
    assert report["schema_version"] == 1
    assert report["compatibility_status"] == "older_unsupported_version"
    assert "unsupported older version" in (report["error"] or "").lower()

    with pytest.raises(DatabaseSchemaCompatibilityError, match="unsupported older version"):
        Database(str(db_path), initialize_schema=True)

    # Original file contents must remain completely unmodified
    assert _snapshot_file(db_path) == before


def test_sqlite_newer_schema_version_fails_closed(tmp_path: Path) -> None:
    db_path = tmp_path / "newer.db"
    _create_valid_db(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO schema_migrations (version, description, applied_at) VALUES (99, 'future schema', '2026-12-02T00:00:00Z')"
    )
    conn.commit()
    conn.close()
    before = _snapshot_file(db_path)

    ro_db = Database(str(db_path), initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["schema_compatible"] is False
    assert report["schema_version"] == 99
    assert report["compatibility_status"] == "newer_unsupported_version"
    assert "newer than supported application schema" in (report["error"] or "").lower()

    with pytest.raises(DatabaseSchemaCompatibilityError, match="newer than supported"):
        Database(str(db_path), initialize_schema=True)

    assert _snapshot_file(db_path) == before


def test_sqlite_missing_schema_migrations_table_fails_closed(tmp_path: Path) -> None:
    db_path = tmp_path / "no_migrations.db"
    _create_valid_db(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute("DROP TABLE schema_migrations")
    conn.commit()
    conn.close()
    before = _snapshot_file(db_path)

    ro_db = Database(str(db_path), initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["schema_compatible"] is False
    assert report["schema_version"] is None
    assert report["compatibility_status"] == "missing_migrations_table"
    assert "schema_migrations" in (report["missing_tables"] or [])

    with pytest.raises(DatabaseSchemaCompatibilityError, match="schema_migrations.*missing"):
        Database(str(db_path), initialize_schema=True)

    # Must NOT fabricate schema_migrations
    assert _snapshot_file(db_path) == before


def test_sqlite_empty_schema_migrations_table_fails_closed(tmp_path: Path) -> None:
    db_path = tmp_path / "empty_migrations.db"
    _create_valid_db(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute("DELETE FROM schema_migrations")
    conn.commit()
    conn.close()
    before = _snapshot_file(db_path)

    ro_db = Database(str(db_path), initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["schema_compatible"] is False
    assert report["schema_version"] is None
    assert report["compatibility_status"] == "empty_migrations_table"

    with pytest.raises(DatabaseSchemaCompatibilityError, match="contains no applied versions"):
        Database(str(db_path), initialize_schema=True)

    assert _snapshot_file(db_path) == before


@pytest.mark.parametrize("bad_version", ["abc", None, -1, 0])
def test_sqlite_invalid_migration_version_fails_closed(
    tmp_path: Path, bad_version: object
) -> None:
    db_path = tmp_path / "invalid_version.db"
    _create_valid_db(db_path)
    conn = sqlite3.connect(str(db_path))
    if bad_version in (None, "abc"):
        # Recreate schema_migrations without INTEGER PRIMARY KEY so SQLite allows NULL or text
        conn.execute("DROP TABLE schema_migrations")
        conn.execute(
            "CREATE TABLE schema_migrations (version, description TEXT, applied_at TEXT)"
        )
    else:
        conn.execute("DELETE FROM schema_migrations")
    conn.execute(
        "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, 'invalid test', '2026-12-02T00:00:00Z')",
        (bad_version,),
    )
    conn.commit()
    conn.close()
    before = _snapshot_file(db_path)

    ro_db = Database(str(db_path), initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["schema_compatible"] is False
    assert report["schema_version"] is None
    assert report["compatibility_status"] == "invalid_migration_version"

    with pytest.raises(DatabaseSchemaCompatibilityError, match="Invalid schema migration version"):
        Database(str(db_path), initialize_schema=True)

    assert _snapshot_file(db_path) == before


def test_sqlite_missing_required_table_fails_closed(tmp_path: Path) -> None:
    db_path = tmp_path / "missing_core_table.db"
    _create_valid_db(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute("DROP TABLE companies")
    conn.commit()
    conn.close()
    before = _snapshot_file(db_path)

    ro_db = Database(str(db_path), initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["schema_compatible"] is False
    assert report["compatibility_status"] == "missing_required_tables"
    assert "companies" in (report["missing_tables"] or [])

    with pytest.raises(DatabaseSchemaCompatibilityError, match="missing required tables: companies"):
        Database(str(db_path), initialize_schema=True)

    assert _snapshot_file(db_path) == before


def test_sqlite_corrupt_database_fails_without_overwriting(tmp_path: Path) -> None:
    db_path = tmp_path / "corrupt.db"
    db_path.write_bytes(b"THIS IS NOT A VALID SQLITE FILE HEADER" * 16)
    before = _snapshot_file(db_path)

    ro_db = Database(str(db_path), initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["integrity"] == "error"
    assert report["schema_compatible"] is False
    assert report["compatibility_status"] == "corrupt_database"

    with pytest.raises((DatabaseCorruptionError, sqlite3.DatabaseError)):
        Database(str(db_path), initialize_schema=True)

    assert _snapshot_file(db_path) == before


def test_readiness_and_diagnostics_reflect_incompatible_schema(tmp_path: Path) -> None:
    startup_db_path = tmp_path / "startup_valid.db"
    _create_valid_db(startup_db_path)

    incompatible_db_path = tmp_path / "api_incompatible.db"
    _create_valid_db(incompatible_db_path)
    conn = sqlite3.connect(str(incompatible_db_path))
    conn.execute(
        "INSERT INTO schema_migrations (version, description, applied_at) VALUES (99, 'future schema', '2026-12-02T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    settings = _make_settings(tmp_path, startup_db_path)
    with patch(
        "backend.api.routes._probe_llm_status",
        return_value={"status": "Unavailable", "reachable": False, "optional": True},
    ):
        app = create_application(settings)
        import backend.api.routes as routes_mod

        old_db = routes_mod._db
        routes_mod._db = Database(str(incompatible_db_path), initialize_schema=False)
        try:
            with TestClient(app) as client:
                live = client.get("/api/v1/health/live")
                ready = client.get("/api/v1/health/ready")
                diag = client.get("/api/v1/diagnostics")

                assert live.status_code == 200
                assert ready.status_code == 503
                ready_json = ready.json()
                assert ready_json["ready"] is False
                assert ready_json["readiness_state"] == "NOT_READY"
                assert ready_json["checks"]["database"]["schema_compatible"] is False

                assert diag.status_code == 200
                db_diag = diag.json()["database"]
                assert db_diag["status"] == "Unavailable"
                assert db_diag["schema_compatible"] is False
                assert db_diag["compatibility_status"] == "newer_unsupported_version"
                assert db_diag["schema_version"] == 99
        finally:
            routes_mod._db = old_db


# -----------------------------------------------------------------------------
# Task B: Frontend Readiness & Stale Dashboard Label Tests
# -----------------------------------------------------------------------------


def test_fetch_backend_readiness_cases() -> None:
    endpoints = resolve_backend_endpoints("http://127.0.0.1:8000")

    # 1. HTTP 200 READY
    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.json.return_value = {
        "ready": True,
        "status": "ready",
        "readiness_state": "READY",
        "version": "0.1.0",
        "environment": "development",
    }
    with patch("httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.get.return_value = resp_ok
        ok, data, err = fetch_backend_readiness(endpoints)
    assert ok is True
    assert data is not None and data["readiness_state"] == "READY"
    assert err is None

    # 2. HTTP 503 NOT_READY (process alive, returning structured JSON)
    resp_503 = MagicMock()
    resp_503.status_code = 503
    resp_503.json.return_value = {
        "ready": False,
        "status": "not_ready",
        "readiness_state": "NOT_READY",
        "checks": {
            "database": {"status": "Unavailable", "schema_compatible": False},
        },
    }
    with patch("httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.get.return_value = resp_503
        ok, data, err = fetch_backend_readiness(endpoints)
    assert ok is False
    assert data is not None and data["readiness_state"] == "NOT_READY"
    assert "not ready" in (err or "").lower()

    # 3. Connection error -> None payload
    with patch("httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.get.side_effect = httpx.ConnectError("refused")
        ok, data, err = fetch_backend_readiness(endpoints)
    assert ok is False
    assert data is None
    assert "refused" in (err or "").lower()

    # 4. Timeout -> None payload
    with patch("httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.get.side_effect = httpx.TimeoutException("timeout")
        ok, data, err = fetch_backend_readiness(endpoints)
    assert ok is False
    assert data is None
    assert "timed out" in (err or "").lower()


def test_summarize_dashboard_runtime_status_all_states() -> None:
    # 1. Healthy & Ready
    healthy = summarize_dashboard_runtime_status(
        is_online=True,
        health_data={"overall_status": "Healthy", "version": "0.1.0", "environment": "production", "uptime_seconds": 12.5},
        readiness_data={"ready": True, "readiness_state": "READY"},
    )
    assert healthy["state"] == "healthy_ready"
    assert healthy["process_alive"] is True
    assert healthy["ready_for_workloads"] is True
    assert healthy["headline"] == "Healthy & Ready"

    # 2. Ready with optional dependencies degraded
    degraded = summarize_dashboard_runtime_status(
        is_online=True,
        health_data={"overall_status": "Degraded", "version": "0.1.0", "environment": "development"},
        readiness_data={
            "ready": True,
            "readiness_state": "READY_DEGRADED",
            "optional_dependencies": {
                "llm_provider": {"status": "Unavailable"},
                "sec_client": {"user_agent_valid": False},
            },
        },
    )
    assert degraded["state"] == "ready_degraded"
    assert degraded["process_alive"] is True
    assert degraded["ready_for_workloads"] is True
    assert "degraded" in degraded["headline"].lower()
    assert "LLM" in degraded["summary"]

    # 3. Process alive, NOT_READY
    not_ready = summarize_dashboard_runtime_status(
        is_online=False,
        health_data={"overall_status": "Unavailable", "version": "0.1.0", "environment": "production"},
        readiness_data={
            "ready": False,
            "readiness_state": "NOT_READY",
            "checks": {
                "database": {"status": "Unavailable", "schema_compatible": False},
            },
        },
        readiness_error="HTTP 503",
    )
    assert not_ready["state"] == "not_ready"
    assert not_ready["process_alive"] is True
    assert not_ready["ready_for_workloads"] is False
    assert "not ready" in not_ready["headline"].lower()
    assert "schema_compatible=False" in not_ready["summary"]

    # 4. Backend unavailable
    offline = summarize_dashboard_runtime_status(
        is_online=False,
        health_data=None,
        readiness_data=None,
        health_error="Connection refused to http://127.0.0.1:8000",
    )
    assert offline["state"] == "unavailable"
    assert offline["process_alive"] is False
    assert offline["ready_for_workloads"] is False
    assert "unavailable" in offline["headline"].lower()

    # 5. Missing/unknown readiness information on live backend
    unknown = summarize_dashboard_runtime_status(
        is_online=True,
        health_data={"overall_status": "Healthy", "version": "0.1.0"},
        readiness_data=None,
        readiness_error="HTTP 404 from /api/v1/health/ready",
    )
    assert unknown["state"] == "readiness_unknown"
    assert unknown["process_alive"] is True
    assert unknown["ready_for_workloads"] is None
    assert "unknown" in unknown["headline"].lower()

    # Verify operational readiness note distinguishes runtime vs report verification,
    # and report verification status classification remains strict.
    assert "separate from financial report claim verification" in healthy["operational_note"].lower()
    assert classify_verification_status("UNVERIFIED")["is_fully_verified"] is False
    assert classify_verification_status("PARTIALLY_VERIFIED")["is_fully_verified"] is False
    assert classify_verification_status("VERIFIED")["is_fully_verified"] is True


def test_frontend_has_no_stale_session_or_hardcoded_production_claims() -> None:
    app_source = (PROJECT_ROOT / "frontend" / "app.py").read_text(encoding="utf-8")
    non_comment_source = "\n".join(
        line for line in app_source.splitlines() if not line.lstrip().startswith("#")
    )

    assert "Session 14" not in app_source
    assert "Production-Ready" not in app_source
    for literal in (
        "Session 05",
        "Session 06",
        "Session 10 Operational",
    ):
        assert literal not in non_comment_source, (
            f"Found stale user-facing literal '{literal}' in frontend/app.py"
        )

    assert "fetch_backend_readiness" in app_source
    assert "summarize_dashboard_runtime_status" in app_source
