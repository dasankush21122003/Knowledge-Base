# KnowledgeBase AI

A compact, runnable foundation for a multi-tenant knowledge assistant. It includes document upload and extraction (PDF, DOCX, CSV, TXT, Markdown), chunking, duplicate detection, tenant-filtered BM25 and vector retrieval, cited streamed answers, conversation history, feedback, and basic metrics. Chat users can select concise, balanced, or detailed answer styles. Its bounded retrieval agent can search the knowledge base, list available files, search a connected Gmail mailbox, and create an unsent Gmail draft when explicitly asked.

## Run locally

Requirements: Docker Compose, or Python 3.10+ and Node 22+.

```sh
cp .env.example .env
# Optional: create a Groq API key and set GROQ_API_KEY in .env for generated answers.
docker compose up --build
```

Open http://localhost:3000. The default workspace identifier is `demo`. The API is at http://localhost:8000 and its interactive schema is at `/docs`.

To connect Gmail, enable the Gmail API in a Google Cloud project and create an OAuth 2.0 Web application. Add `http://localhost:8000/api/v1/connectors/gmail/callback` as an authorized redirect URI, then set `GMAIL_CLIENT_ID` and `GMAIL_CLIENT_SECRET` in `.env`. Generate a Fernet key for `GMAIL_TOKEN_ENCRYPTION_KEY` using the command in `.env.example`. The Gmail consent screen must include the account you will use as a test user while the app is in testing. The app requests read access and compose access. It searches mail, saves requested drafts, and handles a send request by preparing a review card; the email is sent only after the signed-in user clicks **Send email** or explicitly replies with a confirmation such as “send it” or “go ahead”. OAuth tokens are encrypted before storage in SQLite.

