# Database design

PostgreSQL is the application database. SQLAlchemy uses asynchronous `asyncpg` sessions; Alembic owns schema changes. The initial revision, `0001`, creates 20 application tables and enables `vector`. SQLite is allowed only in isolated automated tests and substitutes JSON for vector columns; it is not a deployment database.

## Relationships

```mermaid
erDiagram
    users ||--o{ access_tokens : authenticates
    users ||--o{ oauth_accounts : links
    users ||--o{ tasks : owns
    users ||--o{ goals : owns
    goals o|--o{ tasks : organizes
    users ||--o{ notes : owns
    notes ||--o| note_embeddings : indexes
    users ||--o{ conversations : owns
    conversations ||--o{ messages : contains
    users ||--o{ documents : owns
    documents ||--o{ document_chunks : contains
    users ||--o{ datasets : owns
    users ||--o{ learning_sessions : studies
    users ||--o{ quizzes : answers
    users ||--o{ focus_sessions : tracks
    users ||--o{ ai_memories : approves
    users ||--o{ writing_artifacts : saves
    users ||--o{ agent_actions : confirms
    users ||--o{ ai_usage : incurs
    users ||--o{ activity_logs : generates
```

## Tables

| Table | Stored information and important rules |
| --- | --- |
| `users` | UUID, unique indexed email, maintained-library password hash, name, account flags, creation/update times. Public schemas exclude password hashes. |
| `oauth_accounts` | Provider identity and token fields managed by FastAPI Users; belongs to a user. Credentials never appear in public user responses. |
| `access_tokens` | Opaque session token, user, creation time. Logout deletes the session and password changes revoke all of that user's sessions. |
| `goals` | Title, description, target date, active/completed status. Progress is computed from associated tasks rather than stored as a second source of truth. |
| `tasks` | Title, description, priority, status, category, deadline, optional goal, completion timestamp. A deleted goal sets `goal_id` to null; tasks remain. |
| `notes` | Title, content, category, JSON tags, pinned state, JSON related-note IDs. API validation ensures related notes have the same owner, rejects self-links, deduplicates tags/links, and removes inbound links when a note is deleted. Related IDs are validated application relationships, not database foreign keys. |
| `note_embeddings` | One cached vector per note, owner, content hash, embedding model identity. Changed text/model invalidates the cached representation. |
| `conversations` | Title, rolling summary and summarized-message count, generation lease, creation/update times. |
| `messages` | Conversation, role, text, status, safe error, citations, proposed actions, retry source ID, creation time. Authorization is inherited from the parent conversation. |
| `documents` | Owner, original filename label, generated storage path, processing state/error, processing start time, chunk count, embedding identity. File contents reside in the shared upload volume. |
| `document_chunks` | Document and owner IDs, sequential chunk index, extracted text, source location, 1,536-dimensional embedding. `(document_id, chunk_index)` is unique. |
| `datasets` | Filename, storage path, actual row count, columns, and computed profile. The original validated data remains in shared storage. |
| `learning_sessions` | Topic, difficulty, explanation, examples, follow-up question, flashcards. |
| `quizzes` | Topic, difficulty, kind, structured questions, submission time, score and feedback. Multiple-choice scores are deterministic; short-answer feedback is labeled AI evaluation. |
| `focus_sessions` | Mode, planned duration, accumulated elapsed seconds, running/paused/completed/cancelled state, server timestamps. A partial unique index allows one running or paused session per user. |
| `ai_memories` | Explicitly approved fact/preference and category. Users control creation, editing, and deletion. |
| `writing_artifacts` | Saved original text, output, title, writing tool and tone. |
| `agent_actions` | Validated proposed task change, pending/confirmed/cancelled state, persisted result. Confirmation locks the record and rechecks ownership before writing. |
| `ai_usage` | Model, feature, reserved or actual input/output tokens, estimated cost, status, timestamp. Reservations protect concurrent per-user daily budgets. |
| `activity_logs` | Event type and minimal JSON `data`; user text is not copied into routine activity events. `data` avoids SQLAlchemy's reserved `metadata` attribute name. |

Owned records use UUID keys and indexed `user_id` foreign keys. User deletion cascades database-owned records; conversation deletion cascades messages, document deletion cascades chunks, and note deletion cascades its vector. Normal document/dataset deletion also removes the stored file. Direct administrative SQL deletion bypasses application file cleanup, so an operator must separately reconcile orphaned storage files.

## Integrity, indexes, and isolation

- Queries select records using both authenticated user ID and resource ID. Client-supplied ownership fields are not accepted. Cross-user links and agent mutations are revalidated at the boundary.
- Isolation is enforced in application queries, not PostgreSQL row-level security. Do not expose the database or a privileged SQL connection to end users.
- Foreign keys and named constraints enforce referential integrity. Task priority/status, goal status, focus mode/status/durations, and the single-active-timer invariant have database checks/indexes.
- Task listing has a composite `(user_id, status, due_date)` index. User ownership, selected creation timestamps, conversation/document foreign keys, and processing status are indexed for common lookups.
- Vector columns use `vector(1536)`. Document retrieval filters ownership and embedding identity before ranking. Retrieval currently uses exact vector distance; no approximate HNSW/IVFFlat index is claimed. Measure before adding approximate indexes for larger collections.
- Timestamps are timezone-aware UTC in PostgreSQL. Insights accept an offset in minutes east of UTC for local daily and monthly boundaries. A fixed offset is not a full historical timezone/DST model.
- Updates and associated activity entries commit together. Exceptions roll back request sessions. Focus completion and action confirmation use row locks where concurrency matters.

## Migrations

From the repository root with Docker running:

```bash
docker compose exec backend alembic current
docker compose exec backend alembic upgrade head
docker compose exec backend alembic check
```

For a local virtual environment, run the equivalent commands in `backend/` with `.venv/bin/alembic`. The database URL comes from server configuration; do not pass secrets on a shared command line. Compose runs `alembic upgrade head` before starting the backend. The PostgreSQL deployment user must be able to create the `vector` extension, or an administrator must enable it first.

After an intentional model change:

```bash
cd backend
.venv/bin/alembic revision --autogenerate -m "describe schema change"
.venv/bin/alembic upgrade head
.venv/bin/alembic check
```

Review generated migrations, especially data backfills, renamed columns, constraints, and vector dimensions. Exercise upgrade and downgrade against a disposable database before deployment. Downgrading to `base` drops application tables and their records; do not do it against a database containing data you need. The migration leaves the shared `vector` extension installed.

Back up both PostgreSQL and uploaded-file storage, and restore them consistently. Redis holds job queues and rate-limit counters; it is not the authoritative store for user content. See [deployment](deployment.md) and [security](security.md) for operating requirements.
