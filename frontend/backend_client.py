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

    # 1. Try deep diagnostics endpoint
    try:
        with httpx.Client(timeout=timeout) as client:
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
            f"Connection timed out ({timeout}s) contacting {resolved.health_url}."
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
