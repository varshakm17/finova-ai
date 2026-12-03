"""Session 19.2 Regression Tests: Strictly Read-Only SQLite Preflight & Inspection.

Validates:
A. Journal-mode preservation (DELETE and WAL) during check_integrity() and byte-for-byte immutability.
B. Unsupported newer/older schema preflight fails before writable connection and preserves bytes/journal mode.
C. Missing migration metadata fails closed before writable connection without modification.
D. Corrupted database fails check_integrity() and initialization without modification or recreation.
E. Missing database read-only inspection reports unavailable without creating a file.
F. URI escaping for Windows paths with spaces/special characters, read-only enforcement, and transactional migration rollback.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

import backend.data.storage as storage_mod
from backend.data.storage import (
    Database,
    DatabaseCorruptionError,
    DatabaseNotFoundError,
    DatabaseSchemaCompatibilityError,
    _build_readonly_sqlite_uri,
)
from config.settings import Settings


def _make_settings(tmp_path: Path, db_path: Path, *, wal_mode: bool = True) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="development",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_path.as_posix()}",
        DATABASE_WAL_MODE=wal_mode,
        LOG_FILE_PATH=str(tmp_path / "logs" / "finova.log"),
        FILINGS_STORAGE_DIR=str(tmp_path / "filings"),
        EMBEDDING_INDEX_DIR=str(tmp_path / "indexes"),
        BM25_INDEX_DIR=str(tmp_path / "indexes" / "bm25"),
        EMBEDDING_BACKEND="numpy",
        SEC_USER_AGENT="",
    )


def _read_journal_mode_readonly(db_path: Path) -> str:
    uri = _build_readonly_sqlite_uri(db_path)
    conn = sqlite3.connect(uri, uri=True)
    try:
        row = conn.execute("PRAGMA journal_mode;").fetchone()
        return str(row[0]).lower() if row else "unknown"
    finally:
        conn.close()


def _create_populated_db(tmp_path: Path, db_path: Path, *, wal_mode: bool) -> None:
    settings = _make_settings(tmp_path, db_path, wal_mode=wal_mode)
    db = Database(str(db_path), settings=settings, initialize_schema=True)
    db.save_company({"cik": "0000320193", "ticker": "AAPL", "name": "Apple Inc."})
    if not wal_mode:
        # Ensure explicit DELETE journal mode persists in header and no WAL sidecars remain
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA journal_mode = DELETE;")
        conn.commit()
        conn.close()


# -----------------------------------------------------------------------------
# A. Journal-Mode Preservation
# -----------------------------------------------------------------------------


@pytest.mark.parametrize("expected_mode", ["delete", "wal"])
def test_check_integrity_preserves_journal_mode_and_bytes(
    tmp_path: Path, expected_mode: str
) -> None:
    db_path = tmp_path / f"preserve_{expected_mode}.db"
    wal_flag = expected_mode == "wal"
    _create_populated_db(tmp_path, db_path, wal_mode=wal_flag)

    before_bytes = db_path.read_bytes()
    before_mode = _read_journal_mode_readonly(db_path)
    assert before_mode == expected_mode

    # Even when settings prefer the opposite WAL mode, check_integrity() must remain read-only
    ro_settings = _make_settings(tmp_path, db_path, wal_mode=not wal_flag)
    ro_db = Database(str(db_path), settings=ro_settings, initialize_schema=False)

    with patch.object(Database, "connection", side_effect=AssertionError("check_integrity must not open writable connection")):
        report = ro_db.check_integrity()

    assert report["ok"] is True
    assert report["integrity"] == "ok"
    assert report["schema_compatible"] is True
    assert report["schema_version"] == storage_mod.SCHEMA_VERSION
    assert report["compatibility_status"] == "compatible"
    assert _read_journal_mode_readonly(db_path) == expected_mode
    assert db_path.read_bytes() == before_bytes

    if expected_mode == "delete":
        assert not (tmp_path / f"{db_path.name}-wal").exists()
        assert not (tmp_path / f"{db_path.name}-shm").exists()


# -----------------------------------------------------------------------------
# B. Unsupported Schema Preflight Before Writable Initialization
# -----------------------------------------------------------------------------


@pytest.mark.parametrize("initial_mode", ["delete", "wal"])
def test_unsupported_newer_schema_preflight_prevents_writable_open(
    tmp_path: Path, initial_mode: str
) -> None:
    db_path = tmp_path / f"newer_{initial_mode}.db"
    _create_populated_db(tmp_path, db_path, wal_mode=(initial_mode == "wal"))

    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO schema_migrations (version, description, applied_at) VALUES (99, 'future', '2026-12-02T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    before_bytes = db_path.read_bytes()
    assert _read_journal_mode_readonly(db_path) == initial_mode

    # Attempt normal initialization with DATABASE_WAL_MODE=True; must fail before opening connection()
    settings = _make_settings(tmp_path, db_path, wal_mode=True)
    with patch.object(Database, "connection", side_effect=AssertionError("preflight must reject before writable connection")):
        with pytest.raises(DatabaseSchemaCompatibilityError, match="newer than supported"):
            Database(str(db_path), settings=settings, initialize_schema=True)

    assert _read_journal_mode_readonly(db_path) == initial_mode
    assert db_path.read_bytes() == before_bytes
    if initial_mode == "delete":
        assert not (tmp_path / f"{db_path.name}-wal").exists()


def test_unsupported_older_schema_preflight_prevents_writable_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "older_delete.db"
    _create_populated_db(tmp_path, db_path, wal_mode=False)
    before_bytes = db_path.read_bytes()
    assert _read_journal_mode_readonly(db_path) == "delete"

    monkeypatch.setattr(storage_mod, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(storage_mod, "SUPPORTED_SCHEMA_VERSIONS", frozenset({2}))
    monkeypatch.setattr(storage_mod, "SUPPORTED_MIGRATIONS", {})

    settings = _make_settings(tmp_path, db_path, wal_mode=True)
    with patch.object(Database, "connection", side_effect=AssertionError("preflight must reject before writable connection")):
        with pytest.raises(DatabaseSchemaCompatibilityError, match="unsupported older version"):
            Database(str(db_path), settings=settings, initialize_schema=True)

    assert _read_journal_mode_readonly(db_path) == "delete"
    assert db_path.read_bytes() == before_bytes


# -----------------------------------------------------------------------------
# C. Missing Migration Metadata
# -----------------------------------------------------------------------------


def test_missing_migrations_table_preflight_rejects_without_modifying(tmp_path: Path) -> None:
    db_path = tmp_path / "unversioned_delete.db"
    _create_populated_db(tmp_path, db_path, wal_mode=False)

    conn = sqlite3.connect(str(db_path))
    conn.execute("DROP TABLE schema_migrations")
    conn.commit()
    conn.close()

    before_bytes = db_path.read_bytes()
    assert _read_journal_mode_readonly(db_path) == "delete"

    settings = _make_settings(tmp_path, db_path, wal_mode=True)
    ro_db = Database(str(db_path), settings=settings, initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["compatibility_status"] == "missing_migrations_table"
    assert db_path.read_bytes() == before_bytes

    with patch.object(Database, "connection", side_effect=AssertionError("preflight must reject before writable connection")):
        with pytest.raises(DatabaseSchemaCompatibilityError, match="schema_migrations.*missing"):
            Database(str(db_path), settings=settings, initialize_schema=True)

    assert _read_journal_mode_readonly(db_path) == "delete"
    assert db_path.read_bytes() == before_bytes


# -----------------------------------------------------------------------------
# D. Corrupted Database
# -----------------------------------------------------------------------------


def test_corrupted_database_preflight_and_integrity_never_modify_file(tmp_path: Path) -> None:
    db_path = tmp_path / "corrupt_preflight.db"
    db_path.write_bytes(b"INVALID_SQLITE_BYTES_0123456789" * 32)
    before_bytes = db_path.read_bytes()

    settings = _make_settings(tmp_path, db_path, wal_mode=True)
    ro_db = Database(str(db_path), settings=settings, initialize_schema=False)
    report = ro_db.check_integrity()
    assert report["ok"] is False
    assert report["schema_compatible"] is False
    assert report["compatibility_status"] == "corrupt_database"
    assert db_path.read_bytes() == before_bytes

    with patch.object(Database, "connection", side_effect=AssertionError("corrupt DB must fail in preflight")):
        with pytest.raises(DatabaseCorruptionError):
            Database(str(db_path), settings=settings, initialize_schema=True)

    assert db_path.read_bytes() == before_bytes


# -----------------------------------------------------------------------------
# E. Missing Database
# -----------------------------------------------------------------------------


def test_missing_database_readonly_inspection_does_not_create_file(tmp_path: Path) -> None:
    missing_dir = tmp_path / "nonexistent dir"
    missing_path = missing_dir / "missing #1.db"
    assert not missing_path.exists()

    ro_db = Database(str(missing_path), initialize_schema=False)
    report = ro_db.check_integrity()

    assert report["ok"] is False
    assert report["integrity"] == "missing"
    assert report["schema_compatible"] is False
    assert report["compatibility_status"] == "missing_database"
    assert report["tables_count"] == 0
    assert "does not exist" in (report["error"] or "").lower()

    assert not missing_path.exists()
    assert not missing_dir.exists()

    with pytest.raises(DatabaseNotFoundError):
        with ro_db.read_only_connection():
            pass

    assert not missing_path.exists()


# -----------------------------------------------------------------------------
# F. URI Escaping, Read-Only Query Enforcement & Transactional Migration Rollback
# -----------------------------------------------------------------------------


def test_readonly_connection_special_paths_and_write_protection(tmp_path: Path) -> None:
    special_dir = tmp_path / "folder with spaces & %"
    special_dir.mkdir(parents=True)
    db_path = special_dir / "finova #v1 & 100%.db"
    _create_populated_db(tmp_path, db_path, wal_mode=False)
    before_bytes = db_path.read_bytes()

    ro_db = Database(str(db_path), initialize_schema=False)
    with ro_db.read_only_connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
        assert count == 1
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE should_fail (id INT)")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("PRAGMA journal_mode = WAL;")

    assert db_path.read_bytes() == before_bytes

    # In-memory read_only_connection also enforces query_only=ON cleanly
    mem_db = Database(":memory:")
    with mem_db.read_only_connection() as mem_conn:
        with pytest.raises(sqlite3.OperationalError):
            mem_conn.execute("CREATE TABLE mem_should_fail (id INT)")
    # Subsequent writable usage on :memory: works normally
    mem_db.save_company({"cik": "0000320193", "ticker": "AAPL", "name": "Apple Inc."})
    assert mem_db.get_company_by_ticker("AAPL")["ticker"] == "AAPL"


def test_supported_migration_rolls_back_atomically_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "migration_rollback.db"
    _create_populated_db(tmp_path, db_path, wal_mode=False)

    def _failing_migration(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE temp_mig_artifact (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO temp_mig_artifact (id) VALUES (1)")
        raise RuntimeError("simulated migration crash")

    monkeypatch.setattr(storage_mod, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(storage_mod, "SUPPORTED_SCHEMA_VERSIONS", frozenset({2}))
    monkeypatch.setattr(storage_mod, "SUPPORTED_MIGRATIONS", {1: _failing_migration})

    with pytest.raises(RuntimeError, match="simulated migration crash"):
        Database(str(db_path), initialize_schema=True)

    # Restore v1 compatibility check to inspect untouched state
    monkeypatch.setattr(storage_mod, "SCHEMA_VERSION", 1)
    monkeypatch.setattr(storage_mod, "SUPPORTED_SCHEMA_VERSIONS", frozenset({1}))
    monkeypatch.setattr(storage_mod, "SUPPORTED_MIGRATIONS", {})

    verify_db = Database(str(db_path), initialize_schema=False)
    report = verify_db.check_integrity()
    assert report["ok"] is True
    assert report["schema_version"] == 1
    assert verify_db.get_company_by_ticker("AAPL")["name"] == "Apple Inc."

    with verify_db.read_only_connection() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "temp_mig_artifact" not in tables


def test_directory_path_and_buggy_migration_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dir_as_db = tmp_path / "db_is_dir"
    dir_as_db.mkdir()
    with pytest.raises(DatabaseCorruptionError, match="points to a directory"):
        Database(str(dir_as_db), initialize_schema=True)

    # A migration that leaves schema_migrations in an incompatible future state must roll back atomically
    db_path = tmp_path / "buggy_mig.db"
    _create_populated_db(tmp_path, db_path, wal_mode=False)

    def _buggy_migration(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE partial_bug_tbl (id INT)")
        conn.execute(
            "INSERT INTO schema_migrations (version, description, applied_at) VALUES (99, 'bad', '2026-12-03T00:00:00Z')"
        )

    monkeypatch.setattr(storage_mod, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(storage_mod, "SUPPORTED_SCHEMA_VERSIONS", frozenset({2}))
    monkeypatch.setattr(storage_mod, "SUPPORTED_MIGRATIONS", {1: _buggy_migration})

    with pytest.raises(DatabaseSchemaCompatibilityError, match="post-check failed"):
        Database(str(db_path), initialize_schema=True)

    monkeypatch.setattr(storage_mod, "SCHEMA_VERSION", 1)
    monkeypatch.setattr(storage_mod, "SUPPORTED_SCHEMA_VERSIONS", frozenset({1}))
    monkeypatch.setattr(storage_mod, "SUPPORTED_MIGRATIONS", {})

    verify_db = Database(str(db_path), initialize_schema=False)
    report = verify_db.check_integrity()
    assert report["ok"] is True
    assert report["schema_version"] == 1
    with verify_db.read_only_connection() as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "partial_bug_tbl" not in tables

