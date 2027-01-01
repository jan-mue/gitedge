"""Use the sandbox's Git executable for local work and GitEdge smart HTTP."""

import uuid  # noqa: TC003 - Restate evaluates run_typed callback annotations
from collections.abc import Awaitable, Callable  # noqa: TC003 - Restate callback annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dulwich.refs import Ref, check_ref_format
from pydantic_ai.workspaces import CommandResult, Workspace, WorkspaceBackend

from app.clients.repositories import RepositoryStore  # noqa: TC001 - Restate callback annotations
from app.config import settings
from app.exceptions import ConflictError, InvalidInputError
from app.schemas.agent_git import AgentGitToken, AgentPush

if TYPE_CHECKING:
    from app.entities.repositories import Repository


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

    @property
    def url(self) -> str:
        """Use a server-selected remote without embedded credentials."""
        if not settings.AGENTS_GIT_BASE_URL:
            raise InvalidInputError("Configure AGENTS_GIT_BASE_URL with a GitEdge URL reachable from the sandbox")
        base = str(settings.AGENTS_GIT_BASE_URL).rstrip("/")
        return f"{base}/{self.repository.owner.name}/{self.repository.name}.git"

    async def git(self, command: str, *args: str, push: AgentPush | None = None) -> str:
        """Run Git directly. Only the network command receives a temporary HTTP header."""
        argv = ["git"]
        remote = command in {"clone", "pull", "push"}
        env = {"GIT_TERMINAL_PROMPT": "0"}
        if remote:
            grant = AgentGitToken(user_id=self.user_id, repository_id=self.repository.id, push=push)
            env["GITEDGE_AUTH"] = f"Authorization: Bearer {grant.encode()}"
            argv.extend(
                [
                    "-c",
                    "http.followRedirects=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    f"--config-env=http.{self.url}.extraHeader=GITEDGE_AUTH",
                ]
            )
        if command != "clone":
            argv.extend(["-C", self.root])
        result = await self.workspace.run([*argv, command, *args], env=env, timeout=300)
        if result.exit_code:
            if remote:
                raise InvalidInputError(f"Git {command} failed. Check connectivity, permissions and remote history.")
            raise InvalidInputError(result.stderr.strip() or "Git command failed")
        return result.stdout.strip()

    async def clone(self) -> None:
        """Stage a fresh checkout so retries leave existing work alone."""
        if not await self.workspace.exists(f"{self.root}/.git"):
            staging = f"{self.root}.clone"
            if await self.workspace.exists(staging):
                await self.workspace.remove(staging)
            await self.git("clone", "--", self.url, staging)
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

    async def pull(self, branch: str) -> str:
        """Fast-forward the current checkout without creating merge commits."""
        validate_branch(branch)
        refspec = f"refs/heads/{branch}:refs/remotes/origin/{branch}"
        return await self.git("pull", "--ff-only", "--", self.url, refspec)

    async def push(self, branch: str, base_branch: str) -> None:
        """Publish the checked commit without staging files or rewriting history."""
        validate_branch(branch)
        validate_branch(base_branch)
        if branch in {base_branch, self.repository.default_branch}:
            raise InvalidInputError("The publication branch must not replace the base or default branch")
        ref = f"refs/heads/{branch}"
        base = await self.git("rev-parse", "--verify", f"refs/remotes/origin/{base_branch}^{{commit}}")
        head = await self.git("rev-parse", "--verify", f"{ref}^{{commit}}")
        if head == base:
            raise ConflictError("There are no coding changes to publish")
        if await self.git("rev-list", "-1", "--full-history", f"{base}..{head}", "--", ".gitedge/agents"):
            raise InvalidInputError("Setup metadata must not be committed to the publication branch.")
        push = AgentPush(branch=branch, commit=head, base=base_branch)
        await self.git("push", "--no-follow-tags", "--", self.url, f"{head}:{ref}", push=push)


def validate_branch(branch: str) -> None:
    """Accept literal branch names, never options or refspecs."""
    if branch.startswith("-") or not check_ref_format(Ref(f"refs/heads/{branch}".encode())):
        raise InvalidInputError("Invalid branch name")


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
