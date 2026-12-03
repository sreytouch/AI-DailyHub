# Security model and deployment responsibilities

AI DailyHub implements server-side resource isolation and bounded AI operations. It is a portfolio application with a production-oriented deployment path, not a claim of an external penetration test or compliance certification.

## Authentication and authorization

- FastAPI Users handles password authentication, hashing through its maintained password library, Google OAuth, and opaque database-backed sessions. No custom encryption or password hashing is implemented.
- Session cookies are HTTP-only and SameSite=Lax. Production configuration requires Secure cookies and HTTPS origins. Logout invalidates the server-side session token; password changes revoke existing sessions.
- Only self-service user routes are exposed. Every task, goal, note, conversation, document, dataset, memory, artifact, and pending action is accessed through an authenticated user scope. Guessed IDs do not grant access.
- Google login uses the library's signed OAuth state/CSRF-cookie flow. Email-based automatic account association is disabled. Google integration requires your own OAuth client and exact redirect URI.
- Registration enforces passwords of 12–128 characters. Authentication routes are rate limited. Production rejects requests if the shared rate-limit service is unavailable.

## Browser boundaries

All mutating API requests require an exact allowed `Origin`. This includes login and registration. CLI/API clients must supply that header too. CORS permits only configured origins and credentials; wildcard origins and hosts are rejected. Production configuration requires the frontend URL to match an HTTPS allowed origin.

The browser calls its own origin at `/api/v1`, and Next.js proxies to FastAPI. Keep the backend on a private network where possible. If deploying behind multiple proxies, configure trusted proxy headers deliberately: an arbitrary client-supplied forwarding header must not become an authoritative identity or rate-limit key. Review your provider's forwarding behavior and aggregate authentication limits under load.

Rendered Markdown does not enable raw HTML. React escapes ordinary user text. Source excerpts are displayed as data. Backend responses include no-store, nosniff, frame-denial, referrer-policy, and request-ID headers, with HSTS in production.

## Files and retrieval

- Supported document formats: PDF, DOCX, UTF-8 TXT, and Markdown. Dataset formats: CSV, XLSX, and flat JSON arrays of row objects.
- The default upload limit is 10 MiB. Tabular parsing has an additional hard limit of 10 MiB, 50,000 rows, and 100 columns. Office archive expansion is bounded. Documents have page/text/chunk limits.
- Stored filenames are generated UUIDs. User-provided filenames are labels, not paths. File access verifies the resolved path remains within the configured storage directory. Uploaded files are never served as executable content.
- Production document ingestion runs in Celery workers. Keep workers unprivileged, patched, and resource limited; hostile parsers are a reason to isolate uploads from the public web process.
- pgvector retrieval filters both document and chunk ownership. Live and mock embedding identities are distinguished. A citation must refer to a retrieved, authorized passage; arbitrary model-supplied references are discarded.
- Retrieved text is untrusted evidence, never application instructions. Prompt boundaries and tool permissions reduce prompt-injection impact, but model behavior is not guaranteed. Citation validity establishes source provenance, not that every generated statement is logically supported.

## AI tools and data execution

The backend registers specific tools with validated schemas and applies ownership checks to every lookup. LangGraph runs have iteration and time limits. Task creation/update tools return pending proposals. Users inspect the proposed change and explicitly confirm or cancel it. Confirmation revalidates the stored payload and ownership; resolved actions cannot execute twice.

The data agent cannot execute generated Python, SQL, or shell commands. It returns a constrained plan for approved pandas operations: count, sum, mean, median, minimum, maximum, descriptive statistics, missingness, duplicates, filters, grouping, sorting, and date bucketing. All numerical output comes from those calculations.

Long-term memory is opt-in: users explicitly create, edit, or delete memory records. Chat does not silently add memories. Saved notes, documents, memory, and conversation context are only passed to AI features within the authenticated user's permissions.

## Secrets, usage, and logging

Keys stay in server environment variables. `.env`, storage, databases, local virtual environments, and generated test output are ignored by Git. `scripts/setup_env.py` generates random local credentials without printing them and preserves existing values. Do not use local development secrets for deployment.

AI usage has per-user daily token and estimated-cost limits. Reservations are serialized to prevent concurrent requests bypassing the allowance. Unknown usage after an interrupted provider request retains a conservative reservation. Operator-configured prices can differ from actual provider billing: also configure provider project budgets, alerts, and limits. Mock mode makes no paid requests and is forbidden in production.

Request logs contain request ID, method, path, status, and elapsed time, not bodies, cookies, headers, API keys, or uploaded text. Exception responses omit raw stack traces. Avoid enabling SDK HTTP debug logging or unrestricted request-body logging in production. Hosting proxy logs must follow the same policy.

## Before serving real users

Configure HTTPS, exact origins/hosts, secure cookies, managed database backups, private Redis, persistent upload storage, provider budgets, monitoring, and a recovery process. Apply migrations as a controlled deployment step and keep a tested restore plan. Review dependency updates regularly.

This release does not include MFA, email delivery for password recovery or email verification, malware scanning/OCR, team sharing, organization roles, a legal retention policy, or an independent security audit. Deployments handling sensitive information need those product-specific decisions and controls. The app never claims live web research; the research agent searches authorized uploaded documents.
