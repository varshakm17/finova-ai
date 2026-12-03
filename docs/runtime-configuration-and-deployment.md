# Finova AI — Runtime Configuration and Deployment Guide

## Overview

This guide provides definitive instructions for configuring, deploying, operating, and troubleshooting **Finova AI — Multi-Agent Financial Research and Intelligence System** across local development environments (Windows 11 / Linux / macOS) and containerized production environments (Docker & Docker Compose).

---

## 1. Environment Architecture & Configuration Management

Finova AI employs a centralized, type-safe configuration system managed by Pydantic Settings (`config/settings.py`). All configuration is loaded from environment variables or a local `.env` file with strict validation and safe development defaults.

### Key Environment Variables

| Variable | Default (Local) | Docker Default | Description |
|---|---|---|---|
| `APP_ENV` | `development` | `production` | Deployment mode (`development`, `staging`, `production`) |
| `DEBUG` | `true` | `false` | Verbose debug logging |
| `HOST` | `127.0.0.1` | `0.0.0.0` | Backend API listen address |
| `PORT` | `8000` | `8000` | Backend API host published port (container listens on 8000) |
| `FRONTEND_PORT` | `8501` | `8501` | Streamlit UI host published port (container listens on 8501) |
| `BACKEND_API_URL` | `http://127.0.0.1:8000/api/v1` | `http://backend:8000/api/v1` | Backend URL used by Streamlit frontend |
| `SEC_USER_AGENT` | `""` *(Unset)* | `""` *(Unset)* | Identity declaration for SEC EDGAR (`AppName/Version (admin@org.com)`) |
| `CORS_ORIGINS` | `http://localhost:8501,...` | `http://localhost:8501,...` | Allowed CORS origins (comma-separated or JSON list) |
| `CORS_ALLOW_CREDENTIALS` | `true` | `true` | Allow credentials in CORS (coerced to False if wildcard `*` origin is used) |
| `DATABASE_URL` | `sqlite:///./finova.db` | `sqlite:////app/data/finova.db` | SQLite database connection string |
| `DATABASE_WAL_MODE` | `true` | `true` | Enable SQLite Write-Ahead Logging (WAL) for concurrency |
| `DATABASE_BUSY_TIMEOUT_MS`| `30000` | `30000` | SQLite lock wait timeout in milliseconds (30s) |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | `http://host.docker.internal:11434` | Local Ollama LLM provider URL |
| `OLLAMA_MODEL` | `qwen2.5:3b` | `qwen2.5:3b` | Primary LLM model for CPU-efficient inference |
| `MAX_REQUEST_BODY_BYTES` | `10485760` (10MB) | `10485760` (10MB) | Maximum request body payload limit enforced at ASGI layer |

---

## 2. SEC EDGAR Fair Access Policy & Identity Compliance

The U.S. Securities and Exchange Commission (SEC) strictly enforces its Fair Access Policy:
- Every request must include a custom User-Agent in the exact format: `SampleCompany AdminContact@<sample company domain>.com`.
- Generic or placeholder identities (such as `contact@example.com`, `user@test.com`, `samplecompany.com`, or empty values) are rejected immediately by SEC servers with HTTP 403 Forbidden.

### Finova AI Identity Enforcement Rules
1. **No Dummy Defaults:** The default configuration for `SEC_USER_AGENT` is empty (`""`).
2. **Offline Startup & Testing:** Application startup and offline test suites execute cleanly without requiring a configured SEC identity.
3. **Outbound Guardrails:** Live outbound calls to `data.sec.gov` or `www.sec.gov` strictly validate `SEC_USER_AGENT`. If unconfigured or containing placeholder domains (`example.com`, `domain.com`, `test.com`), an explicit `SECConfigurationError` is raised with actionable guidance.
4. **Privacy Protection:** The `/api/v1/health` endpoint and all system logs automatically mask contact email addresses (e.g. `r***@f***.org`) via `SensitiveDataFilter`.

To configure your identity:
```env
SEC_USER_AGENT=FinovaAI-Research/1.0.0 (research-team@yourorganization.org)
```

---

## 3. ASGI Layer Request Payload Size Enforcement

Finova AI implements request-body size enforcement at the ASGI level via `backend/api/middleware.py`:
- **Limit:** Configurable via `MAX_REQUEST_BODY_BYTES` (default: 10 MB / 10,485,760 bytes).
- **Upfront Header Validation:** Inspects `Content-Length`. Requests declaring values exceeding the limit are rejected immediately with HTTP 413 Payload Too Large. Malformed or negative headers are rejected with HTTP 400 Bad Request.
- **Dynamic Stream Counting:** For chunked (`Transfer-Encoding: chunked`) or streamed requests where `Content-Length` is omitted or spoofed, the middleware wraps the ASGI `receive` callable, counting received bytes on the fly.
- **Memory Safety:** Streaming bytes are never buffered indefinitely in memory. As soon as received bytes exceed `MAX_REQUEST_BODY_BYTES`, the stream is halted and HTTP 413 is returned.
- **Downstream Protection:** Rejected requests never execute downstream route handlers.

---

## 4. Local Deployment (Windows 11 / Linux / macOS)

### Prerequisites
- Python 3.11.x installed (`python --version`)
- Git (`git --version`)
- Ollama installed locally (optional, fallback deterministic templates operate if Ollama is absent)

### Step-by-Step Setup

