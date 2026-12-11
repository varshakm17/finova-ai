# Finova AI — Free-Tier Public Cloud Deployment Guide (₹0)

This guide explains how to deploy **Finova AI v1.0.0+** as a publicly accessible web application on **₹0 free tiers** using **Render** (FastAPI backend) and **Streamlit Community Cloud** (Streamlit UI), without altering local Windows development.

---

## 1. Hosting Architecture

```
  User Browser (Any Device / Network)
         |
         v  HTTPS
  [Streamlit Community Cloud — Free Tier]
    Entrypoint: frontend/app.py
    Deps: frontend/requirements.txt (UI + HTTPX client only)
    Config: .streamlit/config.toml + st.secrets["BACKEND_API_URL"]
         |
         v  HTTPS REST (/api/v1/*)
  [Render Free Web Service — 512 MB RAM / 0.1 CPU]
    Start: uvicorn backend.main:app --host 0.0.0.0 --port $PORT
    Health Check: GET /health/live (HTTP 200)
    Docs: /docs  |  Readiness: /api/v1/health/ready
    LLM: LLM_PROVIDER=disabled (no Ollama, no paid APIs)
    Storage: Ephemeral SQLite (finova.db) + pre-committed demos (reports/demos/)
```

---

## 2. Database & AI Provider Decisions (Free-Tier Architecture)

### Database: SQLite (Ephemeral on Render Free) vs. Neon PostgreSQL
- **Why SQLite is retained for v1.0.x:** `backend/data/storage.py` and `backend/data/document_storage.py` use raw `sqlite3` SQL (`PRAGMA`, `sqlite_master`, `?` placeholders, `INSERT OR IGNORE`/`REPLACE`, URI `mode=ro` read-only preflight) across 20+ tables without an ORM abstraction. Rewriting the storage layer to PostgreSQL (Neon) would require an invasive architectural change unsuitable for an incremental deployment release.
- **Important Ephemeral Caveat:** Render Free Web Services do **not** include persistent disks (persistent disks are a paid feature). Data ingested or generated at runtime inside `finova.db` on Render resets whenever the free container sleeps (~15 minutes idle), restarts, or redeploys.
  - Pre-audited corporate demo briefs committed in `reports/demos/` remain permanently accessible in both deployments.
  - Local Windows / Docker Compose deployments continue to persist `finova.db` locally as documented in [runtime-configuration-and-deployment.md](runtime-configuration-and-deployment.md).

### AI Provider: `LLM_PROVIDER=disabled` (No Paid Keys, No Fabricated Output)
- **Local development:** Defaults to `LLM_PROVIDER=ollama` (`http://127.0.0.1:11434`, `qwen2.5:3b`).
- **Cloud free tier:** Set `LLM_PROVIDER=disabled` on Render (`DisabledLLMProvider`).
  - Does **not** attempt to run Ollama on 512 MB RAM and does **not** fabricate `MockLLMProvider` responses.
  - `/api/v1/health/ready` reports `READY_DEGRADED` (`ready: true`, HTTP `200`) cleanly.
  - `/api/v1/research/ask` retrieves evidence and returns `answer_status="provider_unavailable"` clearly when generative synthesis is disabled.
  - Deterministic financial calculations, longitudinal trend receipts, retrieval/verification, and pre-audited demo briefs remain operational.

---

## 3. Environment Variables & Secrets Reference

### Render Backend Environment Variables (`render.yaml`)

| Variable | Cloud Value | Description |
|---|---|---|
| `PYTHON_VERSION` | `3.11.9` | Ensures Python 3.11 runtime matching `requirements.lock` |
| `APP_ENV` | `production` | Enables strict startup security validation |
| `DEBUG` | `false` | Required `false` in production mode |
| `DOCS_ENABLED` | `true` | Exposes public `/docs` Swagger UI and `/redoc` |
| `LLM_PROVIDER` | `disabled` | Disables Ollama cleanly without fabricating LLM text |
| `RERANKER_ENABLED` | `false` | Avoids loading a second transformer model inside 512 MB RAM |
| `EMBEDDING_BACKEND` | `numpy` | Lightweight exact cosine store without native FAISS memory overhead |
| `MAX_CONCURRENT_HEAVY_JOBS` | `1` | Bounds concurrent heavy ingestion/report/RAG jobs to avoid OOM |
| `RATE_LIMIT_ENABLED` | `true` | Enables per-IP sliding-window HTTP rate limiting |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | `60` | Returns HTTP `429` above 60 non-liveness requests/minute per IP |
| `MAX_REQUEST_BODY_BYTES` | `10485760` | 10 MB ASGI payload limit (HTTP `413` on oversized requests) |
| `DATABASE_URL` | `sqlite:///./finova.db` | Ephemeral SQLite file path inside Render container |
| `CORS_ORIGINS` | `https://<your-app>.streamlit.app` | **Required (set in Render Dashboard):** Exact Streamlit frontend origin (no trailing `/`, never `*` with credentials) |
| `SEC_USER_AGENT` | `AppName Contact@domain.com` | Optional unless making live SEC EDGAR requests; masked in logs/health |

