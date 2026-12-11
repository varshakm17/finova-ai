"""Application configuration management using Pydantic Settings.

Loads configuration from environment variables and an optional .env file.
Provides safe development defaults for all fields so that missing optional configuration
never prevents the application from starting in development, while validating
strict production constraints.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Base directory of the project
BASE_DIR = Path(__file__).resolve().parent.parent


class StartupConfigurationError(RuntimeError):
    """Raised when required configuration or runtime directories fail startup validation."""


class Settings(BaseSettings):
    """Central application settings for Finova AI."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # =========================================================================
    # 1. Core Application Metadata
    # =========================================================================
    APP_NAME: str = Field(
        default="Finova AI",
        description="Public display name of the application",
    )
    APP_ENV: Literal["development", "staging", "production", "test"] = Field(
        default="development",
        description="Runtime environment identifier",
    )
    DEBUG: bool = Field(
        default=True,
        description="Enable debug mode and verbose output",
    )
    APP_VERSION: str = Field(
        default="0.1.0",
        description="Semantic application version",
    )

    # =========================================================================
    # 2. Backend Server & Security Configuration
    # =========================================================================
    HOST: str = Field(
        default="127.0.0.1",
        description="Backend host IP binding",
    )
    PORT: int = Field(
        default=8000,
        description="Backend port binding",
    )
    API_V1_PREFIX: str = Field(
        default="/api/v1",
        description="Prefix for version 1 API routes",
    )
    CORS_ORIGINS: list[str] | str = Field(
        default=[
            "http://localhost:8501",
            "http://127.0.0.1:8501",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ],
        description="Allowed CORS origin URLs or comma-separated list of origins",
    )
    CORS_ALLOW_CREDENTIALS: bool = Field(
        default=True,
        description="Whether to permit credentials in CORS requests (must be False if wildcard * origin is used)",
    )
    DOCS_ENABLED: bool = Field(
        default=True,
        description="Enable FastAPI OpenAPI/Swagger and ReDoc documentation endpoints",
    )
    MAX_REQUEST_BODY_BYTES: int = Field(
        default=10 * 1024 * 1024,
        description="Maximum permissible request body payload size in bytes (default: 10MB)",
    )
    RATE_LIMIT_ENABLED: bool = Field(
        default=True,
        description="Enable per-client sliding-window HTTP rate limiting on non-liveness routes",
    )
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = Field(
        default=300,
        description="Maximum requests per minute allowed per client IP before returning HTTP 429",
    )
    MAX_CONCURRENT_HEAVY_JOBS: int = Field(
        default=2,
        description="Maximum simultaneous compute/memory-heavy research, RAG, or ingestion jobs",
    )

    # =========================================================================
    # 3. Frontend Connection Settings
    # =========================================================================
    BACKEND_API_URL: str | None = Field(
        default=None,
        description="Explicit backend URL for frontend client (e.g., http://backend:8000/api/v1 in Docker)",
    )

    # =========================================================================
    # 4. Logging Configuration
    # =========================================================================
    LOG_LEVEL: str = Field(
        default="INFO",
        description="Logging severity threshold (DEBUG, INFO, WARNING, ERROR, CRITICAL)",
    )
    LOG_FILE_PATH: str = Field(
        default="logs/finova.log",
        description="Path relative to project root for application log output",
    )

    # =========================================================================
    # 5. Database Configuration (SQLite)
    # =========================================================================
    DATABASE_URL: str = Field(
        default="sqlite:///./finova.db",
        description="Database connection string (SQLite file path)",
    )
    DATABASE_WAL_MODE: bool = Field(
        default=True,
        description="Enable SQLite Write-Ahead Logging (WAL) mode for concurrency",
    )
    DATABASE_BUSY_TIMEOUT_MS: int = Field(
        default=30000,
        description="SQLite busy handler timeout in milliseconds before raising locked error",
    )

    # =========================================================================
    # 6. SEC EDGAR Integration & Fair-Access Settings
    # =========================================================================
    SEC_USER_AGENT: str = Field(
        default="",
        description=(
            "SEC EDGAR User-Agent header in the format: 'ApplicationName AdminContact@domain.com'. "
            "A valid email and identifier must be configured before making requests to SEC EDGAR."
        ),
    )
    FILINGS_STORAGE_DIR: str = Field(
        default="datasets/filings",
        description="Local directory for storing downloaded raw SEC filing HTML documents",
    )
    MAX_DOCUMENT_SIZE_BYTES: int = Field(
        default=25 * 1024 * 1024,
        description="Maximum permitted download size for SEC filing documents (bytes)",
    )
    CHUNK_TARGET_SIZE: int = Field(
        default=3500,
        description="Target text chunk character size for section-aware chunking",
    )
    CHUNK_OVERLAP: int = Field(
        default=400,
        description="Character overlap between consecutive chunks",
    )
    SUPPORTED_FILING_FORMS: list[str] = Field(
        default=["10-K", "10-Q", "10-K/A", "10-Q/A"],
        description="Supported statutory SEC filing types for document ingestion",
    )

    # =========================================================================
    # 7. Semantic Embeddings & Persistent Vector Indexing
    # =========================================================================
    EMBEDDING_MODEL_NAME: str = Field(
        default="sentence-transformers/all-MiniLM-L6-v2",
        description="Pretrained sentence embedding model identifier",
    )
    EMBEDDING_DEVICE: str = Field(
        default="cpu",
        description="Compute device for embedding inference (cpu explicitly)",
    )
    EMBEDDING_BATCH_SIZE: int = Field(
        default=32,
        description="Batch size for generating embeddings",
    )
    EMBEDDING_INDEX_DIR: str = Field(
        default="datasets/indexes",
        description="Local directory for storing persistent vector index files",
    )
    EMBEDDING_BACKEND: str = Field(
        default="auto",
        description="Vector index backend ('auto', 'faiss', or 'numpy')",
    )
    EMBEDDING_SIMILARITY_THRESHOLD: float = Field(
        default=0.0,
        description="Minimum cosine similarity score threshold for semantic search results",
    )
    EMBEDDING_DIMENSION: int = Field(
        default=384,
        description="Expected vector dimension for the embedding model",
    )

    # =========================================================================
    # 8. BM25 Sparse Retrieval & Hybrid Search (RRF)
    # =========================================================================
    BM25_INDEX_DIR: str = Field(
        default="datasets/indexes/bm25",
        description="Local directory for storing persistent BM25 index and corpus files",
    )
    BM25_TOKENIZER_VERSION: str = Field(
        default="1.0.0",
        description="Semantic version of the financial BM25 tokenizer",
    )
    BM25_DEFAULT_TOP_K: int = Field(
        default=5,
        description="Default top-k results for BM25 lexical search",
    )
    BM25_K1: float = Field(
        default=1.5,
        description="BM25 term frequency saturation parameter k1",
    )
    BM25_B: float = Field(
        default=0.75,
        description="BM25 document length normalization parameter b",
    )
    HYBRID_RRF_CONSTANT: int = Field(
        default=60,
        description="Reciprocal Rank Fusion smoothing constant k (standard default 60)",
    )
    HYBRID_DENSE_CANDIDATES: int = Field(
        default=50,
        description="Over-fetch candidate count for dense semantic search in hybrid mode",
    )
    HYBRID_SPARSE_CANDIDATES: int = Field(
        default=50,
        description="Over-fetch candidate count for BM25 sparse search in hybrid mode",
    )
    HYBRID_DEFAULT_TOP_K: int = Field(
        default=5,
        description="Default top-k results for hybrid search",
    )

    # =========================================================================
    # 9. Retrieval Evaluation, Cross-Encoder Reranking & Evidence Quality
    # =========================================================================
    RERANKER_ENABLED: bool = Field(
        default=True,
        description="Enable optional cross-encoder reranking stage for hybrid retrieval candidates",
    )
    RERANKER_MODEL_NAME: str = Field(
        default="cross-encoder/ms-marco-MiniLM-L-6-v2",
        description="Pretrained cross-encoder model identifier for candidate reranking",
    )
    RERANKER_DEVICE: str = Field(
        default="cpu",
        description="Compute device for cross-encoder reranking inference (cpu explicitly)",
    )
    RERANKER_BATCH_SIZE: int = Field(
        default=16,
        description="Batch size for cross-encoder inference scoring",
    )
    RERANKER_CANDIDATE_COUNT: int = Field(
        default=25,
        description="Number of fused hybrid candidates to feed into the cross-encoder reranker",
    )
    RETRIEVAL_EVALUATION_DATASET: str = Field(
        default="datasets/evaluation/retrieval_queries.json",
        description="Default path to curated retrieval evaluation query dataset",
    )
    RETRIEVAL_EVALUATION_TOP_K: int = Field(
        default=5,
        description="Default top-k cutoff rank for standard IR evaluation metrics",
    )
    EVIDENCE_VALIDATION_ENABLED: bool = Field(
        default=True,
        description="Enable deterministic evidence provenance and duplicate validation",
    )

    # =========================================================================
    # 10. LLM Provider & Evidence-Grounded Financial RAG
    # =========================================================================
    LLM_PROVIDER: str = Field(
        default="ollama",
        description="Configured LLM provider ('ollama' or mock/custom)",
    )
    OLLAMA_BASE_URL: str = Field(
        default="http://127.0.0.1:11434",
        description="Base URL of local Ollama HTTP service",
    )
    OLLAMA_MODEL: str = Field(
        default="qwen2.5:3b",
        description="Model identifier for Ollama generation (e.g. qwen2.5:3b, llama3.2:3b)",
    )
    LLM_REQUEST_TIMEOUT: float = Field(
        default=60.0,
        description="Timeout in seconds for LLM generation HTTP requests",
    )
    LLM_TEMPERATURE: float = Field(
        default=0.1,
        description="Sampling temperature for deterministic, evidence-grounded generation",
    )
    LLM_MAX_TOKENS: int = Field(
        default=1024,
        description="Maximum generation output tokens",
    )
    LLM_CONTEXT_WINDOW: int = Field(
        default=4096,
        description="Maximum context window token capacity for prompt assembly",
    )
    RAG_DEFAULT_TOP_K: int = Field(
        default=5,
        description="Default number of evidence passages retrieved for RAG context",
    )
    RAG_MINIMUM_EVIDENCE: int = Field(
        default=1,
        description="Minimum number of valid evidence passages required to attempt answer generation",
    )
    RAG_MAX_CONTEXT_CHARACTERS: int = Field(
        default=12000,
        description="Maximum total character length of context text sent to LLM",
    )

    # =========================================================================
    # 11. Anti-Hallucination & Claim-Level Answer Verification
    # =========================================================================
    VERIFICATION_ENABLED: bool = Field(
        default=True,
        description="Enable post-generation claim-level answer verification",
    )
    VERIFICATION_NUMERIC_TOLERANCE_PCT: float = Field(
        default=1.0,
        description="Permitted relative percentage tolerance for numeric checks (e.g. 1.0 for 1% difference)",
    )
    VERIFICATION_STRICT_PERIODS: bool = Field(
        default=True,
        description="Enforce strict matching between claim period and evidence reporting period",
    )
    VERIFICATION_SEMANTIC_OVERLAP_THRESHOLD: float = Field(
        default=0.25,
        description="Token overlap threshold for deterministic lexical claim verification",
    )
    VERIFICATION_MAX_REGENERATION_ATTEMPTS: int = Field(
        default=1,
        description="Maximum regeneration attempts if an answer is contradicted or rejected",
    )
    VERIFICATION_ENABLE_REGENERATION: bool = Field(
        default=False,
        description="Enable automatic draft regeneration when answer verification fails",
    )
    VERIFICATION_VERSION: str = Field(
        default="0.1.0",
        description="Semantic version of the claim-level verification engine",
    )

    # =========================================================================
    # Field Validators
    # =========================================================================
    @field_validator("PORT")
    @classmethod
    def validate_port_range(cls, v: int) -> int:
        """Validate port is within valid TCP port range."""
        if not (1 <= v <= 65535):
            raise ValueError(f"PORT must be between 1 and 65535, got {v}")
        return v

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> list[str]:
        """Support comma-separated strings or string lists for CORS origins."""
        if isinstance(v, str):
            v_stripped = v.strip()
            if not v_stripped:
                return ["http://localhost:8501", "http://127.0.0.1:8501"]
            return [
                origin.strip() for origin in v_stripped.split(",") if origin.strip()
            ]
        if isinstance(v, (list, tuple)):
            return [str(origin).strip() for origin in v if str(origin).strip()]
        return ["http://localhost:8501", "http://127.0.0.1:8501"]

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_sqlite_url(cls, v: str) -> str:
        """Ensure database URL is a supported non-empty SQLite connection string."""
        cleaned = (v or "").strip()
        if not cleaned.startswith("sqlite:///"):
            raise ValueError(f"DATABASE_URL must start with 'sqlite:///', got '{v}'")
        db_part = cleaned[len("sqlite:///") :].strip()
        if not db_part:
            raise ValueError("DATABASE_URL must specify a database path or ':memory:'.")
        return cleaned

    @field_validator(
        "APP_NAME",
        "HOST",
        "LOG_FILE_PATH",
        "FILINGS_STORAGE_DIR",
        "EMBEDDING_MODEL_NAME",
        "EMBEDDING_INDEX_DIR",
        "BM25_INDEX_DIR",
    )
    @classmethod
    def validate_non_empty_required_string(cls, v: str, info: Any) -> str:
        """Ensure required path/identity configuration values are non-empty."""
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError(f"{info.field_name} must be a non-empty string.")
        return cleaned

    @field_validator("API_V1_PREFIX")
    @classmethod
    def validate_api_prefix(cls, v: str) -> str:
        """Ensure API version prefix is non-empty and starts with '/'."""
        cleaned = (v or "").strip().rstrip("/")
        if not cleaned or not cleaned.startswith("/"):
            raise ValueError(
                f"API_V1_PREFIX must be a non-empty path starting with '/', got '{v}'"
            )
        return cleaned

    @field_validator("LOG_LEVEL")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        """Validate and normalize logging level."""
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        cleaned = (v or "").strip().upper()
        if cleaned not in valid_levels:
            raise ValueError(
                f"LOG_LEVEL must be one of {sorted(valid_levels)}, got '{v}'"
            )
        return cleaned

    @field_validator("EMBEDDING_BACKEND")
    @classmethod
    def validate_embedding_backend(cls, v: str) -> str:
        """Validate and normalize vector store backend."""
        valid = {"auto", "faiss", "numpy"}
        cleaned = (v or "").strip().lower()
        if cleaned not in valid:
            raise ValueError(
                f"EMBEDDING_BACKEND must be one of {sorted(valid)}, got '{v}'"
            )
        return cleaned

    @field_validator("LLM_PROVIDER")
    @classmethod
    def validate_llm_provider(cls, v: str) -> str:
        """Validate LLM provider identifier."""
        cleaned = (v or "").strip().lower()
        if not cleaned:
            raise ValueError("LLM_PROVIDER must not be empty.")
        return cleaned

    @field_validator("DATABASE_BUSY_TIMEOUT_MS")
    @classmethod
    def validate_busy_timeout(cls, v: int) -> int:
        """Ensure SQLite busy timeout is positive."""
        if v < 100:
            raise ValueError(
                f"DATABASE_BUSY_TIMEOUT_MS must be >= 100 ms, got {v}"
            )
        return v

    @field_validator("MAX_REQUEST_BODY_BYTES")
    @classmethod
    def validate_max_request_bytes(cls, v: int) -> int:
        """Ensure max request payload limit is sensible."""
        if v < 1024:
            raise ValueError(
                f"MAX_REQUEST_BODY_BYTES must be >= 1024 bytes, got {v}"
            )
        return v

    @field_validator("RATE_LIMIT_REQUESTS_PER_MINUTE", "MAX_CONCURRENT_HEAVY_JOBS")
    @classmethod
    def validate_positive_limits(cls, v: int, info: Any) -> int:
        """Ensure operational rate and concurrency limits are strictly positive."""
        if v < 1:
            raise ValueError(f"{info.field_name} must be >= 1, got {v}")
        return v

    @field_validator("EMBEDDING_DIMENSION")
    @classmethod
    def validate_embedding_dimension(cls, v: int) -> int:
        """Ensure embedding vector dimension is strictly positive."""
        if v < 1:
            raise ValueError(f"EMBEDDING_DIMENSION must be >= 1, got {v}")
        return v

    @field_validator("LLM_REQUEST_TIMEOUT")
    @classmethod
    def validate_llm_timeout(cls, v: float) -> float:
        """Ensure LLM request timeout is strictly positive."""
        if v <= 0:
            raise ValueError(f"LLM_REQUEST_TIMEOUT must be > 0, got {v}")
        return v

    @field_validator("BACKEND_API_URL", mode="before")
    @classmethod
    def validate_backend_api_url(cls, v: Any) -> str | None:
        """Normalize empty values to None and reject malformed backend URLs."""
        if v is None:
            return None
        cleaned = str(v).strip()
        if not cleaned:
            return None
        if cleaned.startswith("://") or cleaned in ("http://", "https://"):
            raise ValueError(f"Invalid BACKEND_API_URL: '{v}'")
        probe = cleaned if "://" in cleaned else f"http://{cleaned}"
        scheme = probe.split("://", 1)[0].lower()
        if scheme not in ("http", "https"):
            raise ValueError(
                f"Invalid BACKEND_API_URL scheme '{scheme}': only http/https supported."
            )
        parsed = urlparse(probe)
        if not parsed.netloc or not parsed.hostname:
            raise ValueError(f"Invalid BACKEND_API_URL: '{v}'")
        port = parsed.port
        if port is not None and not (1 <= port <= 65535):
            raise ValueError(f"Invalid BACKEND_API_URL port: {port}")
        return cleaned

    # =========================================================================
    # Helper Methods
    # =========================================================================
    def get_cors_origins(self) -> list[str]:
        """Return CORS origins list with security guarantees."""
        origins = (
            self.CORS_ORIGINS
            if isinstance(self.CORS_ORIGINS, list)
            else [self.CORS_ORIGINS]
        )
        return origins

    def resolve_db_path(self) -> str:
        """Resolve database path from application settings to an absolute path or ':memory:'.

        Returns:
            str: Normalized absolute file path or ':memory:'.
        """
        url = self.DATABASE_URL
        if url.startswith("sqlite:///"):
            path_str = url[len("sqlite:///") :]
            if path_str == ":memory:":
                return ":memory:"

            # On Windows, handle URLs like sqlite:///C:/path
            if len(path_str) >= 3 and path_str[0] == "/" and path_str[2] == ":":
                path_str = path_str[1:]

            path = Path(path_str)
            if not path.is_absolute():
                path = (BASE_DIR / path).resolve()
            else:
                path = path.resolve()

            path.parent.mkdir(parents=True, exist_ok=True)
            return str(path)

        return str((BASE_DIR / "finova.db").resolve())

    def resolve_path(self, configured_path: str | Path) -> Path:
        """Resolve a configured relative or absolute path consistently against BASE_DIR."""
        p = Path(configured_path)
        if not p.is_absolute():
            return (BASE_DIR / p).resolve()
        return p.resolve()

    def resolve_runtime_paths(self) -> dict[str, Path | str]:
        """Resolve all runtime storage, logging, and index paths."""
        return {
            "database_path": self.resolve_db_path(),
            "log_file_path": self.resolve_path(self.LOG_FILE_PATH),
            "filings_dir": self.resolve_path(self.FILINGS_STORAGE_DIR),
            "embedding_index_dir": self.resolve_path(self.EMBEDDING_INDEX_DIR),
            "bm25_index_dir": self.resolve_path(self.BM25_INDEX_DIR),
        }

    def resolve_backend_api_url(self) -> str:
        """Resolve authoritative backend URL for API clients."""
        if self.BACKEND_API_URL and self.BACKEND_API_URL.strip():
            raw = self.BACKEND_API_URL.strip().rstrip("/")
            if not raw.startswith(("http://", "https://")):
                raw = f"http://{raw}"
            if not raw.endswith(self.API_V1_PREFIX):
                raw = f"{raw}{self.API_V1_PREFIX}"
            return raw

        host = self.HOST
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        return f"http://{host}:{self.PORT}{self.API_V1_PREFIX}"

    def mask_sec_user_agent(self) -> str:
        """Safely mask contact details in User-Agent header for public display."""
        ua = self.SEC_USER_AGENT
        if not ua or not ua.strip():
            return "[NOT CONFIGURED]"

        def _mask_email(match: re.Match) -> str:
            user, domain = match.group(1), match.group(2)
            masked_user = user[0] + "***" if user else "***"
            parts = domain.split(".")
            tld = parts[-1] if len(parts) > 1 else "com"
            return f"{masked_user}@{parts[0][0]}***.{tld}"

        return re.sub(
            r"([a-zA-Z0-9_.+-]+)@([a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)",
            _mask_email,
            ua,
        )

    def validate_production_readiness(self) -> list[str]:
        """Inspect configuration for security vulnerabilities before production launch."""
        warnings: list[str] = []
        if self.APP_ENV == "production":
            if self.DEBUG:
                warnings.append("DEBUG mode is enabled in production environment.")
            cors_list = self.get_cors_origins()
            if "*" in cors_list and self.CORS_ALLOW_CREDENTIALS:
                warnings.append(
                    "CORS wildcard '*' is combined with allow_credentials=True."
                )
            if not self.SEC_USER_AGENT or not self.SEC_USER_AGENT.strip():
                warnings.append("SEC_USER_AGENT is not configured.")
            else:
                from backend.data.sec_client import is_placeholder_user_agent

                if is_placeholder_user_agent(self.SEC_USER_AGENT):
                    warnings.append(
                        "SEC_USER_AGENT contains an unconfigured placeholder identity."
                    )
        return warnings