To connect LinkedIn, create an app in the [LinkedIn Developer Portal](https://www.linkedin.com/developers/apps), enable **Sign In with LinkedIn using OpenID Connect**, and register `http://localhost:8000/api/v1/connectors/linkedin/callback` as the redirect URL. Add `LINKEDIN_CLIENT_ID` and `LINKEDIN_CLIENT_SECRET` to `.env`. LinkedIn tokens are encrypted using `GMAIL_TOKEN_ENCRYPTION_KEY`. This connector currently reads the signed-in member's basic profile and email through LinkedIn OpenID Connect; messaging, connection requests, and broad people search need separate LinkedIn API products and approval.

To enable optional public web browsing, create a Brave Search API key and set `BRAVE_SEARCH_API_KEY` in `.env`. Turn on **Browse web** in the chat composer to retrieve relevant page content and combine it with local document retrieval; answers include clickable source links. The API key stays on the backend. This uses Brave's [LLM Context API](https://api-dashboard.search.brave.com/documentation/services/llm-context), which searches for relevant pages and returns extracted page excerpts. It does not retrieve a specific URL entered by the user.

For API authentication, the default `AUTH_MODE=demo` is only for local development. The UI now uses Google's Identity Services sign-in button when `AUTH_MODE=oidc`. Configure `OIDC_CLIENT_ID` to the Google OAuth Web client ID and set `OIDC_ISSUER=https://accounts.google.com`, `OIDC_AUDIENCE` to that same client ID, `OIDC_JWKS_URL=https://www.googleapis.com/oauth2/v3/certs`, and `OIDC_TENANT_CLAIM=sub`. Then set `AUTH_MODE=oidc`. The API verifies the Google ID token signature, issuer, audience, and expiry; each Google account gets a separate data tenant. Configure the exact production frontend domain in Google's Authorized JavaScript origins. For Gmail, also register the production backend callback URI as an Authorized redirect URI and set `GMAIL_REDIRECT_URI` and `GMAIL_FRONTEND_URL` to the production URLs. The chatbot sign-in and Gmail mailbox consent are separate flows. Gmail's current `gmail.readonly` and `gmail.compose` scopes are restricted and can require Google verification for public use.

The first document upload downloads the configured FastEmbed model if it is not cached yet. Docker Compose runs Qdrant as a separate service; a direct local backend run uses persistent embedded Qdrant under `data/qdrant`. Embedded Qdrant is for a single local API process; use the Qdrant service/URL for multiple workers. Documents that were uploaded before vector indexing was added show `vector_pending`; reindex them with `POST /api/v1/documents/{id}/reindex`.

To run without Docker, install `backend/requirements.txt`, run `uvicorn app.main:app --app-dir backend --reload` from the repository root, and run `npm ci && npm run dev` inside `frontend`.

Run the backend integration checks from the repository root with `pytest`.

## API outline

In local demo mode, tenant-scoped endpoints use `X-Tenant-ID`. In OIDC mode, a verified bearer token is required and the tenant comes from its configured organization claim.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/health`, `/metrics` | Health and Prometheus metrics |
| GET | `/api/v1/auth/config`, `/api/v1/auth/me` | Public auth-mode discovery and authenticated tenant identity |
| POST / GET | `/api/v1/documents` | Upload and list files |
| GET / DELETE / POST | `/api/v1/documents/{id}/status`, `{id}`, `{id}/reindex` | Status, deletion, and re-indexing |
| POST | `/api/v1/chat/stream` | SSE answer with citations |
| GET | `/api/v1/web-search/status` | Check whether public web search is configured |
| GET / POST | `/api/v1/connectors/gmail/status`, `/connect` | Check Gmail connection and start OAuth |
| GET / DELETE | `/api/v1/connectors/gmail/callback`, `/api/v1/connectors/gmail` | Complete OAuth and disconnect Gmail |
| POST | `/api/v1/connectors/gmail/drafts` | Create an explicitly requested unsent draft |
| POST | `/api/v1/connectors/gmail/drafts/{draft_id}/send` | Send a pending draft after user confirmation in its conversation |
| GET / POST | `/api/v1/connectors/linkedin/status`, `/connect` | Check LinkedIn connection and start OAuth |
| GET / DELETE | `/api/v1/connectors/linkedin/callback`, `/api/v1/connectors/linkedin` | Complete OAuth and disconnect LinkedIn |
| GET | `/api/v1/connectors/linkedin/profile` | Read the connected member's LinkedIn OpenID profile |
| GET | `/api/v1/conversations` | List conversations |
| GET | `/api/v1/conversations/{id}` | Read conversation and messages |
| POST | `/api/v1/feedback` | Submit a -1, 0, or 1 rating |
| GET | `/api/v1/analytics` | Tenant-scoped usage totals |

## Current implementation choices

- SQLite stores application records and Qdrant stores chunk vectors. FastEmbed generates 384-dimensional BGE-small embeddings locally. Retrieval merges Qdrant similarity results with SQLite FTS5/BM25 and title matches using reciprocal rank fusion, then filters low-similarity vector results.
- Ingestion runs synchronously in the upload request. The API is structured so this can be moved to Celery/Redis with a durable job state.
- Chat uses a bounded agent loop (up to three planning rounds and four tool calls) with `search_knowledge`, `list_documents`, and, when connected, Gmail search and explicitly requested draft creation. Gmail access is tenant-scoped and OAuth tokens are encrypted at rest. A send request creates an unsent draft tied to the conversation; the user reviews recipient, subject, and body before confirming the send. If the provider rejects optional tool calling, chat falls back to the initial hybrid search. If no key is configured, it returns up to two short retrieved excerpts with a clear setup note. Set `LLM_BASE_URL`, `LLM_MODEL`, and `LLM_API_KEY` to use another OpenAI-compatible provider.
- Public web search is opt-in per chat request and uses Brave Search API results as untrusted context. Results are combined with local document excerpts and shown with source URLs; the Brave key is only used by the backend.
- OIDC mode validates bearer identity at the API boundary and prevents clients from selecting another tenant through `X-Tenant-ID`. Demo mode intentionally keeps the original local-development behavior.
- PDF citations use extracted page numbers. DOCX, CSV, and text files have document-level citations.

## Security and production work

The project now has an OIDC enforcement mode, encrypted Gmail credentials, and tenant-scoped connectors. A commercial production launch still needs a real frontend sign-in SDK, managed PostgreSQL, object storage, asynchronous ingestion workers, request and token rate limits, secrets management, TLS, audit logging, backup/restore, monitoring, and deployment-specific security review. Docker Compose is a development setup, not a complete hardened commercial service.
