# GitEdge Agents (experimental)

Agents execute in the Python backend, with Restate journaling model and tool
calls. Only tool commands execute in sandboxes. `/api/v1/agents` requires the
existing Bearer authentication and checks ownership and repository access.
Each submission starts one `GitEdgeAgentRuns` service invocation. The run loads
its authorized session and conversation, prepares compute, executes the agent,
persists the conversation, and records the terminal state. Restate is responsible
for durable execution of that run only; conversation records and immutable
message entries live in PostgreSQL behind a `ConversationStore` implementation.
Postgres revisions reject concurrent saves instead of serializing all runs
through a Restate virtual object. Conversation data is saved before stopping
compute; failure status/events are saved before best-effort cleanup.

## Configuration

The agent workspace is always enabled. Running agents requires the following
infrastructure and configuration:

- A persistent `AGENT_CREDENTIALS_KEY` for encrypted provider connections.
- `RESTATE_INGRESS_URL`, `RESTATE_AUTH_TOKEN`, and
  `RESTATE_IDENTITY_PUBLIC_KEY` for Restate Cloud. Identity verification is
  mandatory outside development.
- Set `AGENTS_GIT_BASE_URL` to the GitEdge backend reachable from inside the
  sandbox. Use HTTPS for deployed environments and share the same persistent
  `SECRET_KEY` between the runner and the Git HTTP server. For local development,
  use `http://host.docker.internal:8000` with the backend listening on an
  interface reachable from the sandbox. Enable the network option below for
  your provider. This also exposes other reachable services to repository code.