### Streamlit Community Cloud Secrets (`.streamlit/secrets.toml.example`)

Configure inside Streamlit Cloud (**App Settings → Secrets**, never commit real secrets to Git):

```toml
BACKEND_API_URL = "https://<your-render-service>.onrender.com/api/v1"
```

---

## 4. Step-by-Step Deployment Instructions

### Step 1: Deploy Backend on Render (Free Web Service)
1. Sign in at [https://dashboard.render.com](https://dashboard.render.com) with GitHub (Free plan — no credit card required for free web services).
2. Click **New + → Blueprint** (or **Web Service**) and connect `varshakm17/finova-ai`.
3. Confirm:
   - **Branch:** `main` (or `deployment/free-cloud-hosting` before merging)
   - **Plan:** `Free`
   - **Build Command:** `pip install --upgrade pip && pip install -r requirements.lock`
   - **Start Command:** `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path:** `/health/live`
4. Set `CORS_ORIGINS` temporarily (e.g. `https://finova-ai.streamlit.app`) and update it once Streamlit assigns your final `.streamlit.app` URL.
5. Wait for initial deploy and copy your Render URL (`https://<service>.onrender.com`).
6. Verify:
   - `https://<service>.onrender.com/health/live` → HTTP `200` (`{"status": "alive", ...}`)
   - `https://<service>.onrender.com/api/v1/health/ready` → HTTP `200` (`READY_DEGRADED`)
   - `https://<service>.onrender.com/docs` → Swagger UI loads cleanly

### Step 2: Deploy Frontend on Streamlit Community Cloud (Free)
1. Sign in at [https://share.streamlit.io](https://share.streamlit.io) with GitHub.
2. Click **Create app → Yup, I have an app**:
   - **Repository:** `varshakm17/finova-ai`
   - **Branch:** `main` (after merge, or `deployment/free-cloud-hosting` while testing)
   - **Main file path:** `frontend/app.py`
3. Open **Advanced settings → Python version `3.11` → Secrets**, paste:
   ```toml
   BACKEND_API_URL = "https://<service>.onrender.com/api/v1"
   ```
4. Click **Deploy!** (Streamlit automatically installs the lightweight `frontend/requirements.txt` instead of root ML dependencies).
5. Copy your Streamlit app URL (`https://<app>.streamlit.app`) and update `CORS_ORIGINS` in the Render Dashboard to that exact origin (redeploying Render applies the updated CORS allowlist).

---

## 5. Free-Tier Limitations & Troubleshooting

| Constraint | Impact & Mitigation |
|---|---|
| **Render Cold Starts (~15 min idle)** | Free instances spin down after 15 minutes with no traffic; the first request after sleep takes ~30–60s to wake. The frontend uses a 12s connect timeout and shows a cold-start retry notice rather than crashing. |
| **512 MB RAM Ceiling on Render Free** | `RERANKER_ENABLED=false`, `LLM_PROVIDER=disabled`, `EMBEDDING_BACKEND=numpy`, and `MAX_CONCURRENT_HEAVY_JOBS=1` minimize memory usage. Running large dense neural embedding indexing inside 512 MB may still approach memory limits. |
| **Ephemeral SQLite Storage** | Ingested filings, calculations, and runtime-generated reports reset on container sleep/redeploy. Pre-audited demo briefs (`reports/demos/`) persist in Git. |
| **Educational Disclaimer** | Finova AI is strictly an educational research tool, not investment, tax, legal, or financial advice. Automated verification checks arithmetic receipts, periods, and provenance — it does not guarantee correctness of every conclusion. |

### Redeployment
- Once deployed and tracking `main`, every push or merged PR to `main` automatically triggers builds on both **Render** and **Streamlit Community Cloud**.