1. **Clone and Navigate:**
   ```bash
   git clone https://github.com/varshakm17/finova-ai.git
   cd finova-ai
   ```

2. **Create Virtual Environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. **Install Dependencies:**
   ```powershell
   pip install --upgrade pip
   pip install -r requirements.lock
   pip install -r requirements-dev.txt
   ```

4. **Configure Environment:**
   ```powershell
   cp .env.example .env
   # Edit .env and supply your genuine SEC_USER_AGENT
   ```

5. **Initialize Database & Verify Indexes (Non-Destructive):**
   ```powershell
   .\.venv\Scripts\python.exe -c "from backend.data.storage import init_db; db = init_db(); print(db.check_integrity())"
   ```

6. **Validate Configuration & Local Runtime Readiness:**
   ```powershell
   .\.venv\Scripts\python.exe -c "from config.settings import validate_startup_configuration; print(validate_startup_configuration())"
   .\.venv\Scripts\python.exe evaluation/deployment_smoke_tests.py --mode local
   ```

7. **Start Backend API:**
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
   ```
   *(In production mode, set `APP_ENV=production` and `DEBUG=False`, and omit `--reload`.)*

8. **Start Frontend Assistant (in separate terminal):**
   ```powershell
   .\.venv\Scripts\Activate.ps1
   streamlit run frontend/app.py --server.port 8501
   ```

9. **Verify System Health & Diagnostics:**
   - Process Liveness: [http://127.0.0.1:8000/api/v1/health/live](http://127.0.0.1:8000/api/v1/health/live)
   - Workload Readiness: [http://127.0.0.1:8000/api/v1/health/ready](http://127.0.0.1:8000/api/v1/health/ready)
   - Safe Diagnostics: [http://127.0.0.1:8000/api/v1/diagnostics](http://127.0.0.1:8000/api/v1/diagnostics)
   - Subsystem Health: [http://127.0.0.1:8000/api/v1/health](http://127.0.0.1:8000/api/v1/health)
   - Backend Docs: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
   - Frontend UI: [http://localhost:8501](http://localhost:8501)

10. **Run Offline Test Suites:**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/test_storage_and_index_lifecycle.py tests/test_session19_operational_readiness.py -v
   .\.venv\Scripts\python.exe -m pytest tests -q
   ```

---

## 5. Docker & Docker Compose Deployment

The Docker setup encapsulates the FastAPI backend and Streamlit frontend in hardened, unprivileged container environments.

```
                          +-------------------------------------------------+
                          |             Docker Bridge Network               |
                          |                                                 |
  User Browser ---------> |  [Frontend: 8501]                               |
                          |        |                                        |
                          |        | (BACKEND_API_URL=http://backend:8000)  |
                          |        v                                        |
  User / API  ----------> |  [Backend: 8000]                                |
                          |        |                                        |
                          |        +--> [Shared Volume: /app/data]          |
                          |        |    - finova.db (WAL mode)              |
                          |        |    - sec_filings/                      |
                          |        v                                        |
  Host Ollama <-----------+-- host.docker.internal:11434                    |
                          +-------------------------------------------------+
```

### 5.1 Host System Prerequisites (Windows 11 Baseline)

To run the containerized Finova AI stack on Windows 11, the host machine must satisfy the following baseline specifications:

| Component | Minimum Requirement | Recommended Specification |
|---|---|---|
| **Operating System** | Windows 11 64-bit (Build 22000+) Home, Pro, or Enterprise | Windows 11 Pro 64-bit with WSL 2 |
| **Virtualization** | Hardware Virtualization (VT-x / AMD-V) enabled in BIOS/UEFI | Enabled |
| **WSL 2 Subsystem** | WSL 2 Linux kernel installed (`wsl --status`) | Ubuntu or Debian distro installed |
| **Container Engine** | Docker Desktop 4.x+ for Windows with WSL 2 backend | Docker Desktop 4.35+ |
| **Memory (RAM)** | 16 GB Physical RAM (allocated: 4 GB+ to WSL 2 engine) | 16 GB+ |
| **Available Storage** | 20 GB free disk space on system drive | 30 GB+ SSD |
| **Compute Type** | CPU-only laptop execution supported (no discrete GPU required) | Multi-core x86_64 CPU |

### 5.2 Docker Desktop for Windows Installation & WSL 2 Setup

If Docker is not currently installed on the host system:

1. **Verify or Install WSL 2:**
   Open PowerShell as Administrator and run:
   ```powershell
   wsl --install --no-distribution
   wsl --status
   ```
   Ensure `Default Version: 2` is reported. If no Linux distribution exists, install Ubuntu:
   ```powershell
   wsl --install -d Ubuntu
   ```

