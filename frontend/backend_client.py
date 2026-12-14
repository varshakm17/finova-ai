"""Finova AI — Unified Frontend Backend Client & URL Resolver.

Resolves and normalizes backend API endpoints across:
- Local Windows development (127.0.0.1 / localhost)
- Docker Compose service-name networking (http://backend:8000/api/v1)
- Custom remote deployment URLs

Guarantees trailing-slash normalization, eliminates duplicate /api/v1 prefix segments,
and provides unified, resilient health checking and request execution.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.utils.logger import get_logger
from config.settings import Settings, get_settings

logger = get_logger("backend_client")

DEFAULT_LOCAL_HOST = "127.0.0.1"
DEFAULT_LOCAL_PORT = 8000
DEFAULT_API_PREFIX = "/api/v1"
DEFAULT_CONNECT_TIMEOUT = 3.0
REMOTE_COLD_START_TIMEOUT = 65.0


def _read_streamlit_secret(key: str) -> str | None:
    """Safely inspect st.secrets without failing outside Streamlit or when unconfigured."""
    try:
        import streamlit as st

        secrets = getattr(st, "secrets", None)
        if secrets is not None and key in secrets:
            val = secrets.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
    except Exception:
        return None
    return None


def is_remote_backend(endpoints: BackendEndpoints) -> bool:
    """Return True when endpoints target a remote non-localhost deployment."""
    parsed = urlparse(endpoints.base_url)
    host = (parsed.hostname or "").strip().lower()
    if host in ("127.0.0.1", "localhost", "::1", ""):
        return False
    return endpoints.configured_from != "default" or parsed.scheme == "https"


@dataclass
class BackendEndpoints:
    """Resolved and normalized backend URL endpoints."""

    base_url: str  # Root URL (e.g. http://127.0.0.1:8000 or http://backend:8000)
    api_v1_url: str  # Versioned API root (e.g. http://127.0.0.1:8000/api/v1)
    health_url: (
        str  # Deep diagnostics endpoint (e.g. http://127.0.0.1:8000/api/v1/health)
    )
    root_health_url: (
        str  # Minimal root health endpoint (e.g. http://127.0.0.1:8000/health)
    )
    configured_from: str  # "environment", "settings", or "default"

    def endpoint(self, path: str) -> str:
        """Construct full URL for a specific endpoint path without duplicate /api/v1 segments."""
        clean_path = path.strip().lstrip("/")
        if clean_path.startswith("api/v1/"):
            clean_path = clean_path[len("api/v1/") :]
        elif clean_path == "api/v1":
            clean_path = ""

        if clean_path:
            return f"{self.api_v1_url}/{clean_path}"
        return self.api_v1_url

    def root_endpoint(self, path: str = "") -> str:
        """Construct full URL relative to base_url without api_v1 prefix."""
        clean_path = path.strip().lstrip("/")
        if clean_path:
            return f"{self.base_url}/{clean_path}"
        return self.base_url


def resolve_backend_endpoints(
    custom_url: str | None = None,
    settings: Settings | None = None,
) -> BackendEndpoints:
    """Resolve and normalize backend API connection URLs.

    Precedence:
    1. custom_url parameter (if passed)
    2. BACKEND_API_URL environment variable
    3. settings.BACKEND_API_URL (if configured in .env)
    4. Derived from settings.HOST and settings.PORT (default local development)

    Args:
        custom_url: Optional explicit backend URL to resolve.
        settings: Optional Settings instance.

    Returns:
        BackendEndpoints: Normalized URLs with base, api_v1, and health endpoints.
    """
    cfg = settings or get_settings()

    raw_url: str | None = None
    source = "default"

    if custom_url and custom_url.strip():
        raw_url = custom_url.strip()
        source = "custom_parameter"
    elif os.environ.get("BACKEND_API_URL") and os.environ["BACKEND_API_URL"].strip():
        raw_url = os.environ["BACKEND_API_URL"].strip()
        source = "environment"
    elif secret_url := _read_streamlit_secret("BACKEND_API_URL"):
        raw_url = secret_url
        source = "streamlit_secrets"
    elif cfg.BACKEND_API_URL and cfg.BACKEND_API_URL.strip():
        raw_url = cfg.BACKEND_API_URL.strip()
        source = "settings"
    else:
        host = cfg.HOST
        if host in ("0.0.0.0", "::"):
            host = DEFAULT_LOCAL_HOST
        port = cfg.PORT or DEFAULT_LOCAL_PORT
        raw_url = f"http://{host}:{port}{DEFAULT_API_PREFIX}"
        source = "default"

    # Normalize protocol & slashes
    clean_raw = raw_url.strip()
    if clean_raw.startswith("://") or clean_raw in ("http://", "https://"):
        raise ValueError(
            f"Invalid backend URL: '{raw_url}'. A valid hostname or IP address is required."
        )

    # Check scheme if explicitly specified
    if "://" in clean_raw:
        scheme_part = clean_raw.split("://", 1)[0].lower()
        if scheme_part not in ("http", "https"):
            raise ValueError(
                f"Invalid backend URL scheme: '{scheme_part}'. Only 'http' and 'https' are supported."
            )
        url = clean_raw.rstrip("/")
    else:
        url = f"http://{clean_raw.rstrip('/')}"

    parsed = urlparse(url)
    if not parsed.netloc or not parsed.hostname:
        raise ValueError(
            f"Invalid backend URL: '{raw_url}'. A valid hostname or IP address is required."
        )

    # Validate port range if specified
    try:
        port_num = parsed.port
        if port_num is not None and not (1 <= port_num <= 65535):
            raise ValueError(
                f"Invalid backend URL port: {port_num}. Port must be between 1 and 65535."
            )
    except ValueError as err:
        raise ValueError(
            f"Invalid backend URL: '{raw_url}'. Invalid port specification: {err}"
        ) from err

    # Detect if URL already includes /api/v1 (or variant)
    path = parsed.path.rstrip("/")
    if path.endswith("/api/v1"):
        base_path = path[: -len("/api/v1")]
        base_url = f"{parsed.scheme}://{parsed.netloc}{base_path}".rstrip("/")
        api_v1_url = f"{base_url}/api/v1"
    else:
        base_url = f"{parsed.scheme}://{parsed.netloc}{path}".rstrip("/")
        api_v1_url = f"{base_url}/api/v1"

    health_url = f"{api_v1_url}/health"
    root_health_url = f"{base_url}/health"

    return BackendEndpoints(
        base_url=base_url,
        api_v1_url=api_v1_url,
        health_url=health_url,
        root_health_url=root_health_url,
        configured_from=source,
    )


def check_backend_health(
    endpoints: BackendEndpoints | str,
    timeout: float = DEFAULT_CONNECT_TIMEOUT,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Inspect backend connectivity and return parsed diagnostics.

    Tries the versioned health diagnostics endpoint first (/api/v1/health),
    falling back to minimal root health endpoint (/health) if necessary.

    Args:
        endpoints: BackendEndpoints dataclass or raw URL string.
        timeout: Maximum seconds to wait before timing out.

    Returns:
        tuple[bool, dict | None, str | None]: (is_online, health_data, error_detail)
    """
    resolved = (
        endpoints
        if isinstance(endpoints, BackendEndpoints)
        else resolve_backend_endpoints(endpoints)
    )
    effective_timeout = (
        REMOTE_COLD_START_TIMEOUT
        if timeout == DEFAULT_CONNECT_TIMEOUT and is_remote_backend(resolved)
        else timeout
    )

    # 1. Try deep diagnostics endpoint
    try:
        with httpx.Client(timeout=effective_timeout) as client:
            resp = client.get(resolved.health_url)
            if resp.status_code == 200:
                data = resp.json()
                return True, data, None
            elif resp.status_code == 503:
                # Backend running but in degraded/unavailable state
                try:
                    return (
                        False,
                        resp.json(),
                        f"Service unavailable (HTTP 503): {resp.text}",
                    )
                except Exception:
                    return False, None, "Service unavailable (HTTP 503)"
            else:
                return (
                    False,
                    None,
                    f"Unexpected HTTP status {resp.status_code} from {resolved.health_url}",
                )
    except httpx.ConnectError:
        error_msg = (
            f"Connection refused to {resolved.base_url}. Ensure backend is running."
        )
    except httpx.TimeoutException:
        error_msg = (
            f"Connection timed out ({effective_timeout:.0f}s) contacting {resolved.health_url}."
        )
    except Exception as exc:
        error_msg = f"Health check failed: {exc}"

    # 2. Fallback to root /health
    try:
        with httpx.Client(timeout=min(timeout, 1.5)) as client:
            fallback_resp = client.get(resolved.root_health_url)
            if fallback_resp.status_code == 200:
                return True, fallback_resp.json(), None
    except Exception:
        pass

    return False, None, error_msg


