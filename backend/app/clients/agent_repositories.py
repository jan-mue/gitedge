"""Use the sandbox's Git executable for local work and GitEdge smart HTTP."""

import uuid  # noqa: TC003 - Restate evaluates run_typed callback annotations
from collections.abc import Awaitable, Callable  # noqa: TC003 - Restate callback annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic_ai.workspaces import CommandResult, Workspace, WorkspaceBackend

from app.clients.repositories import RepositoryStore  # noqa: TC001 - Restate callback annotations
from app.config import settings
from app.exceptions import InvalidInputError
from app.schemas.agent_git import AgentGitToken

if TYPE_CHECKING:
    from app.entities.repositories import Repository


def git_url(repository: Repository) -> str:
    """Return the credential-free URL of the selected GitEdge repository."""
    if not settings.AGENTS_GIT_BASE_URL:
        raise InvalidInputError("Configure AGENTS_GIT_BASE_URL with a GitEdge URL reachable from the sandbox")
    base = str(settings.AGENTS_GIT_BASE_URL).rstrip("/")
    return f"{base}/{repository.owner.name}/{repository.name}.git"


def git_environment(
    user_id: uuid.UUID, repositories: list[Repository], *, write: bool
) -> tuple[dict[str, str], dict[str, str]]:
    """Scope each HTTP header to one remote and keep secrets separate for shell redaction."""
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": str(len(repositories))}
    secrets = {}
    for index, repo in enumerate(repositories):
        grant = AgentGitToken(user_id=user_id, repository_id=repo.id, write=write)
        env[f"GIT_CONFIG_KEY_{index}"] = f"http.{git_url(repo)}.extraHeader"
        secrets[f"GIT_CONFIG_VALUE_{index}"] = f"Authorization: Bearer {grant.encode()}"
    return env, secrets


@dataclass
class SandboxGit:
    """A working tree and its authorized GitEdge remote."""

    workspace: Workspace
    repository: Repository
    user_id: uuid.UUID

    @property
    def root(self) -> str:
        """Return the same path across repository renames and sandbox restores."""
        return f"/workspace/{self.repository.id}"

    async def git(self, *args: str) -> str:
        """Run local Git commands in this checkout."""
        result = await self.workspace.run(["git", "-C", self.root, *args], timeout=300)
        if result.exit_code:
            raise InvalidInputError(result.stderr.strip() or "Git command failed")
        return result.stdout.strip()

    async def clone(self) -> None:
        """Stage a fresh checkout so retries leave existing work alone."""
        if not await self.workspace.exists(f"{self.root}/.git"):
            staging = f"{self.root}.clone"
            if await self.workspace.exists(staging):
                await self.workspace.remove(staging)
            env, secrets = git_environment(self.user_id, [self.repository], write=False)
            clone = await self.workspace.run(
                ["git", "-c", "http.followRedirects=false", "clone", "--", git_url(self.repository), staging],
                env=env | secrets,
                timeout=300,
            )
            if clone.exit_code:
                raise InvalidInputError("Git clone failed. Check connectivity and repository permissions.")
            result = await self.workspace.run(["mv", "-T", "--", staging, self.root])
            if result.exit_code:
                raise InvalidInputError(result.stderr.strip())
        if not await self.git("branch", "--list"):
            await self.git("symbolic-ref", "HEAD", f"refs/heads/{self.repository.default_branch}")
            await self.git(
                "-c",
                "user.name=GitEdge",
                "-c",
                "user.email=agents@gitedge.invalid",
                "commit",
                "--allow-empty",
                "-m",
                "Initialize agent workspace",
            )


async def configure_git(
    sandbox: WorkspaceBackend, repository_ids: list[uuid.UUID], author_name: str, author_email: str
) -> None:
    """Configure a normal Git identity and ignore application-owned setup metadata."""
    workspace = Workspace(sandbox)
    for repository_id in repository_ids:
        root = f"/workspace/{repository_id}"
        for setting, value in (("user.name", author_name), ("user.email", author_email)):
            result = await workspace.run(["git", "-C", root, "config", setting, value])
            if result.exit_code:
                raise InvalidInputError(result.stderr.strip() or "Unable to configure Git identity")
        exclude = f"{root}/.git/info/exclude"
        contents = await workspace.read_text(exclude)
        if ".gitedge/agents/" not in contents.splitlines():
            await workspace.write_text(exclude, contents.rstrip("\n") + "\n.gitedge/agents/\n")


async def run_setup_script(workspace: Workspace, root: str) -> CommandResult:
    """Run the repository's optional setup script from its root."""
    script = ".gitedge/agents/setup.sh"
    if not await workspace.exists(f"{root}/{script}"):
        return CommandResult(exit_code=0, stdout="", stderr="")
    return await workspace.run(["bash", script], cwd=root, timeout=900)


async def prepare_environment(
    sandbox: WorkspaceBackend,
    repositories: RepositoryStore,
    user_id: uuid.UUID,
    repository_ids: list[uuid.UUID],
    script: str,
    instructions: str,
    execute: Callable[[Workspace, str], Awaitable[CommandResult]] = run_setup_script,
) -> list[dict[str, str | int]]:
    """Check out selected repositories and run their setup scripts."""
    results: list[dict[str, str | int]] = []
    workspace = Workspace(sandbox)
    for repository_id in repository_ids:
        repo = SandboxGit(workspace, await repositories.get(repository_id), user_id)
        await repo.clone()
        path = repo.root
        if script:
            await workspace.write_bytes(f"{path}/.gitedge/agents/setup.sh", script.encode())
        if instructions:
            await workspace.write_bytes(f"{path}/.gitedge/agents/instructions.md", instructions.encode())
        result = await execute(workspace, path)
        results.append(
            {
                "repository": str(repository_id),
                "exit_code": result.exit_code,
                "output": (result.stdout + result.stderr)[-4000:],
            }
        )
    return results
