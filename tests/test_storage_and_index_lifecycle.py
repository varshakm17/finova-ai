"""Session 19 Tests: Startup Configuration, SQLite Lifecycle, and Vector-Index Integrity.

Validates:
- Reproducible startup configuration (valid, missing optional, missing required, malformed, empty dirs, prod guards).
- SQLite initialization, schema validation, lock handling, and atomic rollback on failure.
- Vector and BM25 index integrity checks, corrupt/incompatible detection without auto-delete,
  safe explicit rebuilding, and preservation of unrelated persisted data.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.data.chunker import DocumentChunk
from backend.data.document_storage import DocumentStorage
from backend.data.section_extractor import ExtractedSection
from backend.data.storage import Database, DatabaseLockError, init_db
from backend.main import create_application
from backend.retrieval.bm25_indexing_service import BM25IndexingService
from backend.retrieval.bm25_search import BM25Index, FinancialTokenizer
from backend.retrieval.embedding_service import EmbeddingService
from backend.retrieval.indexing_service import IndexingService
from backend.retrieval.vector_store import NumpyVectorStore
from config.settings import (
    Settings,
    StartupConfigurationError,
    validate_startup_configuration,
)


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    """Create isolated Settings instance rooted under tmp_path."""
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
        "SEC_USER_AGENT": "",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _mock_encoder(dim: int = 8):
    def encode(texts: list[str]) -> np.ndarray:
        arr = np.zeros((len(texts), dim), dtype=np.float32)
        for i, txt in enumerate(texts):
            arr[i, i % dim] = 1.0
            arr[i, (len(txt) % dim)] += 0.5
        return arr

    return encode


def _seed_doc_and_report(db: Database, doc_storage: DocumentStorage) -> str:
    """Seed company, filing document/chunks, and an unrelated persisted research report."""
    db.save_company({"cik": "0000320193", "ticker": "AAPL", "name": "Apple Inc."})
    doc_data = {
        "document_id": "0000320193_000032019323000106",
        "cik": "0000320193",
        "ticker": "AAPL",
        "company_name": "Apple Inc.",
        "accession_number": "0000320193-23-000106",
        "filing_type": "10-K",
        "filing_date": "2023-11-03",
        "report_date": "2023-09-30",
        "primary_document": "aapl-20230930.htm",
        "source_url": "https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm",
        "local_file_path": "datasets/filings/aapl.htm",
        "processing_status": "completed",
        "document_hash": "hash_aapl_10k",
        "error_message": None,
    }
    doc_storage.save_document(doc_data)
    sec = ExtractedSection(
        section_identifier="ITEM_7",
        section_title="Item 7. MD&A",
        status="found",
        char_count=120,
        start_char=0,
        end_char=120,
        text="Total net sales in FY2023 were $383.3 billion with strong services growth.",
    )
    doc_storage.save_sections(doc_data["document_id"], [sec])
    chunk = DocumentChunk(
        company_ticker="AAPL",
        company_cik="0000320193",
        company_name="Apple Inc.",
        accession_number="0000320193-23-000106",
        filing_type="10-K",
        filing_date="2023-11-03",
        report_date="2023-09-30",
        section_identifier="ITEM_7",
        section_title="Item 7. MD&A",
        chunk_index=0,
        source_url=doc_data["source_url"],
        start_offset=0,
        end_offset=74,
        char_count=74,
        chunk_text="Total net sales in FY2023 were $383.3 billion with strong services growth.",
    )
    doc_storage.save_chunks(doc_data["document_id"], [chunk])

    report_id = "rep_preserve_001"
    db.save_research_report(
        {
            "report_id": report_id,
            "request_id": "req_preserve_001",
            "ticker": "AAPL",
            "company_name": "Apple Inc.",
            "title": "Preserved Apple Report",
            "reporting_period": "FY2023",
            "status": "COMPLETED",
            "verification_status": "verified",
            "markdown_content": "# Preserved Apple Report\n**Verification Status:** `VERIFIED`\n",
        }
    )
    return report_id


# =============================================================================
# 1. Configuration & Startup Validation Tests
# =============================================================================


def test_startup_valid_and_missing_optional_config(tmp_path: Path) -> None:
    """Startup succeeds cleanly with empty runtime dirs and missing optional fields."""
    settings = _make_settings(tmp_path, SEC_USER_AGENT="", BACKEND_API_URL=None)
    result = validate_startup_configuration(settings)
    assert result["valid"] is True
    assert any("SEC_USER_AGENT" in w for w in result["warnings"])
    assert Path(result["paths"]["filings_dir"]).exists()
    assert Path(result["paths"]["embedding_index_dir"]).exists()


def test_startup_missing_required_and_malformed_config(tmp_path: Path) -> None:
    """Missing required settings or malformed config values fail validation cleanly."""
    with pytest.raises(ValidationError):
        _make_settings(tmp_path, DATABASE_URL="")

    with pytest.raises(ValidationError):
        _make_settings(tmp_path, HOST="")

    with pytest.raises(ValidationError):
        _make_settings(tmp_path, PORT=70000)

    with pytest.raises(ValidationError):
        _make_settings(tmp_path, LOG_LEVEL="TRACE_INVALID")

    with pytest.raises(ValidationError):
        _make_settings(tmp_path, DATABASE_URL="postgresql://localhost/finova")

    with pytest.raises(ValidationError):
        _make_settings(tmp_path, BACKEND_API_URL="ftp://invalid:8000")

    with pytest.raises(ValidationError):
        _make_settings(tmp_path, EMBEDDING_BACKEND="pinecone")


def test_production_mode_blocks_dev_settings(tmp_path: Path) -> None:
    """Production startup refuses DEBUG=True or wildcard CORS with credentials."""
    prod_debug = _make_settings(tmp_path, APP_ENV="production", DEBUG=True)
    with pytest.raises(StartupConfigurationError, match="DEBUG=True"):
        validate_startup_configuration(prod_debug, strict_production=True)

    prod_cors = _make_settings(
        tmp_path,
        APP_ENV="production",
        DEBUG=False,
        CORS_ORIGINS="*",
        CORS_ALLOW_CREDENTIALS=True,
    )
    with pytest.raises(StartupConfigurationError, match="wildcard CORS"):
        validate_startup_configuration(prod_cors, strict_production=True)

    # Lifespan also blocks startup with unsafe production settings
    app = create_application(custom_settings=prod_debug)
    with pytest.raises(StartupConfigurationError):
        with TestClient(app):
            pass


# =============================================================================
# 2. SQLite Lifecycle Tests
# =============================================================================


def test_database_fresh_existing_and_repeated_startup(tmp_path: Path) -> None:
    """Fresh init, re-opening existing DB, and repeated app startups preserve data."""
    settings = _make_settings(tmp_path)
    db1 = init_db(settings=settings)
    integrity1 = db1.check_integrity()
    assert integrity1["ok"] is True
    assert integrity1["schema_compatible"] is True
    assert integrity1["schema_version"] >= 1

    db1.save_company({"cik": "0000789019", "ticker": "MSFT", "name": "Microsoft Corp"})

    # Re-open existing database
    db2 = init_db(settings=settings)
    assert db2.get_company_by_ticker("MSFT") is not None
    assert db2.check_integrity()["ok"] is True

    # Repeated application startup
    for _ in range(2):
        app = create_application(custom_settings=settings)
        with TestClient(app) as client:
            resp = client.get("/health/live")
            assert resp.status_code == 200
            assert resp.json()["status"] == "alive"

    assert db2.get_company_by_ticker("MSFT") is not None


def test_database_atomic_rollback_on_interrupted_report_write(tmp_path: Path) -> None:
    """Mid-transaction failure rolls back report write without leaving partial records."""
    settings = _make_settings(tmp_path)
    db = Database(settings=settings)

    # First section succeeds, second section lacks required 'section_id' -> fails mid-tx
    bad_report = {
        "report_id": "rep_partial_fail",
        "request_id": "req_partial_fail",
        "ticker": "AAPL",
        "company_name": "Apple Inc.",
        "title": "Partial Write Test",
        "status": "COMPLETED",
        "verification_status": "UNVERIFIED",
        "markdown_content": "# Partial Write Test",
    }
    bad_sections = [
        {
            "section_id": "sec_ok_1",
            "section_key": "executive_summary",
            "title": "Executive Summary",
            "order_index": 1,
            "content_markdown": "Valid section.",
        },
        {
            # Missing section_id -> KeyError mid-transaction
            "section_key": "risks",
            "title": "Risks",
            "order_index": 2,
            "content_markdown": "Should roll back.",
        },
    ]

    with pytest.raises(KeyError):
        db.save_research_report(bad_report, sections=bad_sections)

    # Entire report and section 1 must have rolled back cleanly
    assert db.get_research_report("rep_partial_fail") is None
    with db.connection() as conn:
        sec_count = conn.execute(
            "SELECT count(*) FROM report_sections WHERE report_id = 'rep_partial_fail';"
        ).fetchone()[0]
    assert sec_count == 0


def test_database_lock_handling(tmp_path: Path) -> None:
    """Simulated SQLite lock contention retries and raises DatabaseLockError cleanly."""
    settings = _make_settings(tmp_path, DATABASE_BUSY_TIMEOUT_MS=100)
    db = Database(settings=settings)

    with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("database is locked")):
        with patch("time.sleep"):
            with pytest.raises(DatabaseLockError, match="locked"):
                with db.connection():
                    pass


# =============================================================================
# 3. Vector & BM25 Index Lifecycle Tests
# =============================================================================


def test_vector_index_missing_corrupt_incompatible_never_auto_deleted(
    tmp_path: Path,
) -> None:
    """Missing, corrupt, and incompatible index metadata are detected without deleting files."""
    idx_dir = tmp_path / "indexes"

    # 1. Missing / empty directory -> valid safe empty state
    store_empty = NumpyVectorStore(dimension=8, index_dir=idx_dir, model_name="model-a")
    empty_status = store_empty.validate_index_integrity()
    assert empty_status["status"] == "empty"
    assert empty_status["valid"] is True
    assert store_empty.load() is False

    # 2. Save valid index for model-a (dim=8)
    store_empty.add_vectors(["c1"], np.ones((1, 8), dtype=np.float32))
    store_empty.save()
    assert (idx_dir / "vectors.npy").exists()
    assert (idx_dir / "vector_ids.json").exists()
    assert (idx_dir / "index_meta.json").exists()

    # 3. Incompatible model_name -> rejected, files preserved
    store_wrong_model = NumpyVectorStore(dimension=8, index_dir=idx_dir, model_name="model-b")
    incompat_model = store_wrong_model.validate_index_integrity()
    assert incompat_model["status"] == "incompatible"
    assert incompat_model["valid"] is False
    assert store_wrong_model.load() is False
    assert (idx_dir / "vectors.npy").exists()

    # 4. Incompatible dimension -> rejected, files preserved
    store_wrong_dim = NumpyVectorStore(dimension=16, index_dir=idx_dir, model_name="model-a")
    assert store_wrong_dim.validate_index_integrity()["status"] == "incompatible"
    assert store_wrong_dim.load() is False
    assert (idx_dir / "vectors.npy").exists()

    # 5. Corrupt JSON metadata -> rejected as corrupt, files preserved
    (idx_dir / "index_meta.json").write_text("{corrupt json", encoding="utf-8")
    corrupt_status = store_empty.validate_index_integrity()
    assert corrupt_status["status"] == "corrupt"
    assert corrupt_status["valid"] is False
    assert store_empty.load() is False
    assert (idx_dir / "vectors.npy").exists()

    # 6. Incomplete index (missing vector_ids.json) -> rejected, existing vectors.npy preserved
    (idx_dir / "vector_ids.json").unlink()
    incomplete_status = store_empty.validate_index_integrity()
    assert incomplete_status["status"] == "corrupt"
    assert incomplete_status["valid"] is False
    assert (idx_dir / "vectors.npy").exists()


def test_bm25_index_corrupt_and_incompatible_detection(tmp_path: Path) -> None:
    """BM25 index detects corrupt JSON and tokenizer version mismatches safely."""
    bm25_dir = tmp_path / "bm25"
    idx = BM25Index(index_dir=bm25_dir, tokenizer=FinancialTokenizer(version="1.0.0"))
    idx.build_from_chunks([("c1", "Apple net sales $383.3 billion", "h1")])

    # Tokenizer version mismatch
    idx_v2 = BM25Index(index_dir=bm25_dir, tokenizer=FinancialTokenizer(version="2.0.0"))
    status_v2 = idx_v2.validate_index_integrity()
    assert status_v2["status"] == "incompatible"
    assert status_v2["valid"] is False
    assert idx_v2.load() is False
    assert (bm25_dir / "bm25_index_ids.json").exists()

    # Corrupt corpus JSON
    (bm25_dir / "bm25_tokenized_corpus.json").write_text("not-json", encoding="utf-8")
    assert idx.validate_index_integrity()["status"] == "corrupt"
    assert idx.load() is False


def test_safe_index_rebuild_preserves_unrelated_data(tmp_path: Path) -> None:
    """Explicit rebuild recovers corrupt dense and BM25 indexes while preserving reports."""
    settings = _make_settings(tmp_path)
    db = Database(settings=settings)
    doc_storage = DocumentStorage(db=db)
    report_id = _seed_doc_and_report(db, doc_storage)

    emb_service = EmbeddingService(
        settings=settings,
        model_name="mock-embed-v1",
        dimension=8,
        encoder_fn=_mock_encoder(dim=8),
    )
    vec_store = NumpyVectorStore(
        dimension=8,
        index_dir=settings.resolve_path(settings.EMBEDDING_INDEX_DIR),
        model_name="mock-embed-v1",
    )
    indexing = IndexingService(
        document_storage=doc_storage,
        embedding_service=emb_service,
        vector_store=vec_store,
        settings=settings,
    )
    bm25_svc = BM25IndexingService(document_storage=doc_storage, settings=settings)

    # Initial indexing
    assert indexing.index_company_chunks("AAPL").newly_indexed == 1
    assert bm25_svc.index_company_chunks("AAPL").newly_indexed == 1

    # Simulate corruption of dense & BM25 index files on disk
    idx_dir = settings.resolve_path(settings.EMBEDDING_INDEX_DIR)
    (idx_dir / "vector_ids.json").write_text(json.dumps(["wrong_id_1", "wrong_id_2"]))
    bm25_dir = settings.resolve_path(settings.BM25_INDEX_DIR)
    (bm25_dir / "bm25_tokenized_corpus.json").write_text("{corrupt")

    assert vec_store.validate_index_integrity()["valid"] is False
    assert bm25_svc.bm25_index.validate_index_integrity()["valid"] is False

    # Explicit recovery rebuild
    dense_rebuild = indexing.rebuild_index()
    bm25_rebuild = bm25_svc.rebuild_all_indexes()

    assert dense_rebuild.newly_indexed == 1
    assert dense_rebuild.failed == 0
    assert (bm25_rebuild.newly_indexed + bm25_rebuild.updated_indexed) == 1
    assert bm25_rebuild.failed == 0
    assert vec_store.validate_index_integrity()["valid"] is True
    assert bm25_svc.bm25_index.validate_index_integrity()["valid"] is True
    assert len(bm25_svc.bm25_index.search(["sales"])) == 1

    # Verify unrelated persisted research report remained untouched
    preserved = db.get_research_report(report_id)
    assert preserved is not None
    assert preserved["verification_status"] == "verified"