def classify_verification_status(raw_status: str | None) -> dict[str, Any]:
    """Classify any verification status consistently without false positives.

    Ensures 'UNVERIFIED' or 'PARTIALLY_VERIFIED' is never treated as fully verified.
    """
    normalized = str(raw_status or "UNKNOWN").strip().upper()

    if normalized == "VERIFIED":
        return {
            "normalized": normalized,
            "is_fully_verified": True,
            "has_warnings": False,
            "is_rejected_or_unverified": False,
            "severity": "success",
            "summary": "All substantive financial claims and provenance checks passed verification.",
        }
    if normalized == "VERIFIED_WITH_WARNINGS":
        return {
            "normalized": normalized,
            "is_fully_verified": False,
            "has_warnings": True,
            "is_rejected_or_unverified": False,
            "severity": "warning",
            "summary": "Claims were verified with non-fatal operational or citation warnings.",
        }
    if normalized == "PARTIALLY_VERIFIED":
        return {
            "normalized": normalized,
            "is_fully_verified": False,
            "has_warnings": True,
            "is_rejected_or_unverified": False,
            "severity": "warning",
            "summary": "Only part of the substantive claims are supported; unsupported claims or provenance issues remain.",
        }
    if normalized in ("UNVERIFIED", "CONTRADICTED", "REJECTED", "INCONCLUSIVE", "UNKNOWN"):
        return {
            "normalized": normalized,
            "is_fully_verified": False,
            "has_warnings": False,
            "is_rejected_or_unverified": True,
            "severity": "error",
            "summary": "Financial claims could not be verified or failed anti-hallucination/provenance checks.",
        }
    return {
        "normalized": normalized,
        "is_fully_verified": False,
        "has_warnings": True,
        "is_rejected_or_unverified": True,
        "severity": "warning",
        "summary": f"Unrecognized verification status '{normalized}'; treat as unverified.",
    }