- `AGENTS_SANDBOX_IMAGE` selects a [shared image](#shared-sandbox-image) for
  new workspaces on all three providers. It takes precedence over the local
  Docker and Smol image settings. Existing workspaces and snapshots keep their
  original filesystems.
- `AGENTS_SANDBOX=vercel` for native Vercel snapshots and deployment OIDC.
  Without a shared image, Vercel selects its default image.
- `AGENTS_SANDBOX=docker` for local Docker containers through the upstream
  `DockerContainer`. This is the default on Intel Macs, where Smol's virtualization
  is unavailable. Configure `AGENTS_DOCKER_IMAGE` (development default
  `gitedge-agent-runtime:dev`), `AGENTS_DOCKER_CPUS` (default 2), and
  `AGENTS_DOCKER_MEMORY_MB` (default 2048). Git requires
  `AGENTS_DOCKER_ALLOW_INTERNET_ACCESS=true`. A container shares the host kernel,
  which is a weaker boundary than a VM. Docker keeps the container running
  between turns. Find leftover containers with
  `docker ps --filter label=ai.pydantic.workspace=true`.
- `AGENTS_SANDBOX=smol` (the default elsewhere) for local smolvm microVMs through the upstream
  `SmolSandboxBackend`. The `smol` harness extra is installed on supported
  platforms. Configure `AGENTS_SMOL_IMAGE`, `AGENTS_SMOL_CPUS` (default 2), and
  `AGENTS_SMOL_MEMORY_MB` (default 2048). Git requires
  `AGENTS_SMOL_ALLOW_INTERNET_ACCESS=true`.
  The default image is `node:22.18.0-bookworm`. SmolVM pulls its own images
  from the registry and cannot use a tag that exists only in local Docker.
  Smol requires Apple silicon/macOS or Linux x86_64/aarch64 with access to
  `/dev/kvm`; local VM reattachment requires the same host/OS user.
  Native checkpoint capture also needs host `e2fsprogs` (`mkfs.ext4` on `PATH`),
  or the storage template described by smolvm's runtime error. Store checkpoints
  in `AGENTS_SMOL_CHECKPOINT_DIR` (default `~/.gitedge/checkpoints`). Keep this
  directory private: checkpoints contain the VM's filesystem, RAM, and processes.
- Set `AGENTS_OLLAMA_BASE_URL` to an Ollama endpoint such as
  `http://localhost:11434/v1` to enable deployment-managed models.
- The development `.env` selects Docker. Build the image locally with
  `docker build -t gitedge-agent-runtime:dev dev/agents`.

### Shared sandbox image

The [publish workflow](../.github/workflows/agent-image.yaml) builds
`dev/agents/Dockerfile` for Linux amd64 and arm64. Pull requests build and
load the local Docker image for integration tests without registry access.

1. Configure a [Vercel Container Registry OIDC policy](https://vercel.com/docs/container-registry/github-actions)
   with read-write access limited to the backend project. Restrict the GitHub
   issuer to your repository, owner audience and `refs/heads/main`.
2. Set the GitHub Actions repository variables `VERCEL_TEAM_ID` (the `team_…`
   ID) and `VCR_REPOSITORY` (for example
   `jan-mue-projects/gitedge-backend/agent-runtime`, without a host or tag).
   Publishing stays disabled until both are set.
3. Run **Publish agent sandbox image** on `main`, or push a change to
   `dev/agents/` on `main`. Wait for the image to be ready in Vercel. The
   workflow tags the image with the full Git commit SHA.
4. Set `AGENTS_SANDBOX_IMAGE` locally and in the backend deployment to the
   same fully qualified reference. For example, replace `COMMIT_SHA` below
   with the published commit. For immutable releases, use the image index
   digest (`@sha256:…`) in place of the tag.

   ```dotenv
   AGENTS_SANDBOX_IMAGE=vcr.vercel.com/jan-mue-projects/gitedge-backend/agent-runtime:COMMIT_SHA
   ```

For private images, authenticate on the host with `vercel vcr login docker`
from the linked project. Refresh the login when it expires. Make sure the
account running SmolVM can read the registry credentials. Keep credentials
out of the sandbox. To switch providers, change only `AGENTS_SANDBOX`.

### OpenCode Zen and Go

Save an account-owned API key using **AI credentials**. The workspace lists
completion models from the connected provider's catalog, using identifiers
such as `opencode-zen:gpt-5.5` and `opencode-go:minimax-m3`. Credentials stay
in the backend and are excluded from the workspace and Restate journal.
Durable turns send GitEdge's user agent and a stable `x-opencode-session` header
using the conversation ID.

Go endpoints require an active Go subscription, including for their free models.
See the [inference API](https://opencode.ai/docs/console/api/inference) and
[harness guidance](https://opencode.ai/docs/console/harnesses).

The SDK app is mounted natively with `app.mount("/restate", restate_app())`.
The Restate handler uses `uncalled-for` to resolve its own dependencies.
The SDK owns streaming, identity verification, and shutdown signaling; the parent
FastAPI app owns lifespan. Register an
immutable Vercel deployment URL with Restate, using HTTP/1.1 and any required
Vercel deployment protection bypass header. Keep earlier deployments available
until their invocations finish. This Python/FastAPI/Vercel combination still
requires deployment-level recovery and timeout validation.

`run_app_locally.py` keeps hot reload enabled and bounds graceful shutdown to
five seconds. Active SSE clients reconnect after a reload; unfinished Restate
work resumes from its journal instead of holding the old development worker open.

`AgentRunnerService` receives an agent factory scoped to one invocation.
After authorization and workspace preparation, the factory opens the account
model and supplies either `SetupAgentDeps` or `CodingAgentDeps`. Only coding
agents receive the `GitEdge` capability. Issue and pull request tools use the
account's permissions on any GitEdge repository, including repositories outside
the environment. Opening a PR requires published branches in the target repository.
Shell Git credentials remain limited to repositories attached to the environment.
The tools are `create_pull_request`,
`update_pull_request`, `create_issue` and `update_issue`.
The Vercel capability and workspace adapter
live in `app/sandboxes/vercel.py`; Smol and Docker use the upstream
`SmolSandbox`/`SmolSandboxBackend` and `DockerContainer`/`DockerContainerBackend`
directly. There is no shared sandbox lifecycle hierarchy or custom provider
implementation. Smol imports stay lazy so the application starts on hosts without
the Smol extra. SDK clients remain open through the response and close at the
dependency's request-scope teardown.

## Setup and snapshots

Create a private environment containing one or more authorized repositories,
then create a setup session. Setup runs `git clone` inside the sandbox at
`/workspace/<repository UUID>` and preserves existing checkouts on retry.
The setup clone receives a five-minute read-only token. Each coding turn
provides the shell with a fresh 15-minute Git credential for each selected
repository. Git reads URL-specific HTTP headers from its process environment.
GitEdge checks the account's live permissions on each request. The runner
keeps tokens out of remote URLs and on-disk Git config. Commands and their
children can read these temporary credentials, so use trusted repository code.

The agent runs ordinary `git branch`, `git switch`, `git commit`, `git pull`
and `git push -u origin <branch>` commands in the shell. Setup metadata stays
in `.git/info/exclude`. A force-add can still include it in a commit.

A single conversation can publish multiple branches and open a PR for each
one. PR tools work with published branches. Pushing follow-up commits updates
the branch independently of edits to the PR title, body or state.

The setup script and instructions are written to
`.gitedge/agents/setup.sh` and `.gitedge/agents/instructions.md`.

A coding session requires a successful setup snapshot and forks that image.
Each turn resumes its session image, runs the backend harness, snapshots the
machine, stops compute, and saves the PydanticAI conversation. Conversation
heads and immutable message entries use separate relational tables guarded by
optimistic revisions.

Vercel uses native filesystem snapshots and `SnapshotSource` to create new
sandboxes from them. Snapshot capture stops the Vercel session. Snapshots expire
30 days after their last use by default, according to the provider's retention
policy.

Smol uses its SDK's native `AsyncMachine.checkpoint` and `restore_checkpoint`,
accessed through the upstream backend's `get_sandbox`. Checkpoint files are
independent of their source VM and survive its deletion; multiple restored VMs
diverge independently. They preserve RAM/processes as well as disk, and restore
the captured resource/device shape rather than applying the new-VM CPU/memory
settings. OS, architecture, CPU-feature, and runtime-format compatibility are
checked by smolvm. There are no custom filesystem archives or baseline scripts.
Checkpoint paths are application-owned, never accepted from untrusted input.

Docker has no snapshot or fork operation. Its saved image is the running
container's ref: after a turn, the container is left running and the ref is saved
as the session image. Later turns attach to that same container, preserving files
and processes without a custom snapshot mechanism. Containers created by the
harness carry the `ai.pydantic.workspace=true` label and are not removed
automatically, so clean them up when an environment is retired.

Kubernetes agent-sandbox support is removed until upstream native snapshots
support the required development/runtime environments.

All providers expose PydanticAI's `WorkspaceBackend` and `SupportsCommands`.
Commands use `run`; file operations use `Workspace`'s `read_bytes`/`write_bytes`
and related methods. Agents receive the provider's native workspace directly;
there is no command-execution wrapper or application-owned receipt protocol.
`Coder`'s upstream shell owns detached jobs, output limits, and reattachment.
The application supplies a stable run ID so retried tool calls reuse the same
upstream job IDs. Setup scripts run through the native workspace and should be
idempotent if an interrupted, unjournaled setup step is retried.

## Streaming

AG-UI events are written to Redis Streams before delivery. Replay uses exclusive
Redis stream IDs supplied in `Last-Event-ID`; TCP Redis and Upstash REST both use
nonblocking polling. An atomic Lua operation deduplicates logical event IDs.
Native agent events, including upstream shell output, are saved separately to
reconstruct the adapter on Restate replay. Shell job handles and output files
remain in the sandbox, so a retried tool can reattach to its existing job.
Shell output events become command logs in the UI; setup stdout/stderr are
published after the native setup command returns. Browser transport reconnects with
its last received event cursor.

`RestateToolOrdering` is a PydanticAI capability that rebuilds the SDK's tool
turnstile from each completed model response, including journal replay. This
works around the streamed-tool initialization missing in restate-sdk
1.5.2–1.5.4 without patching the SDK or replacing its durable tool execution.

Permanent workspace failures (including damaged filesystem output and dead VMs)
are converted to `TerminalError` inside journaled tool execution, before the SDK
can retry them. Provider transport failures retain bounded step retries. Failed
turn cleanup is best-effort and cannot prevent the failure status/event from
being saved. Unexpected invocation failures stop automatically after three
attempts and pause for operator inspection rather than retrying indefinitely.

## Verification and remaining work

Run `uv run pytest tests/unit/test_agent_shell_events.py tests/unit/test_agent_cancellation.py`
from `backend` for command-log encoding and cooperative cancellation. Container tests
are in `tests/integration/agents`; they require a working Docker daemon and
sufficient disk for Restate, Ollama, Smol VMs/checkpoints, and `qwen3.5:0.8b`. Image
versions are pinned and tracked by Renovate. Locally the suite runs the Docker
workspace tests and skips Smol; in CI it runs both Docker and Smol variants, with
Smol skipping itself when virtualization is unavailable.

On macOS, Homebrew's `e2fsprogs` is keg-only. From `backend`, run native
checkpoint tests with its tools on the process's `PATH`, without modifying the
global shell configuration:

```shell
PATH="$(brew --prefix e2fsprogs)/sbin:$PATH" uv run pytest tests/integration/agents
```

Agent integration tests use real Docker containers or Smol VMs, Redis Streams,
MinIO repository storage, and Ollama models. Native checkpoint/fork tests exercise
Smol, while Docker tests verify native command/file behavior and container reuse
across turns. `tests/integration/agents/test_smol.py` checks the upstream
workspace's literal argv, environment, binary files, exit status, and fresh
filesystem reads. Smol tests skip only outside CI or if the SDK, host
virtualization, or native checkpoint prerequisites are unavailable.
Stream recovery interrupts a real model connection through a
forwarding proxy; these tests do not use mocks, fakes, or simulated models.

This is an experimental implementation, not a production release. Outstanding:

- The CPU Ollama tool-turn test can finish without executing the requested tool,
  leaving its filesystem assertion failing. The streamed-tool turnstile
  `KeyError` is covered by the compatibility capability described above. Text turns,
  stream recovery, native Smol checkpoint/fork isolation, and running-process
  preservation pass; Vercel transport tests remain unverified.
- The workspace ports the reference's sidebar/chat/composer structure; the full
  reference UI, environment editing, provider/account credential management,
  notification dismissal, and reconnecting active runs after a page reload are
  not complete.
- Native snapshot retention/garbage collection needs further work. Smol refs
  name local VMs and checkpoints are host files, so distributed workers need
  host affinity/shared checkpoint storage, and
  a worker crash can leave an orphan before its ref reaches the Restate journal.
- Runtime authorization should be rechecked when queued turns begin, and
  submissions need concurrency-conflict integration tests and quota enforcement.

Resolve these checks and gaps before production use.
