# Deployment and operations

## Local Docker setup

Install Docker with Compose. From the repository root:

```bash
cp .env.example .env
python3 scripts/setup_env.py
docker compose up --build
```

On Windows, `copy .env.example .env` and `python scripts/setup_env.py` are equivalent. The setup command fills blank secrets and connection URLs without overwriting existing values or displaying credentials.

Open `http://localhost:3000`, create an account, and sign in. API documentation is at `http://localhost:8000/api/docs`. The default `AI_MODE=mock` exercises workflows without paid requests and is labeled in the interface. Real model behavior requires `AI_MODE=openai` and your server-side API key. Use `AI_MODE=disabled` to keep ordinary resource management available without generation.

Compose runs PostgreSQL with pgvector, password-protected Redis, FastAPI, Celery, and Next.js. Named volumes persist the database, Redis data, and uploaded files. Host ports bind to loopback. `docker compose down` stops the stack and preserves data; removing volumes would erase those records and is not part of normal shutdown.

The backend applies Alembic migrations before starting. The worker waits until the API is healthy, and the API waits for PostgreSQL and Redis. Readiness checks test database and Redis connectivity; liveness checks confirm the API process responds. A failed worker must be investigated separately from API readiness.

## Development without application containers

Run only infrastructure in Docker:

```bash
docker compose up -d postgres redis
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
cd backend
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload --port 8000
```

In another terminal, run the worker from `backend/`:

```bash
.venv/bin/celery -A app.workers.celery_app:celery_app worker --loglevel=warning --pool=solo
```

The `solo` pool is convenient for macOS development; containers use the standard worker pool. Run the frontend with Node 22.12+ or Node 24:

```bash
cd frontend
npm ci
npm run dev
```

The frontend defaults to `http://localhost:8000` for the API upstream. Set `BACKEND_URL` in the frontend build/runtime environment when that address changes. Configuration is loaded from the root `.env` and optional `backend/.env`; process environment wins. Do not duplicate conflicting database or AI settings between API and worker.

SQLite and eager Celery execution are reserved for isolated tests. The normal development stack uses PostgreSQL and Redis, so account sessions and pgvector behavior match deployment.

## Vercel frontend and hosted backend

1. Create managed PostgreSQL with the pgvector extension and managed Redis with TLS/private access as appropriate. Create a separate production database and strong service credentials.
2. Deploy `backend/Dockerfile` as a web service on a Docker-compatible host such as Render or Railway. Supply the environment variables below and attach persistent storage at `/app/storage`.
3. Deploy a worker from the same image and environment, using `celery -A app.workers.celery_app:celery_app worker --loglevel=warning --concurrency=2`. The API and worker must share the uploaded-file storage. Choose a platform/filesystem arrangement that actually supports this; independent local disks do not.
4. Run `alembic upgrade head` as a release task before new API/worker instances accept traffic. For multiple replicas, avoid racing migration startup commands; use a dedicated migration job and launch Uvicorn directly afterward.
5. Import `frontend/` into Vercel as a Next.js project. Configure `BACKEND_URL` to the HTTPS backend URL before the frontend build. Next rewrites are build-time configuration. Check the host's request-duration and proxy-streaming limits against your configured AI timeout.
6. Configure your public frontend origin and OAuth callback exactly. Verify register/login/logout, CSRF rejection, upload ingestion, streamed chat, and user isolation using staging accounts before inviting users.

Required production values include:

```dotenv
ENVIRONMENT=production
AI_MODE=openai
COOKIE_SECURE=true
FRONTEND_URL=https://your-frontend.example
ALLOWED_ORIGINS=["https://your-frontend.example"]
TRUSTED_HOSTS=["your-backend.example","backend","127.0.0.1"]
STORAGE_DIR=/app/storage
CELERY_TASK_ALWAYS_EAGER=false
```

Also set unique `AUTH_SECRET`, `DATABASE_URL`, `REDIS_URL`, `OPENAI_API_KEY`, approved model names, and operator-verified token price estimates/usage limits. Keep database and Redis credentials in the host's secret manager. Use TLS connection settings required by your database/Redis provider; never disable certificate verification to make a deployment work.

For Google sign-in, configure `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URL=https://your-frontend.example/api/v1/auth/google/callback` in the backend, and register that exact URI in Google's OAuth console. Leave both client fields blank when Google login is not configured. Live provider credentials and an OAuth consent configuration are prerequisites, not included secrets.

The bundled Compose deployment is suitable for one host with shared named volumes. Horizontally scaled deployments should replace local upload paths with an object-storage abstraction and update worker file access before scaling. No hosting service or cloud account is automatically provisioned by this repository.

## Monitoring and recovery

- `/health/live`: process liveness.
- `/health/ready`: database and Redis connectivity.
- `/api/docs` and `/api/openapi.json`: generated API contract.
- Structured request logs: correlate failures using the returned `X-Request-ID`.
- Document records: inspect processing status and retry failures after resolving provider, allowance, or file problems.
- Monitor worker availability and queue depth in addition to web-service health.
- Back up PostgreSQL and upload storage consistently; exercise restores into a separate environment. Redis queue persistence does not replace database or file backups.
- Rotate keys in the hosting secret manager. Restart API and worker together when AI or connection configuration changes.

## CI

`.github/workflows/ci.yml` runs backend lint/tests, frontend types/lint/tests/build, Docker builds, and Playwright end-to-end checks against the complete Compose stack. CI generates ephemeral local credentials and uses mock AI; no OpenAI key or Google secret is required. Real OAuth and live model quality must be verified separately in your configured environment.
