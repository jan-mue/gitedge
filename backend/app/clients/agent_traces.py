"""Capture and persist line attribution independently of conversation storage."""

import re
import shlex
import uuid
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, TypedDict, override

from pydantic_ai.workspaces import Workspace, WorkspaceBackend
from sqlalchemy import delete

from app.entities.agents import AgentTrace, AgentTraceRange

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.entities.agents import AgentConversation, AgentRun


class TraceFile(TypedDict):
    """One generated file range in an Agent Trace record."""

    path: str
    start_line: int
    end_line: int


class RepositoryTrace(TypedDict):
    """Normalized input to the attribution store."""

    repository_id: str
    revision: str
    files: list[TraceFile]


async def capture_worktrees(sandbox: WorkspaceBackend, repository_ids: list[uuid.UUID]) -> dict[str, str]:
    """Record working trees with a temporary index, preserving the user's staging area."""
    trees: dict[str, str] = {}
    workspace = Workspace(sandbox)
    for repository_id in repository_ids:
        root = f"/workspace/{repository_id}"
        index = f"/opt/gitedge/trace-{repository_id}.index"
        command = f"cd {shlex.quote(root)} && export GIT_INDEX_FILE={index}; git read-tree HEAD && git add -A && git write-tree"
        result = await workspace.run(["bash", "-c", command], timeout=300)
        if result.exit_code:
            raise RuntimeError(result.stderr)
        trees[str(repository_id)] = result.stdout.strip()
    return trees


async def capture_traces(
    sandbox: WorkspaceBackend, repository_ids: list[uuid.UUID], baseline: dict[str, str]
) -> list[RepositoryTrace]:
    """Attribute this turn's changes, including new files, rather than the whole session."""
    traces: list[RepositoryTrace] = []
    current = await capture_worktrees(sandbox, repository_ids)
    for repository_id in repository_ids:
        root = f"/workspace/{repository_id}"
        before = shlex.quote(baseline[str(repository_id)])
        after = shlex.quote(current[str(repository_id)])
        result = await Workspace(sandbox).run(
            [
                "bash",
                "-c",
                f"cd {shlex.quote(root)} && git rev-parse HEAD && git diff --no-ext-diff --no-color --unified=0 {before} {after} --",
            ],
            timeout=300,
        )
        if result.exit_code:
            raise RuntimeError(result.stderr)
        revision, _, diff = result.stdout.partition("\n")
        path = ""
        files: list[TraceFile] = []
        for line in diff.splitlines():
            if line.startswith("+++ b/"):
                path = line[6:]
            elif path and (match := re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)):
                start, count = int(match[1]), int(match[2] or 1)
                if start > 0 and count > 0:
                    files.append(TraceFile(path=path, start_line=start, end_line=start + count - 1))
        traces.append(RepositoryTrace(repository_id=str(repository_id), revision=revision, files=files))
    return traces


class AgentTraceStore(ABC):
    """Persist per-run file attribution independently of conversation metadata."""

    @abstractmethod
    async def save(self, run: AgentRun, conversation: AgentConversation, traces: list[RepositoryTrace]) -> None:
        """Replace a run's attribution records with the captured files and ranges."""


class SQLAgentTraceStore(AgentTraceStore):
    """Store Agent Trace headers and ranges in the request or run database session."""

    def __init__(self, db: AsyncSession) -> None:
        """Use the request or durable invocation's database session."""
        self.db = db

    @override
    async def save(self, run: AgentRun, conversation: AgentConversation, traces: list[RepositoryTrace]) -> None:
        """Replace existing attribution so durable retries remain idempotent."""
        await self.db.execute(delete(AgentTrace).where(AgentTrace.run_id == run.id))
        for item in traces:
            trace = AgentTrace(
                id=uuid.uuid4(),
                run_id=run.id,
                repository_id=uuid.UUID(item["repository_id"]),
                revision=item["revision"],
            )
            self.db.add(trace)
            self.db.add_all(
                [
                    AgentTraceRange(
                        trace_id=trace.id,
                        conversation_id=conversation.id,
                        model_id=run.model.replace(":", "/", 1),
                        conversation_url=f"/agents?conversation={conversation.id}",
                        **file,
                    )
                    for file in item["files"]
                ]
            )
        await self.db.commit()
