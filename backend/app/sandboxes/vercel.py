"""Vercel Sandbox as a PydanticAI capability and workspace backend."""

import asyncio
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.workspaces import (
    CommandResult,
    SupportsCommands,
    SupportsRunInDirectory,
    WorkspaceBackend,
    WorkspaceRef,
)
from vercel.sandbox import SnapshotSource

from app.config import settings
from app.sandboxes import command_argv, validate_timeout

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic_ai import RunContext
    from pydantic_ai.workspaces import WorkspaceCommand
    from vercel.sandbox import Sandbox, SandboxClient


class VercelSandboxBackend(WorkspaceBackend, SupportsCommands, SupportsRunInDirectory):
    """Use an injected standalone SDK client for native sandbox operations."""

    def __init__(
        self,
        client: SandboxClient,
        *,
        image: str | None = None,
        name: str | None = None,
        ref: WorkspaceRef | None = None,
        snapshot_id: str | None = None,
    ) -> None:
        """Defer creation/attachment until the first workspace operation."""
        if ref is not None and ref.provider != "vercel":
            raise ValueError("Expected a Vercel workspace ref")
        self.client = client
        self.image = image
        self.name = ref.id if ref is not None else name or f"gitedge-{uuid.uuid4()}"
        self._ref = ref
        self.snapshot_id = snapshot_id
        self.machine: Sandbox | None = None
        self.lock = asyncio.Lock()

    @property
    @override
    def ref(self) -> WorkspaceRef | None:
        return self._ref

    async def get_sandbox(self) -> Sandbox:
        """Create or attach once using the injected SDK client."""
        async with self.lock:
            if self.machine is None:
                if self._ref is not None:
                    self.machine = await self.client.get_sandbox(name=self._ref.id)
                else:
                    self.machine, _created = await self.client.get_or_create_sandbox(
                        name=self.name,
                        image=None if self.snapshot_id else self.image,
                        source=SnapshotSource(snapshot_id=self.snapshot_id) if self.snapshot_id else None,
                        persistent=True,
                        execution_time_limit=settings.AGENTS_SANDBOX_TIMEOUT,
                    )
                    self._ref = WorkspaceRef(provider="vercel", id=self.name)
                result = await self.machine.run_command(
                    "mkdir", ["-p", "/workspace", "/opt/gitedge"], capture_output=True, sudo=True
                )
                if result.returncode:
                    raise RuntimeError(result.stderr)
            return self.machine

    @override
    async def working_dir(self) -> str:
        await self.get_sandbox()
        return "/workspace"

    @override
    async def run(
        self,
        command: WorkspaceCommand,
        *,
        shell: bool = False,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> CommandResult:
        return await self.run_in_directory(command, cwd="/workspace", shell=shell, env=env, timeout=timeout)

    @override
    async def run_in_directory(
        self,
        command: WorkspaceCommand,
        *,
        cwd: str,
        shell: bool = False,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> CommandResult:
        validate_timeout(timeout)
        program, *args = command_argv(command, shell=shell, env=env)
        machine = await self.get_sandbox()
        result = await machine.run_command(
            program, args, cwd=cwd, env=env, capture_output=True, kill_after=timeout, sudo=True
        )
        return CommandResult(
            exit_code=result.returncode,
            stdout=(result.stdout or b"").decode(errors="replace"),
            stderr=(result.stderr or b"").decode(errors="replace"),
        )

    async def snapshot(self) -> str:
        """Use Vercel's native filesystem snapshots."""
        return (await (await self.get_sandbox()).snapshot()).id

    async def stop(self) -> None:
        """Fetch without resuming when cleanup is replayed on a fresh backend."""
        machine = self.machine or await self.client.get_sandbox(name=self.name)
        await machine.stop()
        self.machine = None


@dataclass(kw_only=True)
class VercelSandbox[AgentDepsT](AbstractCapability[AgentDepsT]):
    """Supply the injected Vercel client as a standard workspace capability."""

    client: SandboxClient
    image: str | None = None

    def backend(
        self, *, name: str | None = None, ref: WorkspaceRef | None = None, snapshot_id: str | None = None
    ) -> VercelSandboxBackend:
        """Provide the same image to runner-created and capability-created workspaces."""
        return VercelSandboxBackend(self.client, image=self.image, name=name, ref=ref, snapshot_id=snapshot_id)

    @override
    def get_workspace(self, ctx: RunContext[AgentDepsT], *, ref: WorkspaceRef | None) -> WorkspaceBackend | None:
        if ref is not None and ref.provider != "vercel":
            return None
        return self.backend(ref=ref)
