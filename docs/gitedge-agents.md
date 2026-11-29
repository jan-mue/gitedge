# GitEdge Agents

GitEdge Agents is a small, durable chat workspace. It intentionally supports a
single model provider (Ollama) and no repository workspaces, tools, snapshots, or
provider credentials.

## Architecture

- `backend/app/agents/main.py` defines one Restate service, `GitEdgeAgentRuns`.
  The service is mounted in FastAPI as a separate ASGI app:
  `app.mount("/restate", restate_app())`.
- `@inject` resolves request-scoped database and Redis resources on the Restate
  handler's event loop, using `uncalled-for` for cleanup and caching.
- `backend/app/agents/runner.py` streams AG-UI events into Redis before delivery
  and lets Restate replay completed model steps without duplicating output.
- `backend/app/clients/agent_streams.py` stores events idempotently and supports
  TCP Redis or Upstash REST. Browsers reconnect with `Last-Event-ID`.
- Conversations and immutable message entries live in PostgreSQL through
  `PostgresConversationStore`; sessions, runs, and notification state use their
  own tables.
- `backend/app/agents/chat.py` builds a sandbox-free PydanticAI agent with no
  tools. Only `ollama:*` identifiers are accepted.

## Running locally

1. Start Postgres, Redis, MinIO, and Restate with `docker-compose up -d`.
2. Start Ollama and pull the configured model (`ollama pull qwen2.5:0.5b`).
3. Run migrations, start the backend, and register the Restate endpoint:

   ```shell
   cd backend
   uv run alembic upgrade head
   uv run python run_app_locally.py
   restate deployments register http://host.docker.internal:8000/restate --force --use-http1.1
   ```

4. Open `/agents` in the frontend.

## Configuration

| Variable | Purpose |
| --- | --- |
| `AGENTS_MODELS` | JSON list of selectable models; only `ollama:*` entries are exposed. |
| `AGENTS_OLLAMA_BASE_URL` | Ollama OpenAI-compatible endpoint (default `http://localhost:11434/v1`). |
| `AGENTS_MAX_ACTIVE_RUNS` | Maximum concurrent pending/running turns per user. |
| `AGENTS_MAX_REQUESTS` | Maximum model requests per turn. |
| `RESTATE_INGRESS_URL` | Restate ingress used for durable submissions. |
| `RESTATE_AUTH_TOKEN` | Optional bearer token for the ingress. |
| `RESTATE_IDENTITY_PUBLIC_KEY` | Required outside development for signed endpoint requests. |

## Tests

- Unit tests: `cd backend && uv run pytest tests/unit`
- Integration tests: `cd backend && uv run pytest tests/integration/agents`
  (Docker; starts real Restate, Redis, Postgres, and Ollama containers).