def validate_startup_configuration(
    settings: Settings | None = None,
    strict_production: bool = True,
    check_writable_dirs: bool = True,
) -> dict[str, Any]:
    """Validate application configuration and runtime directories prior to startup.

    Args:
        settings: Optional Settings instance to validate.
        strict_production: If True, disallow dangerous development-only settings when
            APP_ENV == 'production'.
        check_writable_dirs: If True, ensure required runtime directories exist and are writable.

    Returns:
        dict[str, Any]: Validation summary including resolved paths and non-fatal warnings.

    Raises:
        StartupConfigurationError: When required configuration or runtime directories are invalid.
    """
    cfg = settings or get_settings()
    warnings: list[str] = []

    # 1. Production safety gates (prevent accidental dev settings in production)
    if cfg.APP_ENV == "production" and strict_production:
        if cfg.DEBUG:
            raise StartupConfigurationError(
                "Refusing to start in 'production' mode with DEBUG=True. "
                "Set DEBUG=False or switch APP_ENV=development."
            )
        cors_list = cfg.get_cors_origins()
        if "*" in cors_list and cfg.CORS_ALLOW_CREDENTIALS:
            raise StartupConfigurationError(
                "Refusing to start in 'production' mode with wildcard CORS '*' and "
                "CORS_ALLOW_CREDENTIALS=True. Configure explicit origins or disable credentials."
            )
        if cfg.resolve_db_path() == ":memory:":
            warnings.append(
                "Running in production mode with an in-memory SQLite database (:memory:); data will not persist."
            )

    # 2. Optional SEC User-Agent advisory
    if not cfg.SEC_USER_AGENT or not cfg.SEC_USER_AGENT.strip():
        warnings.append(
            "SEC_USER_AGENT is not configured. Offline workflows work, but live SEC EDGAR requests will be blocked."
        )
    else:
        from backend.data.sec_client import is_placeholder_user_agent

        if is_placeholder_user_agent(cfg.SEC_USER_AGENT):
            warnings.append(
                "SEC_USER_AGENT uses a placeholder identity. Set a genuine institutional contact in .env before live SEC calls."
            )

    # 2b. Disabled LLM provider advisory
    if str(cfg.LLM_PROVIDER).strip().lower() in ("disabled", "none", "unavailable"):
        warnings.append(
            "LLM_PROVIDER=disabled: generative AI synthesis is disabled; deterministic calculations, retrieval, verification, and pre-audited demo briefs remain operational."
        )

    # 3. Runtime paths and directory writability checks
    runtime_paths = cfg.resolve_runtime_paths()
    if check_writable_dirs:
        dirs_to_verify: list[tuple[str, Path]] = [
            ("log_dir", Path(runtime_paths["log_file_path"]).parent),
            ("filings_dir", Path(runtime_paths["filings_dir"])),
            ("embedding_index_dir", Path(runtime_paths["embedding_index_dir"])),
            ("bm25_index_dir", Path(runtime_paths["bm25_index_dir"])),
        ]
        db_path = runtime_paths["database_path"]
        if db_path != ":memory:":
            dirs_to_verify.append(("database_dir", Path(db_path).parent))

        for label, dir_path in dirs_to_verify:
            try:
                dir_path.mkdir(parents=True, exist_ok=True)
                probe = dir_path / ".finova_write_probe"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink(missing_ok=True)
            except OSError as exc:
                raise StartupConfigurationError(
                    f"Runtime directory '{label}' at '{dir_path}' is not writable: {exc}"
                ) from exc

    return {
        "valid": True,
        "environment": cfg.APP_ENV,
        "warnings": warnings,
        "paths": {k: str(v) for k, v in runtime_paths.items()},
    }


@lru_cache
def get_settings() -> Settings:
    """Retrieve cached application settings instance.

    Returns:
        Settings: Initialized settings populated from environment and defaults.
    """
    return Settings()
