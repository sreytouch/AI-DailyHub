# API guide

Base path: `/api/v1`. Interactive schemas: `/api/docs`; machine-readable contract: `/api/openapi.json`. Use the generated OpenAPI document for exact field types and limits. The frontend uses the same-origin `/api/v1` proxy, not a browser-exposed AI key.

## Session flow

1. `POST /auth/register` with JSON `{email, password, name}`.
2. `POST /auth/login` with URL-encoded form fields `username` (email) and `password`.
3. Retain the HTTP-only `dailyhub_session` cookie for subsequent requests.
4. `GET /users/me` loads the account; `PATCH /users/me` updates permitted profile fields.
5. `POST /auth/logout` revokes the session.

All mutations require an `Origin` header matching `ALLOWED_ORIGINS`, including programmatic requests. Browsers provide it automatically. Google authorization is available at `GET /auth/google/authorize` only when configured; its `authorization_url` starts the provider flow.

## Resource endpoints

| Resource | Routes |
| --- | --- |
| Public configuration | `GET /config` |
| Tasks, goals, notes, memories | `GET/POST /{resource}`, `GET/PATCH/DELETE /{resource}/{id}` |
| Focus sessions | `GET/POST /focus/sessions`, `PATCH /focus/sessions/{id}` |
| Dashboard | `POST /dashboard/brief` |
| Insights | `GET /insights/overview` |
| Planning | `POST /planner/suggest` |
| Conversations | `GET/POST /chat/conversations`, `PATCH/DELETE /chat/conversations/{id}` |
| Chat messages | `GET/POST /chat/conversations/{id}/messages` |
| Tutor | `POST /learn/explain`, `GET /learn/history`, `GET /learn/progress` |
| Quizzes | `POST /learn/quiz`, `GET /learn/quizzes`, `POST /learn/quiz/{id}/submit` |
| Writing | `POST /write/generate`, `/write/improve`, `/write/evaluate` |
| Saved drafts | `GET/POST /write/artifacts`, `DELETE /write/artifacts/{id}` |
| Documents | `POST /documents/upload`, `GET /documents`, `GET/DELETE /documents/{id}` |
| Document processing | `POST /documents/{id}/retry` |
| Document questions and search | `POST /documents/{id}/ask`, `POST /documents/search` |
| Datasets | `POST /analysis/upload`, `GET /analysis/datasets`, `GET/DELETE /analysis/datasets/{id}` |
| Computations | `POST /analysis/query` |
| Note intelligence | `POST /notes/search`, `POST /notes/assist` |
| Agents | `POST /agents/run` |
| Pending actions | `POST /agents/actions/{id}/confirm`, `POST /agents/actions/{id}/cancel` |
| Usage | `GET /usage` |

Owned-resource list endpoints use `offset` and `limit` (up to 100), returning `{items, total, offset, limit}`. Filter/search parameters vary by resource. A missing resource and another user's resource both produce 404.

## Streamed chat

Posting a message returns a server-sent event stream. The client handles `delta` events with `{text}`, `done` with the saved assistant message ID, and `error` with a safe message. Abort the fetch to stop generation. The backend retains the resulting message status and conversation history; retry uses the failed assistant message ID instead of silently duplicating the user's question.

The model must be in the server-approved list. Context includes bounded recent messages, conversation summarization where needed, and explicitly saved memories. Long-term memory changes use the separate memory CRUD interface.

## Uploads and citations

Uploads use multipart form data with field `file`. Document uploads return a processing record: poll until `ready` or `failed`. Asking a question before processing completes returns a conflict. Results contain `answer` and source citations with real chunk ID, document ID, filename, physical/approximate location, and excerpt. The insufficient-evidence response is:

> I couldn’t find enough information in the uploaded document to answer that.

## Validated analysis plans

```json
{
  "dataset_id": "an-owned-dataset-uuid",
  "plan": {
    "operation": "sum",
    "column": "sales",
    "group_by": "category",
    "sort": "desc",
    "limit": 20
  }
}
```

Alternatively, send `question` and let AI propose a validated plan. Results include the executed plan, computed table, column names, chart specification, and a calculation summary. Columns must exist; unsupported operations and arbitrary code fields are rejected. A selected-column count excludes missing values; a row count includes every matching row. All-missing numeric sums return null. Monthly/daily chart groups are chronological.

## Error shape

```json
{
  "error": {"code": "validation_error", "message": "Check the submitted fields.", "details": []},
  "request_id": "correlation-id"
}
```

Typical statuses are 401 (sign in), 403 (origin rejected), 404 (unavailable resource), 409 (conflict/not ready), 413 (upload limit), 422 (invalid request), 429 (rate/usage allowance), and 503 (required service unavailable). Responses avoid exposing credentials, submitted passwords, or stack traces.