2. **Download & Install Docker Desktop:**
   - Download the official installer from [Docker Desktop for Windows](https://www.docker.com/products/docker-desktop/).
   - During installation, ensure the option **"Use WSL 2 instead of Hyper-V"** is checked.
   - Restart the machine if prompted.

3. **Configure Docker Desktop Settings:**
   - Open Docker Desktop.
   - Navigate to **Settings > General** and verify **"Use the WSL 2 based engine"** is enabled.
   - Navigate to **Settings > Resources > WSL Integration** and enable integration with your default WSL 2 distribution.
   - Optional: Limit WSL 2 memory consumption to prevent host laptop memory pressure by creating `%USERPROFILE%\.wslconfig`:
     ```ini
     [wsl2]
     memory=6GB
     processors=4
     ```

4. **Verify Docker Installation in PowerShell:**
   ```powershell
   docker --version
   docker compose version
   docker info
   docker context ls
   ```

### 5.3 Environment Configuration & SEC Identity Setup

Before building or launching containers:

1. **Create Container Environment File:**
   Copy the Docker Compose template:
   ```powershell
   copy .env.docker.example .env
   ```

2. **Configure SEC Regulatory Identity:**
   Edit `.env` and provide a genuine researcher or institutional identity adhering to the SEC EDGAR fair-access policy (`SampleCompany AdminContact@<sample company domain>.com`):
   ```env
   SEC_USER_AGENT=FinovaAI-Research/1.0.0 (researcher@myorganization.org)
   ```
   > [!IMPORTANT]
   > Do not use placeholder emails (such as `contact@example.com` or `user@test.com`). Live SEC EDGAR queries will be rejected with HTTP 403 Forbidden.

3. **Review Configurable Host Port Bindings:**
   The container stack listens internally on standard ports (backend: 8000, frontend: 8501). Host published ports can be modified in `.env` to avoid host port collisions:
   ```env
   PORT=8000
   FRONTEND_PORT=8501
   ```

### 5.4 Build, Container Startup & Health Verification Commands

1. **Build Container Images (Clean Build):**
   ```bash
   docker compose build --no-cache
   ```

2. **Start Services in Detached Mode:**
   ```bash
   docker compose up -d
   ```

3. **Inspect Running Containers & Startup Logs:**
   ```bash
   docker compose ps
   docker compose logs --no-color
   ```

4. **Verify Health Endpoints from Host Browser or CLI:**
   - **FastAPI Backend Health:**
     ```powershell
     curl -f http://localhost:8000/api/v1/health
     ```
     Expected JSON response: `{"status": "healthy", ...}`.
   - **Streamlit Frontend Health:**
     ```powershell
     curl -f http://localhost:8501/_stcore/health
     ```
     Expected HTTP status: `200 OK`.
   - **Interactive Frontend UI:** Open `http://localhost:8501` in your web browser.
   - **Interactive API Documentation:** Open `http://localhost:8000/docs`.

5. **Execute Automated Deployment Acceptance Suite:**
   ```powershell
   python evaluation/docker_acceptance.py
   # Or via the unified smoke test runner:
   python evaluation/deployment_smoke_tests.py --mode docker
   ```

6. **Scoped Project Teardown (Preserving Persistent Data):**
   ```bash
   docker compose down
   ```
   > [!WARNING]
   > Do not pass `-v` or `--volumes` during normal teardown unless you explicitly intend to delete the persistent SQLite database and indexed filings.

### 5.5 Compose Project Isolation & Resource Boundaries

- **No Fixed Container Names:** Explicit `container_name` declarations are omitted from `docker-compose.yml`. Standard deployments use the default directory project name (`finova-ai`).
- **Acceptance Isolation:** The automated acceptance test runner (`evaluation/docker_acceptance.py`) instantiates isolated UUID-based project identifiers (`finova-acc-<uuid>`).
- **Resource Boundary:** Test teardown targets only the isolated project (`docker compose -p <project> down -v`). Destructive global operations (such as `docker system prune` or global volume removal) are strictly prohibited.

### 5.6 Acceptance Verification Suite Gates

When Docker is available, `evaluation/docker_acceptance.py` evaluates **16 discrete check results** structured across **12 functional operational stages**. The suite enforces **15 mandatory deployment gates** (all 15 must evaluate to `PASS` for deployment verification; any failure or prerequisite absence causes an immediate halt or failure with exit codes 1 or 2) and **1 informational telemetry check** (capturing container CPU and RAM usage):

| # | Check Result Identifier (`name`) | Functional Stage | Gate Classification | Evaluation Target & Verification Objective |
|---|---|---|:---:|---|
| 1 | `docker_cli_availability` | 1. Host Prerequisites | **Mandatory** | Discovers and verifies the Docker CLI executable path (supporting automated fallback discovery on Windows in `%LOCALAPPDATA%` and `%ProgramFiles%`). |
| 2 | `docker_daemon_connectivity` | 1. Host Prerequisites | **Mandatory** | Confirms an active, responsive Docker engine daemon via `docker info`. Cleanly SKIPPED if daemon is unreachable. |
| 3 | `docker_host_port_validation` | 2. Host Port Validation | **Mandatory** | Validates port ranges (1–65535), detects collisions, and verifies local socket availability for backend and frontend ports. |
| 4 | `docker_sec_identity_validation` | 3. SEC Identity Validation | **Mandatory** | Validates `SEC_USER_AGENT` compliance with SEC Fair Access policy (strictly rejecting empty or placeholder identities). Diagnostic output masks contact emails. |
| 5 | `docker_compose_config_validation` | 4. Compose Syntax & Config | **Mandatory** | Validates `docker-compose.yml` multi-service syntax with isolated project scope and dynamic environment variable bindings. |
| 6 | `docker_build_backend_image` | 5. Multi-Stage Container Builds | **Mandatory** | Builds production backend image (`Dockerfile.backend`) with pinned lockfile dependencies. |
| 7 | `docker_build_frontend_image` | 5. Multi-Stage Container Builds | **Mandatory** | Builds production frontend image (`Dockerfile.frontend`) with pinned lockfile dependencies. |
| 8 | `docker_container_startup` | 6. Isolated Container Startup | **Mandatory** | Launches project containers in detached mode under an isolated UUID project identifier (`finova-acc-<uuid>`). |
| 9 | `docker_backend_health_check` | 7. Service Health Probes | **Mandatory** | Probes `http://127.0.0.1:<PORT>/api/v1/health` with retry polling, asserting HTTP 200 OK and healthy subsystem status. |
| 10 | `docker_frontend_health_check` | 7. Service Health Probes | **Mandatory** | Probes `http://127.0.0.1:<FRONTEND_PORT>/_stcore/health` with retry polling, asserting HTTP 200 OK. |
| 11 | `docker_backend_non_root_execution` | 8. Non-Root Security | **Mandatory** | Inspects numeric UID (`id -u`) inside backend container; asserts strictly unprivileged UID 1000 (`appuser`), failing on UID 0 (root). |
| 12 | `docker_frontend_non_root_execution` | 8. Non-Root Security | **Mandatory** | Inspects numeric UID (`id -u`) inside frontend container; asserts strictly unprivileged UID 1000 (`appuser`), failing on UID 0 (root). |
| 13 | `docker_frontend_backend_connectivity` | 9. Internal Network Connectivity | **Mandatory** | Probes internal Docker bridge network from frontend container to `http://backend:8000/api/v1/health`, validating `BACKEND_API_URL` and internal DNS resolution. |
| 14 | `docker_data_volume_persistence` | 10. Volume Data Persistence | **Mandatory** | Writes cryptographic marker (`acc_persist_<uuid>`), restarts backend container, waits for health recovery, and asserts exact byte-level SQLite data retention. |
| 15 | `docker_resource_usage` | 11. Container Observability | **Informational** | Captures container CPU% and memory utilization metrics (`docker stats --no-stream`) prior to teardown. Non-blocking telemetry check (`is_mandatory=False`). |
| 16 | `docker_environment_cleanup` | 12. Guaranteed Scoped Teardown | **Mandatory** | Executes `docker compose -p <project> down -v` in a `finally` block; strictly asserts clean container and volume teardown without impacting external Docker resources. |

#### Architectural Reconciliation of Gate Groupings

The taxonomy above reconciles previous documentation references that described 12 deployment stages or 14 enumerated checkpoints:
- **12 Functional Stages:** Grouping related checks by operational domain yields 12 stages (Prerequisites, Ports, SEC Identity, Compose Config, Builds, Startup, Health Probes, Non-Root Security, Internal Networking, Persistence, Observability, and Teardown).
- **Grouped Check Categories:** Four of the 12 stages evaluate two distinct services or functions:
  - *Stage 1 (Host Prerequisites):* Evaluates both CLI availability (`docker_cli_availability`) and daemon connectivity (`docker_daemon_connectivity`).
  - *Stage 5 (Multi-Stage Builds):* Evaluates backend image build (`docker_build_backend_image`) and frontend image build (`docker_build_frontend_image`).
  - *Stage 7 (Service Health Probes):* Evaluates backend health endpoint (`docker_backend_health_check`) and frontend health endpoint (`docker_frontend_health_check`).
  - *Stage 8 (Non-Root Security):* Evaluates backend container UID (`docker_backend_non_root_execution`) and frontend container UID (`docker_frontend_non_root_execution`).
- **16 Emitted Results:** In a complete end-to-end acceptance run, the runner outputs exactly 16 discrete result items.
- **15 Mandatory Gates vs 1 Informational:** Exactly 15 gates are classified as `is_mandatory=True`. Only `docker_resource_usage` is classified as `is_mandatory=False` (observability telemetry).

### 5.7 Historical Baseline vs. Current Acceptance Verification

Earlier baselines in Session 17/17.1 established initial Docker compose and host integration metrics on Windows 11. In the current operational-readiness baseline, run these reproducible checks directly:

- **Offline Unit & Operational Suite:** `.\.venv\Scripts\python.exe -m pytest tests -q -rs` (live SEC EDGAR tests in `tests/integration/test_live_sec_pipeline.py` remain skipped unless `--run-live-sec` is supplied)
- **Focused Schema, Read-Only Preflight & Lifecycle Suites:**
  - `.\.venv\Scripts\python.exe -m pytest tests/test_session19_2_readonly_preflight.py tests/test_session19_1_cleanup.py tests/test_storage_and_index_lifecycle.py tests/test_session19_operational_readiness.py -v`
- **Static, Local & Docker Acceptance:**
  - `.\.venv\Scripts\python.exe evaluation/deployment_smoke_tests.py --mode static` (`10` checks)
  - `.\.venv\Scripts\python.exe evaluation/deployment_smoke_tests.py --mode local` (`8` checks; expects running backend on configured `HOST:PORT` for `backend_http_health`)
  - `.\.venv\Scripts\python.exe evaluation/deployment_smoke_tests.py --mode docker` (`16` checks across `12` stages; reports `NOT_VERIFIED` if Docker daemon is absent)

> [!NOTE]
> In environments without Docker CLI or a running Docker daemon, live Docker acceptance checks report `SKIPPED` with overall state `NOT_VERIFIED` (exit code 2). This prevents false deployment certifications. In offline test environments, the frontend-to-backend probe script is independently compiled and executed against simulated responses and standalone HTTP subprocesses in `tests/test_docker_acceptance.py`. Live internal Docker network verification occurs exclusively when the container suite is launched on a host with an active Docker daemon. Furthermore, live SEC EDGAR network queries remain separately gated and are never triggered during offline test runs or Docker health probes.

### 5.8 Container Security & Non-Root Execution

Both `Dockerfile.backend` and `Dockerfile.frontend` enforce unprivileged execution:
- **Dedicated Application User:** Creates user `appuser` with explicit UID `1000` and GID `1000`.
- **Directory Ownership:** Pre-creates `/app/data`, `/app/datasets/filings`, `/app/datasets/indexes`, `/app/logs`, and `/app/reports` with ownership assigned to `appuser:appuser`.
- **User Instruction:** Enforces `USER appuser` prior to exposing ports or declaring runtime entrypoints.
- **No Secret Baking:** Build context excludes `.env`, `*.db`, `*.sqlite*`, and credentials via `.dockerignore`.
- **Unprivileged Ports:** Exposed ports 8000 and 8501 are non-privileged (> 1024).

### 5.9 SQLite, Vector Index & Log Persistence (Volume Management)

- **Named Volume Topology (`docker-compose.yml`):**
  - `finova_data` -> `/app/data` (SQLite WAL database `sqlite:////app/data/finova.db`)
  - `finova_filings` -> `/app/datasets/filings` (cached statutory SEC filing HTML files)
  - `finova_indexes` -> `/app/datasets/indexes` (dense FAISS/NumPy vectors, `index_meta.json`, and sparse BM25 corpus under `/app/datasets/indexes/bm25`)
  - `finova_logs` -> `/app/logs` (rotating application logs)
- **Single-Writer SQLite Discipline:** Do not run multiple backend containers writing to the same SQLite volume simultaneously.
- **Write-Ahead Logging:** `DATABASE_WAL_MODE=True` ensures concurrent read/write safety within the single backend container.
- **Graceful Shutdown & Restart Survival:** `stop_grace_period: 15s` and `docker compose down` (without `-v`) preserve all SQLite data, filings, and indexes across restarts.
- **Container Readiness Healthcheck:** Backend runs `curl -f http://localhost:8000/api/v1/health/ready`, failing closed (`503`) if configuration, database schema/integrity, or vector/BM25 indexes are corrupt/incompatible.

### 5.10 Known Limitations & Operational Constraints

1. **CPU-Only Execution:** Finova AI embeddings (`all-MiniLM-L6-v2`) and cross-encoder reranking (`ms-marco-MiniLM-L-6-v2`) execute purely on CPU. Vector indexing and search are optimized with FAISS CPU and numpy; GPU acceleration is neither required nor enabled in the default containers.
2. **Container Memory Footprint:** The combined container stack requires ~2.5 GB to 3.5 GB of RAM under active multi-agent research operations. On Windows 11 with WSL 2, ensure `.wslconfig` allocates at least 4 GB to the WSL 2 virtual machine.
3. **Local Deployment Scope:** Finova AI container deployment is scoped to local single-host Docker Compose operation. Cloud clustering, Kubernetes orchestration, or multi-node distributed storage are outside current project scope.

### 5.11 Dependency Integrity Strategy
- **Pip Pinning:** Docker builds explicitly pin `pip==24.3.1` in `Dockerfile.backend` and `Dockerfile.frontend` to eliminate build-time installer drift.
- **Exact Lockfile:** Runtime dependencies are locked to exact versions in `requirements.lock` (99 runtime packages).
- **Evaluation of Hash-Checking:** While `--require-hashes` enhances supply-chain security, multi-platform wheels for packages such as PyTorch, FAISS-CPU, and SciPy produce distinct platform-specific SHA256 hashes across Linux (x86_64 Debian containers) and development hosts (Windows 11). Pinning exact versions combined with a pinned pip installer provides stable, reproducible resolution in CPU-only containers without cross-platform wheel mismatch failures.

### Updating the Dependency Lockfile
To update or regenerate `requirements.lock`:
```powershell
# 1. Update tested version ranges in requirements.txt
# 2. In a clean Python 3.11 virtual environment, install requirements.txt:
pip install -r requirements.txt
# 3. Freeze runtime dependencies:
pip freeze > requirements.lock
# 4. Verify dev tools (pytest, ruff) are not in requirements.lock
```

---

## 6. Deployment Readiness State Machine

Finova AI evaluates environment readiness using an explicit 4-state state machine:

| State | Definition | Deployable? | Exit Code | Action |
|---|---|:---:|:---:|---|
| **`READY`** | All mandatory checks passed without warnings. | **YES** | `0` | Safe for workload execution under checked configuration. |
| **`DEGRADED`** | Core mandatory checks passed, but non-critical warnings remain (e.g. unconfigured SEC identity in dev). | **YES** | `0` | Operable with degraded optional subsystems. |
| **`NOT_VERIFIED`** | Mandatory acceptance checks were skipped (e.g. Docker daemon absent). | **NO** | `2` | Fulfill prerequisites and re-verify. |
| **`BLOCKED`** | One or more mandatory checks failed (e.g. build failure, port collision). | **NO** | `1` | Fix critical failure before release. |

### Running Deployment Acceptance Checks

```powershell
# 1. Validate static files, schemas, and configurations
python evaluation/deployment_smoke_tests.py --mode static

# 2. Validate local SQLite persistence, directories, and frontend resolver (Safe / Isolated)
python evaluation/deployment_smoke_tests.py --mode local

# 3. Run full Docker deployment acceptance (where Docker is available)
python evaluation/deployment_smoke_tests.py --mode docker

# 4. Run comprehensive multi-environment evaluation
python evaluation/deployment_smoke_tests.py --mode all

# 5. Machine-readable JSON output
python evaluation/deployment_smoke_tests.py --mode all --json
```

---

## 7. Operational Guide: Health, Diagnostics, Recovery & Backup

### 7.1 Health-Check Endpoints & Readiness Interpretation

| Endpoint | Purpose | HTTP Codes | Failure Meaning |
|---|---|---|---|
| `GET /health` & `GET /api/v1/health/live` | **Liveness:** Confirms FastAPI process is running. | `200` | Process hung or crashed. |
| `GET /api/v1/health/ready` | **Readiness:** Validates config, writable dirs, SQLite schema & `PRAGMA quick_check`, and dense/BM25 index integrity. | `200` (`READY` / `READY_DEGRADED`), `503` (`NOT_READY`) | Mandatory dependency invalid/corrupt; do not route workload. |
| `GET /api/v1/health` | **Subsystem Overview:** Detailed subsystem summary + masked config (backward-compatible). | `200` | Check `overall_status` (`Healthy`, `Degraded`, `Unavailable`). |
| `GET /api/v1/diagnostics` | **Safe Deployment Diagnostics:** App version, Git commit, Python/dependency versions, config audit, DB/index integrity, embedding & LLM probe, frontend URL/CORS. Zero secrets/env dumps. | `200` | Inspect failing subsystem object (`database`, `vector_index`, `llm_provider`). |

> [!NOTE]
> Missing optional dependencies (`OLLAMA_BASE_URL` offline or `SEC_USER_AGENT` unset) report `READY_DEGRADED` (`200`) rather than failing startup, because deterministic calculations, verification, offline tests, and mock-provider workflows remain fully operational.

### 7.2 Safe Diagnostics Commands

```powershell
# Inspect liveness, readiness, and full secret-free diagnostics
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/live
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/ready
Invoke-RestMethod http://127.0.0.1:8000/api/v1/diagnostics

# Run non-destructive local smoke tests (never modifies user finova.db)
.\.venv\Scripts\python.exe evaluation/deployment_smoke_tests.py --mode local
```

- **Zero DB Pollution:** Deployment smoke diagnostics execute against isolated temporary SQLite instances (`finova_diag_db_*`), guaranteeing that the user's actual `finova.db` database is never altered.
- **SQLite Resilience:** `DATABASE_WAL_MODE=True` (`PRAGMA journal_mode = WAL;`), `DATABASE_BUSY_TIMEOUT_MS=30000`, bounded lock-retry, and atomic transaction rollbacks protect against partial writes.

### 7.3 Backup, Restore & Explicit Destructive Operations

Finova AI **never** deletes existing SQLite databases or vector indexes automatically on startup.

- **Backup (Local):** Stop the backend server first, then copy `finova.db` (and `finova.db-wal` / `finova.db-shm` if present) plus `datasets/indexes/` to a backup folder.
- **Restore (Local):** Stop the backend server, restore `finova.db` and `datasets/indexes/`, then verify integrity with `db.check_integrity()` and `/api/v1/health/ready`.
- **Safe Explicit Index Rebuild (Non-Destructive to Reports/DB):**
  If `vectors.npy` / `index_meta.json` or `bm25_*` files are corrupt or incompatible with a new `EMBEDDING_MODEL_NAME`, rebuild strictly from stored `document_chunks`:
  ```powershell
  .\.venv\Scripts\python.exe -c "from backend.retrieval.indexing_service import IndexingService; from backend.retrieval.bm25_indexing_service import BM25IndexingService; print(IndexingService().rebuild_index()); print(BM25IndexingService().rebuild_all_indexes())"
  ```
- **Destructive Operations (Require Explicit User Action):**
  - `IndexingService().rebuild_index()` / `BM25IndexingService().rebuild_all_indexes()` overwrites existing vector/BM25 index files on disk (`datasets/indexes/`).
  - `docker compose down -v` **permanently deletes** named Docker volumes (`finova_data`, `finova_filings`, `finova_indexes`, `finova_logs`). Always use `docker compose down` (without `-v`) for routine shutdowns.

### 7.4 SQLite Schema Versioning, Read-Only Preflight & Known Limitations

- **Schema Versioning & Explicit Migrations:** `backend/data/storage.py` defines `SCHEMA_VERSION` (`1`), `SUPPORTED_SCHEMA_VERSIONS` (`{1}`), `SUPPORTED_MIGRATIONS` (explicit callable registry), and `REQUIRED_CORE_TABLES`. Older un-registered versions (`older_unsupported_version`) and newer versions (`newer_unsupported_version`) are rejected rather than silently downgraded or recreated.
- **Transactional Migrations:** Supported migrations in `SUPPORTED_MIGRATIONS` execute inside an atomic SQLite transaction (`BEGIN` -> migration -> required-table & version post-check). Any error rolls back all schema/data changes and preserves the prior schema version.
- **Strictly Read-Only Preflight & Inspection:**
  - `Database.read_only_connection()` opens existing files using RFC-escaped SQLite URI `mode=ro` (`Path.as_uri()` + `?mode=ro`) with `PRAGMA query_only = ON`, never creates missing files, and never executes `PRAGMA journal_mode = WAL`.
  - `Database.check_integrity()` inspects `PRAGMA quick_check(1)`, required tables, and `schema_migrations` (`missing_migrations_table`, `empty_migrations_table`, `invalid_migration_version`, `newer_unsupported_version`, `older_unsupported_version`, `missing_required_tables`, `missing_database`, `corrupt_database`, `locked`, `compatible`) strictly read-only, keeping `DELETE` and `WAL` journal modes and file bytes untouched.
  - `Database.init_db()` runs `_run_readonly_preflight()` before opening any writable connection on existing files, failing closed with `DatabaseSchemaCompatibilityError` or `DatabaseCorruptionError` if incompatible or corrupt.
- **Known WAL / Read-Only Filesystem Limitations:**
  - If an external writer holds a database open in `WAL` mode with active `-wal` / `-shm` sidecar files on a read-only filesystem directory, standard SQLite `mode=ro` cannot map shared memory (`-shm`). Normal local/Docker deployments run with a writable `/app/data` or local workspace directory and single-writer backend discipline.
  - Operational readiness (`READY`, `READY_DEGRADED`, `NOT_READY` on `/api/v1/health/ready` and `READY` / `DEGRADED` / `NOT_VERIFIED` / `BLOCKED` in smoke acceptance) measures runtime infrastructure availability only; it does not override claim-level financial report verification (`VERIFIED` / `PARTIALLY_VERIFIED` / `UNVERIFIED`).

---

## 8. Frontend-Backend URL Resolver Edge Cases

The URL resolver (`frontend/backend_client.py`) provides robust resolution:
- **Precedence:** `custom_url` parameter > `BACKEND_API_URL` env var > `settings.BACKEND_API_URL` > Local default (`127.0.0.1:8000`).
- **Scheme Validation:** Strictly permits `http` and `https`. Rejects `ftp://`, `ws://`, or malformed schemes with `ValueError`.
- **Port Validation:** Validates port range (1–65535). Rejects invalid or out-of-range ports with `ValueError`.
- **Parameter Stripping:** Automatically removes query strings (`?debug=true`) and fragments (`#top`) when deriving base and API endpoints.
- **No Duplicate Prefixes:** `endpoints.endpoint("/api/v1/health")` and `endpoints.endpoint("health")` both cleanly resolve to `http://<host>:<port>/api/v1/health`.

---

## 9. Troubleshooting Guide

### 1. Frontend Displays "Backend Offline / Degraded"
- **Cause:** `BACKEND_API_URL` is pointing to an unreachable host or port.
- **Resolution:**
  - Local mode: Ensure `BACKEND_API_URL=http://127.0.0.1:8000/api/v1`.
  - Docker mode: Ensure `BACKEND_API_URL=http://backend:8000/api/v1`.
  - Check trailing slashes: The resolver automatically normalizes slashes.

### 2. SEC EDGAR Returns 403 Forbidden
- **Cause:** `SEC_USER_AGENT` contains a placeholder like `contact@example.com` or invalid format.
- **Resolution:** Update `.env` with a compliant string: `AppName/1.0 (admin@verifieddomain.com)`.

### 3. Payload Too Large (HTTP 413)
- **Cause:** Request body exceeds `MAX_REQUEST_BODY_BYTES` (10MB).
- **Resolution:** Increase `MAX_REQUEST_BODY_BYTES` in `.env` if legitimate large filing uploads are required.

### 4. Deployment Readiness Reports `NOT_VERIFIED`
- **Cause:** Docker acceptance checks were skipped because Docker CLI or Docker Desktop is not active.
- **Resolution:** Start Docker Desktop or install the Docker CLI if Docker deployment verification is required. In local-only environments, run `python evaluation/deployment_smoke_tests.py --mode local` to verify local readiness.

### 5. Database Locked (`sqlite3.OperationalError: database is locked`)
- **Cause:** WAL mode disabled or timeout too short.
- **Resolution:** Ensure `DATABASE_WAL_MODE=true` and `DATABASE_BUSY_TIMEOUT_MS=30000` in `.env`.

### 6. Host Port Collision in Docker Deployment
- **Cause:** Port 8000 or 8501 is already bound by another local process on the host machine.
- **Resolution:** Override host ports in `.env` without changing container internal ports:
  ```env
  PORT=18000
  FRONTEND_PORT=18501
  ```
  The containers will continue listening internally on 8000 and 8501, while publishing to the specified host ports.

### 7. Docker Compose Project Isolation
- **Cause:** Conflict with an existing user container.
- **Resolution:** Finova AI uses automatic project prefixes. If needed, specify a custom Compose project name:
  ```bash
  docker compose -p my_finova_project up -d
  ```

### 8. Docker CLI Not Recognized in PowerShell
- **Cause:** Docker Desktop is not installed, or its binaries directory is not added to the Windows system `PATH`.
- **Resolution:**
  1. Verify whether Docker Desktop is installed in `C:\Program Files\Docker\Docker`.
  2. If missing, download and install [Docker Desktop for Windows](https://www.docker.com/products/docker-desktop/).
  3. Ensure `C:\Program Files\Docker\Docker\resources\bin` is present in the `PATH` environment variable.
  4. Restart your PowerShell terminal and run `docker --version`.

### 9. WSL 2 Subsystem Reports "No Installed Distributions"
- **Cause:** The WSL 2 kernel is enabled, but no default Linux distribution exists to run containerized workloads.
- **Resolution:**
  1. Open PowerShell as Administrator.
  2. Install the standard Ubuntu distribution:
     ```powershell
     wsl --install -d Ubuntu
     ```
  3. Set WSL 2 as the default architecture:
     ```powershell
     wsl --set-default-version 2
     ```
  4. Re-open Docker Desktop and verify WSL 2 integration under **Settings > Resources > WSL Integration**.

### 10. Container Build Terminates During PyTorch / SciPy Wheel Installation
- **Cause:** The WSL 2 virtual machine has exhausted its allocated RAM while unpacking or compiling large wheel packages.
- **Resolution:** Create or edit `%USERPROFILE%\.wslconfig` on the Windows host to allocate sufficient memory (at least 4 GB to 6 GB) and swap:
  ```ini
  [wsl2]
  memory=6GB
  swap=4GB
  processors=4
  ```
  Restart the WSL service with `wsl --shutdown` before re-running `docker compose build --no-cache`.

### 11. Persistent Volume Permission Issues (Non-Root UID 1000)
- **Cause:** Host bind mounts or named volumes created with root ownership prevent the container's unprivileged user (`appuser`, UID 1000) from writing to `/app/data`.
- **Resolution:** The Dockerfile automatically pre-creates `/app/data`, `/app/datasets/indexes`, `/app/datasets/filings`, and `/app/logs` and assigns ownership to `appuser:appuser`. Use the named Docker volumes (`finova_data`, `finova_indexes`, `finova_filings`, `finova_logs`) defined in `docker-compose.yml` rather than arbitrary host folder bind-mounts.

### 12. Backend Startup Aborted (`StartupConfigurationError`)
- **Cause:** Required configuration is missing/malformed (e.g. blank `DATABASE_URL`, invalid `PORT`, invalid `LOG_LEVEL`), runtime directory is not writable, or `APP_ENV=production` is paired with `DEBUG=True` or wildcard `*` CORS with `CORS_ALLOW_CREDENTIALS=True`.
- **Resolution:** Check `.env` against `.env.example`, set `DEBUG=False` in production, and verify directory write permissions.

### 13. Database Corruption or Schema Mismatch
- **Cause:** `PRAGMA quick_check` failed or required tables are missing in `finova.db`. Startup fails closed without deleting your file.
- **Resolution:** Back up `finova.db`, inspect with `sqlite3 finova.db "PRAGMA integrity_check;"`, or restore from your latest backup. Run `init_db()` to apply missing schema migrations safely on healthy files.

### 14. Missing, Corrupt, or Incompatible Vector / BM25 Indexes
- **Cause:** Interrupted write, edited `EMBEDDING_MODEL_NAME` / `EMBEDDING_DIMENSION`, or `BM25_TOKENIZER_VERSION` mismatch. Startup logs the issue and `/api/v1/health/ready` returns `503 NOT_READY` while preserving existing files.
- **Resolution:** Run an explicit rebuild from SQLite `document_chunks` (`IndexingService().rebuild_index()` and `BM25IndexingService().rebuild_all_indexes()`).

### 15. Embedding Model Loading Failures
- **Cause:** Offline execution without locally cached HuggingFace model (`sentence-transformers/all-MiniLM-L6-v2`) or missing `sentence-transformers` package.
- **Resolution:** Verify `.venv` dependencies (`pip install -r requirements.lock`) and pre-download the model once while online so local cache loads offline on CPU.

### 16. Local Ollama Unavailable
- **Cause:** Ollama daemon is not running at `OLLAMA_BASE_URL` (`http://127.0.0.1:11434` locally or `http://host.docker.internal:11434` in Docker), or target model (`qwen2.5:3b`) is not pulled.
- **Resolution:** Start `ollama serve` and run `ollama pull qwen2.5:3b`. Note that offline deterministic research workflows, verification, and `LLM_PROVIDER=mock` continue working without Ollama.

### 17. Frontend-Backend Connection Errors & Timeouts
- **Cause:** Backend server is stopped, `BACKEND_API_URL` points to an unreachable host/port, or a long-running report exceeds timeout.
- **Resolution:** Confirm backend readiness at `/api/v1/health/ready`, ensure `BACKEND_API_URL` matches `HOST`/`PORT`, and verify Historical Research Briefs after long runs.

---

## 10. Measured CPU-Only Resource & Startup Baseline (Windows 11, 16 GB RAM)

Measured locally on Python 3.11.9 (CPU-only, Windows 11):
- **FastAPI Backend Lifespan Validation (existing DB, 26 tables, 226 FAISS vectors, 227 BM25 chunks):** `~259–287 ms` (`~34–41 ms` on empty/500-chunk temp runtime)
- **Full Python Module Import + App Creation:** `~2.06 s`
- **Fresh SQLite `init_db()`:** `~40.9 ms`
- **Vector Index Load (500 x 384-d NumPy) / BM25 Load (500 chunks):** `~34.6 ms` / `~70.6 ms`
- **Liveness (`GET /api/v1/health/live`):** `~37.8 ms`
- **Readiness (`GET /api/v1/health/ready`) / Diagnostics (`GET /api/v1/diagnostics`):** `~0.88 s` / `~0.99 s` (with fast `0.8s` non-blocking Ollama probe when Ollama is offline)
- **Backend Process Memory Footprint (after startup + readiness):** `~159.9 MB` RSS (`~166.6 MB` peak working set) — well within 16 GB laptop and 4–6 GB WSL2 limits.
- **Single-Copy Lazy Model Loading:** Embedding and Cross-Encoder models initialize lazily on first inference call (`EmbeddingService` / `CrossEncoderReranker`), preventing startup memory spikes.
