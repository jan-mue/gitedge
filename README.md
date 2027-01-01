# GitEdge

A serverless Git forge deployed on Vercel. GitEdge runs a Git smart HTTP server
(clone, fetch, push) on the edge and ships a web UI for browsing repositories and
managing issues and pull requests.

Git objects are stored in blob storage, Git refs in Redis, and application
metadata in PostgreSQL.

## Features

- Git smart HTTP server backed by blob storage and Redis
- Repository browsing with a file tree, syntax-highlighted file viewer, rendered
  READMEs, and a branch switcher
- Issues and pull requests with a shared number sequence
- Email flows (sign-up, password reset) and an admin UI

## Tech Stack

**Backend:** Python 3.14+ with FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, and
[dulwich](https://www.dulwich.io/) (pure Python Git library).

**Frontend:** TypeScript with React 19, Vite, TanStack Query, TanStack Router,
Tailwind CSS v4, and shadcn/ui, built with Bun.

## Requirements

- [uv](https://docs.astral.sh/uv/) for Python packages and environments
- [Bun](https://bun.sh/) for JavaScript/TypeScript packages (version in `.bun-version`)
- [Docker](https://www.docker.com/) for local Postgres, Redis, and MinIO (also
  required by the integration tests)

## Quick Start

Install dependencies:

```shell
uv sync --locked
```

```shell
bun install --frozen-lockfile
```

Start the local services (Postgres, Redis, MinIO, Restate):

```shell
docker-compose up -d
```

If another local service already uses port `8080`, set
`RESTATE_INGRESS_PORT=8081` and `RESTATE_INGRESS_URL=http://localhost:8081`
in `.env` before starting the services.

The agent chat connects to providers configured under **Agents → AI credentials**.
A local [Ollama](https://ollama.com/) endpoint is configured with
`AGENTS_OLLAMA_BASE_URL` (set to `http://localhost:11434/v1` in the development
`.env`) and shown as a managed entry there. OpenCode Zen/Go are connected with an
API key. Pull any Ollama model you want to chat with:

```shell
ollama pull qwen2.5:0.5b
```

Apply the database migrations:

```shell
cd backend
uv run alembic upgrade head
```

Run the backend (serves on <http://localhost:8000>):

```shell
cd backend
uv run python run_app_locally.py
```

When running through `run_app_locally.py`, a dev-only helper automatically
registers the agent endpoint with Restate, retrying until the server is
accepting requests. If registration is unavailable or the deployment URL
differs, run this manually:

```shell
restate deployments register http://host.docker.internal:8000/restate --force --use-http1.1
```

Vercel deployments are registered by
`.github/workflows/register-restate.yaml` when Vercel promotes a deployment or
successfully builds a preview. Production uses the shared `GitEdgeAgentRuns`
service; previews advertise a branch-scoped service such as
`GitEdgeAgentRunsPreview-feat-agents` (derived from
`VERCEL_GIT_COMMIT_REF` in `backend/app/agents/main.py`), so a preview can
never take over production runs. Closing a pull request removes the preview's
Restate deployments via `.github/workflows/neon-branch-cleanup.yaml`.
Configure `RESTATE_ADMIN_URL`, `RESTATE_AUTH_TOKEN`, and optionally
`VERCEL_PROTECTION_BYPASS_TOKEN` as repository secrets.

In another terminal, run the frontend (serves on <http://localhost:5173> and
proxies `/api` to the backend):

```shell
bun run dev
```

Then open <http://localhost:5173/> and log in with the `FIRST_SUPERUSER` and
`FIRST_SUPERUSER_PASSWORD` from `.env`.

## Configuration

Settings are loaded from the top-level `.env` file into `Settings`
(`backend/app/config.py`). The most important variables:

| Variable | Purpose |
| --- | --- |
| `PROJECT_NAME` | Display name of the project. |
| `SECRET_KEY` | JWT signing key. Must not be `changethis` outside development. |
| `AGENT_CREDENTIALS_KEY` | Key for encrypting stored agent provider credentials. Must not be `changethis` outside development. |
| `DATABASE_URL` | PostgreSQL connection URL (the `psycopg` driver is applied automatically). |
| `FIRST_SUPERUSER` / `FIRST_SUPERUSER_PASSWORD` | Initial admin account created on startup. |
| `REDIS_KIND` / `REDIS_URL` / `REDIS_PASSWORD` | Redis backend (`redis` or Upstash `rest`) used for Git refs. |
| `BLOB_STORAGE_KIND` | `s3` (MinIO/S3) or `vercel` (Vercel Blob) for Git objects. |
| `S3_ENDPOINT` / `S3_ACCESS_KEY` / `S3_SECRET_KEY` / `S3_BUCKET` | Credentials and endpoint for the S3/MinIO blob store. |
| `BLOB_STORE_ID` / `VERCEL_BLOB_ACCESS` | Store ID (for OIDC auth with `VERCEL_OIDC_TOKEN`, both injected by Vercel) and access mode for the Vercel Blob store. Outside Vercel, `BLOB_READ_WRITE_TOKEN` is used as a fallback. |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_TLS` / `SMTP_USER` / `SMTP_PASSWORD` | Outgoing email server. |
| `EMAILS_FROM_EMAIL` / `EMAILS_FROM_NAME` | From address and name for outgoing email. |
| `VERCEL_ENV` / `VERCEL_GIT_COMMIT_REF` / `FRONTEND_HOST` | Deployment environment, Git branch (used to scope preview Restate services), and production frontend origin (see below). |
| `RESTATE_INGRESS_URL` / `RESTATE_AUTH_TOKEN` | Restate ingress used to submit durable agent runs. |
| `RESTATE_ADMIN_URL` | Restate Admin API used by the local registration helper. |
| `RESTATE_IDENTITY_PUBLIC_KEY` | Public key used by Restate to sign requests to the mounted endpoint. |
| `AGENTS_OLLAMA_BASE_URL` | Ollama OpenAI-compatible base URL. Leave it unset to disable Ollama. |
| `AGENTS_MAX_ACTIVE_RUNS` / `AGENTS_MAX_REQUESTS` | Per-user active run limit and per-turn model request limit. |

OpenCode API keys are configured per account in the UI and encrypted with
`AGENT_CREDENTIALS_KEY`; they are never returned to the browser. Ollama uses the
deployment-managed endpoint above and cannot be edited or removed per account.
Generate a key with:

```shell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Changing this key makes existing stored provider credentials unreadable, so
re-enter them after rotating the key.

Email sending is disabled unless both `SMTP_HOST` and `EMAILS_FROM_EMAIL` are
set. In development, default secrets only produce warnings; in preview and
production they raise an error at startup.

Activity notifications are available from the inbox icon or `/notifications`.
Repository owners and watchers, discussion authors and participants, and mentioned
users receive relevant updates; users do not receive their own activity.
In **Settings → Notifications**, choose notification center only (the default) or
email and notification center. Email uses the SMTP settings above and links back
to the discussion. **Manage** in the inbox configures repository categories;
unsubscribing mutes a thread, while dismissing archives an entry for later restore.

### Dynamic CORS origins

The allowed CORS origins are computed by a single property,
`Settings.cors_origins` in `backend/app/config.py`, based on the current
environment. This lets preview deployments of the frontend call the backend
without manually editing URLs per branch.

#### `VERCEL_ENV`

Vercel injects `VERCEL_ENV` automatically with one of `production`, `preview`
or `development`. The backend switches on it:

| Environment  | Allowed origins                                                          |
| ------------ | ------------------------------------------------------------------------ |
| `production` | `FRONTEND_HOST` (fixed allowlist, the real frontend domain)               |
| `preview`    | Frontend preview host(s) parsed from `VERCEL_RELATED_PROJECTS`            |
| `development`| `http://localhost:5173` and `http://127.0.0.1:5173` (Vite dev server)     |

#### Related Projects and `VERCEL_RELATED_PROJECTS`

Each project declares its related projects in its `vercel.json`:

```json
{
  "relatedProjects": ["prj_<other-project-id>"]
}
```

Vercel then injects `VERCEL_RELATED_PROJECTS` (JSON) into that project's
deployments. The backend's `vercel.json` lists the frontend project, so backend
previews learn the frontend preview host from the `preview.customEnvironment` /
`preview.branch` fields.

Parsing is defensive: missing or malformed JSON logs a warning and yields no
origins rather than crashing (preview simply stays locked down). All origins are
normalized to `scheme://host` (HTTPS is assumed for bare hosts) and deduplicated,
and `*` is never used, so `allow_credentials=True` stays valid.

#### Local development

Nothing extra to configure: the repo `.env` sets `VERCEL_ENV=development`, so the
backend allows the Vite dev server origins automatically.

## Development

### Backend

The backend code lives in `backend/app/`. Dependencies are managed with
[uv](https://docs.astral.sh/uv/). From the repository root, install everything
with:

```shell
uv sync --locked
```

Make sure your editor uses the virtual environment at `.venv/bin/python`.

### Frontend

The frontend lives in `frontend/` and is built with [Vite](https://vitejs.dev/),
[React](https://react.dev/), [TypeScript](https://www.typescriptlang.org/),
[TanStack Query](https://tanstack.com/query), [TanStack Router](https://tanstack.com/router),
and [Tailwind CSS](https://tailwindcss.com/). See `frontend/package.json` for all
available scripts.

Run `bun run fallow` from the repository root to check unused code, dependencies,
duplication, and complexity. Each analysis fails on findings. Health allows up to
45 cyclomatic complexity, 45 cognitive complexity, and a CRAP score below 450,
with no per-function exceptions.

Pre-commit runs the full Fallow suite when JavaScript, TypeScript, CSS, MDX,
package manifests, `bun.lock`, or `.fallowrc.json` change. Each run scans the full
project, including application code, tests, stories, and email templates, using
`.fallowrc.json`. Generated API client and route-tree files are excluded, and
vendored shadcn components are excluded from health analysis.

#### Storybook

Run the component explorer:

```shell
bun run --filter frontend storybook
```

Storybook runs at <http://localhost:6006>. The MCP addon exposes component
documentation and story development tools at <http://localhost:6006/mcp> while
the dev server is running. Add that URL as an HTTP MCP server in your agent's
configuration. Component manifests are enabled for the documentation tools.

Build the static Storybook with `bun run --filter frontend build-storybook`.
Both scripts disable all Storybook telemetry, including the startup event.

### GitEdge Actions

Workflows in `.gitedge/workflow/` use GitHub/Gitea Actions syntax. The Bun
compiler in `packages/actions-compiler` validates them with the official
`@actions/workflow-parser` and emits version-one JSON IR. The independent
`packages/actions-runner` agent validates its execution schema and evaluates
runtime expressions using `@actions/expressions`. Each job gets its own Docker
container or Vercel Sandbox. Prepared images contain actions and toolchains;
checkout transfers source at the immutable commit. JavaScript actions run under
Node, while the agent runs under Bun.

Start the local compiler from the repository root:

```shell
bun run --filter @gitedge/actions-compiler dev
```

Set `ACTIONS_COMPILER_URL=http://127.0.0.1:8765/api/compile` on the backend.
`COMPILER_PORT` changes the default port. Local unauthenticated access is limited
to loopback in development; production uses an on-demand Function and never
starts a compiler subprocess. Build the agent with
`bun run --filter @gitedge/actions-runner build` before preparing an image or
snapshot. Prepared runner labels support x64 Linux.

Supported events are push, pull request and manual dispatch. Static matrices
support include/exclude and require `fail-fast: false` for multiple variants.
Filters and `hashFiles` use [Bun.Glob](https://bun.com/docs/runtime/glob) patterns
with ordered exclusion and re-inclusion. Dynamic matrices,
reusable workflows, containers/services, concurrency and deployment environments
fail explicitly. Permissions are limited to `contents: read`. Compiler requests,
source and IR are bounded to 2, 1 and 4 MiB respectively; invalid workflows
return structured 422 diagnostics.

### Disabling sign-ups

Self-service registration can be turned off by setting the matching variables on
both projects:

- `SIGNUPS_ENABLED` (backend, default `true`) — when `false`,
  `POST /api/v1/users/signup` responds with `403` and no account is created.
- `VITE_SIGNUPS_ENABLED` (frontend, default `true`) — when `false`, the
  "Sign up" link is hidden on the login page and `/signup` redirects to
  `/login`.

Set both to `false` to close registration end to end.

### Database migrations

Migrations live in `backend/migrations/`. Create and apply them from the
`backend/` directory:

```shell
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```

## Testing

### Backend unit tests

```shell
cd backend
uv run pytest tests/unit
```

With coverage:

```shell
cd backend
uv run coverage run -m pytest tests/unit
uv run coverage report
```

### Backend integration tests

Integration tests use Docker (testcontainers for Postgres, Redis, MinIO, and
Mailpit), without starting the frontend or a browser:

```shell
cd backend
uv run pytest tests/integration
```

### Browser end-to-end tests

End-to-end tests use the same Docker services, Bun, and Playwright. Install the
browsers once, then run:

```shell
cd backend
uv run playwright install chromium --with-deps
uv run pytest --tracing=retain-on-failure tests/e2e
```

Run these suites in separate pytest processes, as in GitHub Actions, to keep
Playwright's event loop separate from pytest-asyncio.

For more information on writing and running Playwright tests, see the official
[Playwright documentation](https://playwright.dev/docs/intro).

### Frontend tests

```shell
bun run test:frontend
```

API requests are intercepted by MSW. Import `server` from `@/test/server` and
register handlers from `@/client/msw.gen` with `server.use(...)` in each test or
`beforeEach`. The Hey API MSW plugin generates these typed handlers alongside
the client. Handlers are reset after each test, and unhandled requests are errors.
Use `vi.mock()` for non-API dependencies such as navigation.
The ast-grep pre-commit hook rejects API client and TanStack Query module mocks,
direct API client spies or replacements, and global fetch stubs in frontend tests.

### Actions compiler and runner tests

```shell
bun run typecheck:actions
bun run test:actions
```

The root Vitest projects configuration runs compiler and agent tests together
under Bun, including compilation-to-execution integration tests. Frontend tests
and V8 coverage run under Node. `bun run test` runs both groups. The workflow in
`.gitedge/workflow/` symlinks to its GitHub definition. CI reads `.bun-version`;
Renovate groups updates with the root `packageManager` and Docker Bun image.
Snapshot preparation restores the executing Bun version.

## Linting and formatting

Run all pre-commit hooks (ruff, ty, biome, codespell, deptry, and more):

```shell
pre-commit run --all-files
```

Type checking alone:

```shell
pre-commit run ty --all-files
```

## API client

The frontend uses an auto-generated TypeScript client (`frontend/src/client/`)
based on the backend's OpenAPI schema. Regenerate it whenever the backend API
changes:

```shell
bash ./scripts/generate-client.sh
```

A pre-commit hook runs the same script, so commit the regenerated client along
with the backend changes.

## Email templates

Transactional emails are React components in `packages/react-email/emails/`.
Preview them locally:

```shell
bun run email:dev
```

Export the compiled HTML into the backend templates directory:

```shell
bun run email:export
```

The root `css-tree` development dependency lets the React Email CLI resolve its
external CSS parser when rendering files in the backend templates directory.

## Deployment

GitEdge deploys its frontend and backend to separate
[Vercel](https://vercel.com/) projects, each with its own configuration. The backend build runs
`backend/scripts/prestart.sh` to apply migrations and seed initial data. Preview
deployments discover each other's URLs through Vercel's related projects, which
also feeds the dynamic CORS allowlist described above.

### Actions compiler Function

Deploy the compiler with project root `packages/actions-compiler` and source
files outside that root enabled for the workspace lockfile. Its `vercel.json`
selects Vercel's managed Bun 1.4.x runtime and a ten-second duration limit;
`api/compile.ts` uses the native `Bun.serve()` entrypoint described in the
[Bun runtime documentation](https://vercel.com/docs/functions/runtimes/bun).

Enable Vercel Authentication on the compiler and OIDC on the backend. Configure
[Trusted Sources](https://vercel.com/docs/deployment-protection/methods-to-bypass-deployment-protection/trusted-sources)
to allow backend preview → compiler preview and backend production → compiler
production. Set `COMPILER_CALLER_PROJECT_ID` on the compiler to the backend's
project ID, and `ACTIONS_COMPILER_URL` on the backend to the HTTPS `/api/compile`
endpoint. The Python SDK obtains the backend's current OIDC identity and
forwards `x-vercel-trusted-oidc-idp-token`. The compiler verifies its signature,
expiry, project and matching environment with `@vercel/oidc-verify`; missing identity
or configuration fails closed. No shared compiler secret is used.

### Actions observability

The compiler and runner report only explicitly instrumented operations and
sanitized internal failures to Sentry. Configure the compiler Function with
`SENTRY_DSN` and optionally `SENTRY_SAMPLE_RATE` (0–1, default 1); the deployment
provides the environment and Git commit release. Configure the trusted runner
launcher (not the workflow environment) with `GITEDGE_RUNNER_SENTRY_DSN` and
optionally `GITEDGE_RUNNER_SENTRY_ENVIRONMENT`, `GITEDGE_RUNNER_SENTRY_RELEASE`,
and `GITEDGE_RUNNER_SENTRY_SAMPLE_RATE` (0–1, default 1). Use a dedicated Sentry
project DSN for each component. These variables are not inherited by workflow
subprocesses. Without a DSN, or in the development environment, telemetry is
disabled. Workflow source, token headers, step output, and job secrets are not
collected; ordinary invalid workflows and failing job steps are not reported
as Sentry exceptions.

## License

[MIT](LICENSE)

See [the authorization model](backend/resources/authorization/README.md) for repository roles, organization membership, teams, and Git authentication.
