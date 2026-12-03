# Architecture

AI DailyHub separates the browser interface, authenticated application API, model gateway, and background document processing. PostgreSQL is the source of truth; Redis supplies the work queue and rate-limit coordination. No browser code receives the OpenAI key.

```mermaid
flowchart TD
  Browser[Next.js and React workspace] -->|same-origin /api/v1| Proxy[Next.js API rewrite]
  Proxy --> API[FastAPI: authenticated resource access]
  API --> Auth[FastAPI Users: revocable session cookies]
  Auth --> DB[(PostgreSQL)]
  API --> CRUD[Tasks, goals, notes, focus, memories]
  CRUD --> DB
  API --> Gateway[Validated AI gateway and usage limits]
  Gateway --> OpenAI[OpenAI Responses and embeddings]
  API --> Graph[Bounded LangGraph agent]
  Graph --> Reads[Permission-filtered read tools]
  Graph --> Pending[Pending task action]
  Pending --> Confirm[User reviews and confirms]
  Confirm --> CRUD
  Reads --> DB
  API --> Queue[(Redis queue)]
  Queue --> Worker[Celery document worker]
  Worker --> Extract[Validate, extract, chunk, embed]
  Extract --> Vectors[(pgvector document chunks)]
  Extract --> Gateway
  Vectors --> RAG[Retrieved passages and checked citations]
  RAG --> Gateway
  API --> Data[Allowlisted pandas calculations]
  Data --> DB
```

## Browser and API

The App Router provides the dashboard and eleven workspace routes, plus registration and sign-in. TanStack Query coordinates API caching and invalidation. Zustand stores interface preferences. React Hook Form and Zod validate user forms; FastAPI/Pydantic repeat validation at the authoritative boundary. UI access guards improve navigation, while server authorization protects every owned resource.

Requests go to `/api/v1` on the frontend origin. Next.js forwards them to `BACKEND_URL`, keeping cookie authentication same-origin. Production requires HTTPS and secure cookies, explicit allowed origins, and explicit trusted hosts. Markdown is rendered without raw HTML execution.

## AI gateway

The gateway supports `openai`, `mock`, and `disabled` modes. Mock mode is an explicitly labeled development/test workflow preview; production refuses to start in mock mode. Normal tasks and notes work when AI is disabled or unavailable.

The server controls model selection, request/output limits, timeouts, token accounting, and per-user daily estimated spending limits. Structured Pydantic outputs are validated before application use. Requests use `store=False`. This setting is not a statement about provider retention; deployment owners must evaluate their provider agreement.

The application records estimated usage and conservatively retains reservations when actual usage is unavailable. Configured token prices are operator estimates rather than a billing guarantee. Set provider-side project limits as a second control. No integration test needs a paid API key.

## Agent action boundary

```mermaid
flowchart LR
  Start[User selects a specialist] --> Route[Route context and permitted tools]
  Route --> Model[Model requests a registered tool]
  Model --> Validate[Validate arguments and ownership]
  Validate --> Read[Run bounded read operation]
  Read --> Model
  Validate --> Proposal[Persist pending write proposal]
  Proposal --> Display[Show exact proposed task changes]
  Display --> Approval[Explicit confirm or cancel]
  Approval --> Commit[Atomic, idempotent authorized write]
  Model --> Final[Return final response and source references]
```

The five specialists cover productivity, learning, writing, research over authorized uploads, and controlled data analysis. The graph cannot execute arbitrary Python, shell, or SQL. Registered tools and validated arguments define its authority. Tool iteration and wall-clock budgets bound each run. A write tool produces a proposal; it does not directly change a task. The confirmation endpoint rechecks ownership and retains the action's resolved state.

## Retrieval and document processing

An uploaded PDF, DOCX, UTF-8 TXT, or Markdown file receives a generated storage name. Celery extracts bounded text, retains page/paragraph/approximate-line locations, creates overlapping chunks, generates embeddings, and writes pgvector records linked to the user and document. Processing status is persisted and available to the UI.

Retrieval filters by authenticated ownership before returning passages. The model receives those passages as untrusted evidence. Answers expose only supplied, verified chunk IDs as citations; missing or invalid references produce an insufficient-evidence answer. This verifies reference provenance, not semantic correctness. Summary modes work over bounded excerpts and should not be mistaken for exhaustive review of large files.

Mock embeddings provide deterministic offline workflow testing and are not equivalent to semantic OpenAI embeddings. Embedding identity is stored so incompatible collections cannot silently mix. Switching embedding modes/models requires reprocessing existing documents.

## Data analysis

CSV, XLSX, and flat row-oriented JSON are parsed under size, row, column, and archive-expansion limits. The model can propose an `AnalysisPlan`; the backend accepts only declared aggregations, comparisons, grouping, date bucketing, sorting, and result limits. Pandas computes every reported number. It never runs model-generated code. Missing values, previews, duplicate counts, and descriptive statistics are computed from the uploaded data.

## Storage and operations

PostgreSQL/SQLAlchemy stores users, sessions, resources, conversations, messages, artifacts, source chunks, pending actions, and usage/activity records. Alembic owns schema creation and upgrades. Redis coordinates background work and AI rate limiting. Docker Compose uses health checks to bring the database and Redis up before the API and then the worker/frontend. Details: [database](database.md), [security](security.md), [deployment](deployment.md).

## Primary implementation references

- [OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses)
- [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)
- [FastAPI Users OAuth configuration](https://fastapi-users.github.io/fastapi-users/latest/configuration/oauth/)
- [Docker Compose readiness and startup order](https://docs.docker.com/compose/how-tos/startup-order/)