def extract_api_error_message(response: httpx.Response) -> str:
    """Extract a clean, user-friendly error message from an HTTP error response."""
    try:
        data = response.json()
        if isinstance(data, dict):
            msg = data.get("message") or data.get("detail")
            if isinstance(msg, list):
                parts = [
                    f"{'.'.join(str(x) for x in item.get('loc', []))}: {item.get('msg', '')}"
                    if isinstance(item, dict)
                    else str(item)
                    for item in msg
                ]
                return f"Validation error (HTTP {response.status_code}): {'; '.join(parts)}"
            if msg:
                return f"HTTP {response.status_code}: {msg}"
    except Exception:
        pass
    raw_text = (response.text or "").strip()
    snippet = raw_text[:200] + ("..." if len(raw_text) > 200 else "")
    return f"HTTP {response.status_code}: {snippet or 'Unexpected backend error.'}"


def fetch_diagnostics(
    endpoints: BackendEndpoints | str,
    timeout: float = 3.0,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Query /api/v1/diagnostics safely."""
    resolved = (
        endpoints
        if isinstance(endpoints, BackendEndpoints)
        else resolve_backend_endpoints(endpoints)
    )
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(resolved.endpoint("/diagnostics"))
            if resp.status_code == 200:
                return True, resp.json(), None
            return False, None, extract_api_error_message(resp)
    except httpx.ConnectError:
        return False, None, f"Backend unavailable at {resolved.base_url}."
    except httpx.TimeoutException:
        return False, None, f"Diagnostics request timed out after {timeout}s."
    except Exception as exc:
        return False, None, f"Diagnostics request failed: {exc}"


def submit_report_request(
    endpoints: BackendEndpoints | str,
    payload: dict[str, Any],
    timeout: float = 130.0,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Submit an autonomous research report generation request with complete error and response validation."""
    resolved = (
        endpoints
        if isinstance(endpoints, BackendEndpoints)
        else resolve_backend_endpoints(endpoints)
    )
    if not isinstance(payload, dict) or not str(payload.get("question", "")).strip():
        return False, None, "Invalid request: a non-empty research question is required."

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(resolved.endpoint("/reports/generate"), json=payload)
    except httpx.ConnectError:
        return (
            False,
            None,
            f"Backend unavailable at {resolved.base_url}. Start the FastAPI server before generating reports.",
        )
    except httpx.TimeoutException:
        return (
            False,
            None,
            f"Connection timed out after {timeout:.0f}s while generating the report. "
            "The backend may still be processing; check Historical Research Briefs shortly.",
        )
    except Exception as exc:
        return False, None, f"Error communicating with backend API: {exc}"

    if resp.status_code != 200:
        return False, None, extract_api_error_message(resp)

    try:
        data = resp.json()
    except ValueError:
        return False, None, "Backend returned invalid JSON for report generation response."

    if not isinstance(data, dict) or not data.get("report_id"):
        return False, None, "Incomplete report response received from backend (missing report_id)."

    rep_obj = data.get("report") or {}
    md_text = data.get("markdown_content") or rep_obj.get("markdown_content") or ""
    if not str(md_text).strip() and not rep_obj.get("sections"):
        return (
            False,
            data,
            "Report response is incomplete (no Markdown content or sections returned).",
        )

    return True, data, None


def list_reports(
    endpoints: BackendEndpoints | str,
    ticker: str | None = None,
    timeout: float = 10.0,
) -> tuple[bool, list[dict[str, Any]], str | None]:
    """Retrieve stored research briefs safely."""
    resolved = (
        endpoints
        if isinstance(endpoints, BackendEndpoints)
        else resolve_backend_endpoints(endpoints)
    )
    params = {"ticker": ticker.strip().upper()} if ticker and ticker.strip() else {}
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(resolved.endpoint("/reports"), params=params)
            if resp.status_code == 200:
                payload = resp.json()
                return True, payload if isinstance(payload, list) else [], None
            return False, [], extract_api_error_message(resp)
    except httpx.ConnectError:
        return False, [], f"Backend unavailable at {resolved.base_url}."
    except httpx.TimeoutException:
        return False, [], f"Timed out listing reports after {timeout}s."
    except Exception as exc:
        return False, [], f"Unable to load historical reports: {exc}"


def fetch_report(
    endpoints: BackendEndpoints | str,
    report_id: str,
    timeout: float = 10.0,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Fetch a stored financial research report by report_id safely."""
    resolved = (
        endpoints
        if isinstance(endpoints, BackendEndpoints)
        else resolve_backend_endpoints(endpoints)
    )
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(resolved.endpoint(f"/reports/{report_id}"))
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and data.get("report_id"):
                    return True, data, None
                return False, None, "Incomplete report payload returned by backend."
            return False, None, extract_api_error_message(resp)
    except httpx.ConnectError:
        return False, None, f"Backend unavailable at {resolved.base_url}."
    except httpx.TimeoutException:
        return False, None, f"Timed out fetching report '{report_id}' after {timeout}s."
    except Exception as exc:
        return False, None, f"Unable to load report '{report_id}': {exc}"


def fetch_backend_readiness(
    endpoints: BackendEndpoints | str,
    timeout: float = DEFAULT_CONNECT_TIMEOUT,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Query /api/v1/health/ready and distinguish alive-but-not-ready from unreachable.

    Returns:
        tuple[bool, dict | None, str | None]: (is_ready, readiness_data, error_detail)
            - On HTTP 200 with valid JSON: (bool(data.get("ready", True)), data, None)
            - On HTTP 503 with valid JSON: (False, data, "Service not ready (HTTP 503)")
            - On connection failure, timeout, or invalid response: (False, None, reason)
    """
    resolved = (
        endpoints
        if isinstance(endpoints, BackendEndpoints)
        else resolve_backend_endpoints(endpoints)
    )
    effective_timeout = (
        REMOTE_COLD_START_TIMEOUT
        if timeout == DEFAULT_CONNECT_TIMEOUT and is_remote_backend(resolved)
        else timeout
    )
    ready_url = resolved.endpoint("/health/ready")
    try:
        with httpx.Client(timeout=effective_timeout) as client:
            resp = client.get(ready_url)
    except httpx.ConnectError:
        return (
            False,
            None,
            f"Connection refused to {resolved.base_url}. Ensure backend is running.",
        )
    except httpx.TimeoutException:
        return (
            False,
            None,
            f"Readiness probe timed out ({effective_timeout:.0f}s) contacting {ready_url}.",
        )
    except Exception as exc:
        return False, None, f"Readiness probe failed: {exc}"

    if resp.status_code in (200, 503):
        try:
            data = resp.json()
        except ValueError:
            return (
                False,
                None,
                f"Readiness endpoint returned invalid JSON (HTTP {resp.status_code}).",
            )
        if not isinstance(data, dict):
            return (
                False,
                None,
                f"Readiness endpoint returned non-object payload (HTTP {resp.status_code}).",
            )
        if resp.status_code == 200:
            is_ready = bool(data.get("ready", True))
            err = None if is_ready else "Backend reported not ready for workloads."
            return is_ready, data, err
        return False, data, "Backend process is alive but not ready for workloads (HTTP 503)."

    return False, None, extract_api_error_message(resp)


def _describe_degraded_dependencies(readiness_dict: dict[str, Any]) -> list[str]:
    """Extract human-readable optional dependency notes from /health/ready payload."""
    notes: list[str] = []
    opt = readiness_dict.get("optional_dependencies")
    if isinstance(opt, dict):
        llm = opt.get("llm_provider")
        if isinstance(llm, dict) and str(llm.get("status", "")).lower() not in (
            "",
            "healthy",
            "ready",
            "ok",
        ):
            notes.append(f"LLM: {llm.get('status')}")
        sec = opt.get("sec_client")
        if isinstance(sec, dict) and not sec.get("user_agent_valid", True):
            notes.append("SEC User-Agent needs configuration for live filings")
    checks = readiness_dict.get("checks")
    if isinstance(checks, dict):
        cfg = checks.get("configuration")
        if isinstance(cfg, dict) and cfg.get("warnings"):
            notes.append(f"{len(cfg['warnings'])} config warning(s)")
    return notes


def _describe_blocking_checks(readiness_dict: dict[str, Any]) -> list[str]:
    """Extract mandatory check failure summaries from /health/ready payload."""
    issues: list[str] = []
    checks = readiness_dict.get("checks")
    if not isinstance(checks, dict):
        return issues
    cfg = checks.get("configuration")
    if isinstance(cfg, dict) and cfg.get("valid") is False:
        issues.append(cfg.get("error") or "Invalid runtime configuration")
    db = checks.get("database")
    if isinstance(db, dict) and (
        str(db.get("status", "")).lower() != "healthy" or db.get("schema_compatible") is False
    ):
        issues.append(
            f"Database status={db.get('status', 'unknown')}, schema_compatible={db.get('schema_compatible')}"
        )
    vec = checks.get("vector_index")
    if isinstance(vec, dict):
        if vec.get("dense_valid") is False:
            issues.append(f"Dense index: {vec.get('dense_status', 'invalid')}")
        if vec.get("sparse_valid") is False:
            issues.append(f"Sparse index: {vec.get('sparse_status', 'invalid')}")
    return issues


def summarize_dashboard_runtime_status(
    is_online: bool,
    health_data: dict[str, Any] | None,
    readiness_data: dict[str, Any] | None = None,
    health_error: str | None = None,
    readiness_error: str | None = None,
) -> dict[str, Any]:
    """Build an accurate operational status summary from live health and readiness payloads.

    Clearly separates process liveness, workload readiness, optional dependency
    degradation, unavailable backend, and unknown/missing readiness state — without
    conflating runtime status with claim-level financial report verification.
    """
    health_dict = health_data if isinstance(health_data, dict) else None
    readiness_dict = readiness_data if isinstance(readiness_data, dict) else None

    version = str(
        (health_dict or {}).get("version")
        or (readiness_dict or {}).get("version")
        or "unknown"
    )
    environment = str(
        (health_dict or {}).get("environment")
        or (readiness_dict or {}).get("environment")
        or "unknown"
    )
    uptime = (health_dict or {}).get("uptime_seconds")
    operational_note = (
        "Operational runtime readiness covers API, SQLite schema, and index health — "
        "separate from financial report claim verification."
    )

    # 1. Completely unreachable or failed without any HTTP JSON payload
    if not is_online and readiness_dict is None and health_dict is None:
        return {
            "state": "unavailable",
            "headline": "Backend Unavailable",
            "sidebar_label": "Backend: Offline",
            "badge_class": "badge-offline",
            "process_alive": False,
            "ready_for_workloads": False,
            "version": version,
            "environment": environment,
            "uptime_seconds": uptime,
            "summary": health_error or readiness_error or "Backend service is unreachable.",
            "operational_note": operational_note,
        }

    raw_ready_state = (
        str(readiness_dict.get("readiness_state") or "").strip().upper()
        if readiness_dict
        else ""
    )
    ready_flag = readiness_dict.get("ready") if readiness_dict else None
    overall_health = str((health_dict or {}).get("overall_status") or "").strip().lower()

    # 2. Process alive (responded HTTP 200/503), but failing mandatory readiness checks
    if (
        raw_ready_state == "NOT_READY"
        or ready_flag is False
        or (not is_online and (readiness_dict is not None or health_dict is not None))
    ):
        issues = _describe_blocking_checks(readiness_dict or {})
        detail = (
            "; ".join(issues)
            if issues
            else (readiness_error or health_error or "Mandatory readiness checks failed.")
        )
        return {
            "state": "not_ready",
            "headline": "Alive — Not Ready",
            "sidebar_label": "Backend: Alive (Not Ready)",
            "badge_class": "badge-offline",
            "process_alive": True,
            "ready_for_workloads": False,
            "version": version,
            "environment": environment,
            "uptime_seconds": uptime,
            "summary": detail,
            "operational_note": operational_note,
        }

    # 3. Ready for workloads, with optional dependencies degraded
    if raw_ready_state == "READY_DEGRADED" or (
        raw_ready_state in ("", "READY") and overall_health == "degraded"
    ):
        degraded_notes = _describe_degraded_dependencies(readiness_dict or {})
        detail = (
            f"Core storage & config ready; optional degraded ({', '.join(degraded_notes)})."
            if degraded_notes
            else "Core storage & config ready; one or more optional dependencies are degraded."
        )
        return {
            "state": "ready_degraded",
            "headline": "Ready (Optional Degraded)",
            "sidebar_label": "Backend: Ready (Degraded)",
            "badge_class": "badge-planned",
            "process_alive": True,
            "ready_for_workloads": True,
            "version": version,
            "environment": environment,
            "uptime_seconds": uptime,
            "summary": detail,
            "operational_note": operational_note,
        }

    # 4. Fully ready and healthy
    if raw_ready_state == "READY" or ready_flag is True:
        return {
            "state": "healthy_ready",
            "headline": "Healthy & Ready",
            "sidebar_label": "Backend: Healthy & Ready",
            "badge_class": "badge-active",
            "process_alive": True,
            "ready_for_workloads": True,
            "version": version,
            "environment": environment,
            "uptime_seconds": uptime,
            "summary": "API process is alive; configuration, SQLite schema, and index checks passed.",
            "operational_note": operational_note,
        }

    # 5. Backend responded, but readiness endpoint data is absent or lacks explicit state
    return {
        "state": "readiness_unknown",
        "headline": "Readiness Unknown",
        "sidebar_label": "Backend: Alive (Readiness Unknown)",
        "badge_class": "badge-planned",
        "process_alive": True,
        "ready_for_workloads": None,
        "version": version,
        "environment": environment,
        "uptime_seconds": uptime,
        "summary": readiness_error
        or "Backend process responded, but live readiness state could not be confirmed.",
        "operational_note": operational_note,
    }

