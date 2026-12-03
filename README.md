# AI DailyHub

**Your everyday AI assistant — one intelligent workspace for study, work, and everyday life.**

[![CI](https://github.com/sreytouch/AI-DailyHub/actions/workflows/ci.yml/badge.svg)](https://github.com/sreytouch/AI-DailyHub/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

![AI DailyHub product illustration](docs/images/application-overview.png)

*AI-generated product illustration. See [image provenance](docs/image-generation.md) for the generation brief; this banner is not an application screenshot.*

AI DailyHub combines personal productivity with streamed AI conversations, tutoring, writing, document retrieval, and controlled data analysis. Records belong to authenticated users. Ordinary tasks and notes remain usable when AI is disabled or unavailable.

## Featured engineering

- **End-to-end product slices:** every workspace route connects typed React UI to authenticated FastAPI endpoints and persisted PostgreSQL records; the dashboard and insights are computed from real activity rather than seeded metrics.
- **Grounded AI architecture:** document ingestion runs in a Celery worker, stores pgvector embeddings, retrieves only user-owned passages, and returns citations or an explicit abstention when evidence is insufficient.
- **Bounded agent execution:** LangGraph specialists use an allowlisted tool registry with iteration/time limits. Mutating tools create reviewable proposals and cannot write until the user confirms the exact payload.
- **Controlled data analysis:** uploaded datasets are profiled with deterministic pandas operations and validated structured plans. The system never evaluates model-generated Python, SQL, or shell code.
- **Production-oriented delivery:** opaque revocable sessions, strict origin/host controls, upload validation, usage budgets, Alembic migrations, multi-stage non-root containers, CI, unit/integration coverage, and a Playwright browser workflow are included.

## Workspaces

| Workspace | Functionality |
| --- | --- |
| Dashboard | Local-time greeting, real task and goal totals, deadlines, recent activity, quick actions, and a daily brief based on saved records. |
| AI Chat | Persistent conversations, search, rename/delete, streamed Markdown and code, stop/retry, approved model selection, and editable user-approved memories. |
| Plan & Focus | Task priorities, deadlines, categories, filters, goals, proposed AI plans, and a persisted Pomodoro timer with server-validated elapsed time. |
| Learn | Explanations, examples, flashcards, multiple-choice and short-answer quizzes, answer feedback, history, and progress. |
| Write & Create | Ten writing tools, six tones, split editing, comparison, saving/export, deterministic word/keyword checks, and labeled subjective AI feedback. |
| Documents | PDF, DOCX, TXT, and Markdown uploads; background extraction and embeddings; source citations; summaries, study notes, and action items. |
| Data Analysis | CSV, XLSX, and JSON profiles, missing values, duplicates, computed statistics, validated analysis plans, and bar/line/pie/area charts. |
| Knowledge Base | Categorized/tagged notes, pinning, related notes, semantic search, and grounded assistance across selected notes. |
| AI Agents | Productivity, learning, writing, research, and data agents with bounded LangGraph tool execution and explicit confirmation before task writes. |
| Activity & Insights | Charts and metrics calculated from persisted activity. Empty accounts show empty states, not invented statistics. |
| Settings | Account details, theme, saved AI memories, and usage allowances. |

## Architecture

```mermaid
flowchart LR
    Browser[Browser] --> Web[Next.js / React]
    Web -->|same-origin API proxy| API[FastAPI]
    API --> DB[(PostgreSQL + pgvector)]
    API --> Redis[(Redis)]
    Redis --> Worker[Celery worker]
    Worker --> Files[Shared upload storage]
    API --> Files
    Worker --> DB
    API --> Graph[LangGraph + approved tools]
    Graph --> AI[OpenAI Responses / embeddings]
    Worker --> AI
    Graph -->|owned records only| DB
```

The browser never receives an OpenAI key. The API validates authenticated requests, applies ownership filters, and uses opaque database-backed sessions through FastAPI Users. Redis supports background ingestion and rate limits. AI proposes structured outputs; application code validates tool arguments and performs approved operations. Dataset calculations never execute generated Python, SQL, or shell code.

Document answers reference retrieved passages. When support is insufficient, the application returns: “I couldn’t find enough information in the uploaded document to answer that.” Research uses authorized uploads and notes; it does not claim live web search.

Read the [architecture](docs/architecture.md), [database](docs/database.md), [API guide](docs/api.md), and [security model](docs/security.md).

## Start locally

Prerequisites: Git, Docker with Compose, and Python 3 to generate local secrets. Native development additionally needs Python 3.12 and Node.js 22.12+ (Node 24 is used in CI).

```bash
git clone https://github.com/sreytouch/AI-DailyHub.git
cd AI-DailyHub
cp .env.example .env
python3 scripts/setup_env.py
docker compose up --build
```

The setup script generates private development secrets and fills blank local connection URLs. It preserves existing settings and does not print credentials. Do not commit `.env`.

Open [localhost:3000](http://localhost:3000), register an account, and sign in. The API explorer is at [localhost:8000/api/docs](http://localhost:8000/api/docs). The initial account has no seeded personal records. Create tasks, notes, and uploads to populate the dashboard.

All five services run in Compose: frontend, API, PostgreSQL, Redis, and Celery worker. Database, queue, and uploaded-file volumes persist across restarts.

```bash
docker compose ps
docker compose logs --tail=100 backend worker
docker compose down
```

Stopping the stack preserves volumes. See [deployment and native development instructions](docs/deployment.md) for separate terminals, migrations, troubleshooting, backups, and hosting.

## AI and environment configuration

The default `AI_MODE=mock` runs deterministic, explicitly labeled development responses without paid calls. It exercises real authentication, persistence, uploads, and calculations. Mock text and hashed retrieval embeddings are testing aids, not measures of live model quality. Production configuration rejects mock mode.

For real AI, set these **server-side** values in `.env` and restart the API and worker:

```dotenv
AI_MODE=openai
OPENAI_API_KEY=your-own-key
OPENAI_MODEL=gpt-4.1-mini
ALLOWED_MODELS=["gpt-4.1-mini"]
EMBEDDING_MODEL=text-embedding-3-small
EMBEDDING_DIMENSIONS=1536
```

Use `AI_MODE=disabled` to disable generation while retaining ordinary productivity features. Reprocess documents after changing embedding mode/model; embeddings from different models are not interchangeable.

| Settings | Purpose |
| --- | --- |
| `AUTH_SECRET`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | Random local secrets populated by the setup script. |
| `DATABASE_URL`, `REDIS_URL` | Native-development connections; Compose supplies internal service URLs. |
| `FRONTEND_URL`, `ALLOWED_ORIGINS`, `TRUSTED_HOSTS` | Explicit origin and host allowlists; configure your deployment domains. |
| `COOKIE_SECURE`, `ENVIRONMENT` | Production requires secure cookies, HTTPS origins, and PostgreSQL. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URL` | Optional Google OAuth; register the exact callback URI in Google's console. |
| `AI_DAILY_TOKEN_LIMIT`, `AI_DAILY_BUDGET_USD` | Per-user daily AI allowances; requests reserve estimated usage before provider calls. |
| `AI_INPUT_COST_PER_MILLION`, `AI_OUTPUT_COST_PER_MILLION` | Operator-maintained cost estimates. Verify your model's prices; these are not billing guarantees. |
| `AI_TIMEOUT_SECONDS`, `AI_MAX_OUTPUT_TOKENS`, `MAX_UPLOAD_MB` | Request/output/file bounds. |
| `STORAGE_DIR` | Persistent upload directory shared by API and worker. |

All defaults are documented in [.env.example](.env.example). Google login remains unavailable until both credentials are configured. Never expose server secrets through `NEXT_PUBLIC_` variables.

## Development and testing

```bash
# Backend
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
cd backend
.venv/bin/ruff check app tests
.venv/bin/pytest -q
cd ..

# Frontend
cd frontend
npm ci
npm run typecheck
npm run lint
npm test
npm run build

# End-to-end, with the Compose stack running
npx playwright install chromium
PLAYWRIGHT_BASE_URL=http://localhost:3000 npm run test:e2e
```

Backend tests use isolated SQLite databases and mock AI; Docker verification exercises PostgreSQL/pgvector and the actual worker separately. The CI workflow checks Python lint/tests, TypeScript, ESLint, component tests, the frontend build, Docker builds, and Playwright workflows without paid AI calls. The badge links to the actual run status.

## Repository map

```text
frontend/src/     App Router pages, reusable components, feature workspaces,
                  typed API client, hooks, theme state, and colocated unit tests
frontend/tests/   Playwright browser workflows
backend/app/     API, auth/configuration, models, schemas, repositories,
                  AI services, LangGraph, tools, retrieval, and workers
backend/alembic/  Versioned database migrations
backend/tests/   Authentication, ownership, AI, ingestion, and numerical tests
docs/            Architecture, API, database, deployment, security, and images
scripts/         Local environment setup
.github/         Continuous integration workflow
```

## Deployment

Deploy the Next.js frontend to Vercel or a Node-capable host and the API/worker to a Docker-capable host with managed PostgreSQL (pgvector) and Redis. Configure the frontend's `BACKEND_URL` before building. API and worker require access to the same upload storage. Run migrations as a release step and verify secure cookies, exact origins, OAuth redirects, streaming, ingestion, and backups in staging.

[The deployment guide](docs/deployment.md) covers configuration and operational checks. This repository does not provision a cloud account or publish a hosted production deployment automatically.

## Security and current limits

- Authenticated resource ownership, origin validation, restricted uploads, safe Markdown, explicit tool-write confirmations, request logging without content/secrets, and configurable AI budgets are implemented. See [security details](docs/security.md).
- Live OpenAI response quality and Google OAuth require your credentials and separate provider validation. Deterministic tests do not establish live model accuracy.
- Retrieved documents remain untrusted. Citations establish source provenance, not a guarantee that every AI interpretation is correct.
- Extraction supports text documents; scanned PDFs need OCR, which is not included. Very large documents/datasets are rejected by configured bounds. Summaries use bounded context and disclose partial coverage.
- Local upload storage is appropriate for the bundled single-host deployment. Multi-host scaling needs shared/object storage and an operational backup strategy.
- Cost values are estimates, not a provider invoice or account-wide billing cap. Network interruptions may conservatively retain reservations.
- MFA, email verification/recovery delivery, team sharing, and live web research are future work. Do not treat this portfolio implementation as a security certification.

## Roadmap

- Object storage and independent worker scaling.
- OCR with document preview and highlighted evidence.
- Account recovery, verification delivery, and MFA.
- Optional calendar integrations and a configured web search provider.
- Expanded accessibility auditing and deployment observability.

## License

[MIT](LICENSE) · Built by Srey Touch.
