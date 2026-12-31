"""Prepare immutable repository bundles without putting forge credentials in tools."""

import io
import uuid  # noqa: TC003 - Restate evaluates run_typed callback annotations
from collections.abc import Awaitable, Callable  # noqa: TC003 - Restate callback annotations
from typing import TYPE_CHECKING

from dulwich.bundle import create_bundle_from_repo, write_bundle
from dulwich.refs import Ref, check_ref_format
from fastapi.concurrency import run_in_threadpool
from pydantic_ai.workspaces import CommandResult, Workspace, WorkspaceBackend

from app.clients.blob_storage import BlobStorageClient  # noqa: TC001 - Restate callback annotations
from app.exceptions import ConflictError, InvalidInputError

if TYPE_CHECKING:
    from app.clients.git.blob_repository import BlobRepository
    from app.clients.git.repositories import GitClient
    from app.clients.repositories import RepositoryStore


class AgentRepositoryClient:
    """Export authorized source repositories into the environment's private storage."""

    def __init__(self, git: GitClient, repositories: RepositoryStore, blobs: BlobStorageClient) -> None:
        """Use existing forge storage and Git clients."""
        self.git = git
        self.repositories = repositories
        self.blobs = blobs

    async def export(self, environment_id: uuid.UUID, repository_ids: list[uuid.UUID]) -> None:
        """Capture a real Git bundle per repository, preserving refs and history."""
        for repository_id in repository_ids:
            repository = await self.repositories.get(repository_id)
            source = await self.git.load_repository(repository.owner.name, repository.name)

            def bundle(source: BlobRepository = source) -> bytes:
                target = io.BytesIO()
                if not source.get_refs():
                    return b""
                write_bundle(target, create_bundle_from_repo(source))
                return target.getvalue()

            await self.blobs.put(
                f"agents/environments/{environment_id}/{repository_id}.bundle", await run_in_threadpool(bundle)
            )
            await self.blobs.put(
                f"agents/environments/{environment_id}/{repository_id}.branch", repository.default_branch.encode()
            )

    async def publish_branch(
        self,
        workspace: Workspace,
        repository_id: uuid.UUID,
        conversation_id: uuid.UUID,
        base_branch: str,
        branch: str,
    ) -> str:
        """Export an existing committed branch without staging, committing, or rewriting it."""
        repository = await self.repositories.get(repository_id)
        if branch.startswith("-") or not check_ref_format(Ref(f"refs/heads/{branch}".encode())):
            raise InvalidInputError("Invalid publication branch")
        if branch in {base_branch, repository.default_branch}:
            raise InvalidInputError("The publication branch must not replace the base or default branch")
        root = f"/workspace/{repository_id}"
        artifact = f"/opt/gitedge/publication-{repository_id}-{conversation_id.hex}.bundle"
        _base, expected = await self.git.git_refs.branch_heads(
            repository.owner.name, repository.name, base_branch, branch
        )
        contents = await create_branch_bundle(workspace, root, base_branch, branch, artifact)
        await self.git.publish_agent_bundle(
            repository.owner.name,
            repository.name,
            branch,
            base_branch,
            contents,
            expected,
        )
        return branch


async def create_branch_bundle(workspace: Workspace, root: str, base_branch: str, branch: str, artifact: str) -> bytes:
    """Bundle the committed branch without touching the index or working tree."""

    async def git(*args: str) -> str:
        result = await workspace.run(["git", "-C", root, *args], timeout=300)
        if result.exit_code:
            raise InvalidInputError(result.stderr.strip() or "Create the branch and commit its changes with Git first")
        return result.stdout.strip()

    head_ref = f"refs/heads/{branch}"
    base = await git("rev-parse", "--verify", f"refs/remotes/origin/{base_branch}^{{commit}}")
    head = await git("rev-parse", "--verify", f"{head_ref}^{{commit}}")
    if head == base:
        raise ConflictError("There are no coding changes to publish")
    # The bundle includes intermediate commits, even if a later commit removes the metadata.
    if await git("rev-list", "-1", "--full-history", f"{base}..{head}", "--", ".gitedge/agents"):
        raise InvalidInputError("Setup metadata must not be committed to the publication branch.")

    await git("bundle", "create", artifact, head_ref, f"^{base}")
    return await workspace.read_bytes(artifact)


async def prepare_repository(
    workspace: Workspace, root: str, *, bundle: str | None = None, default_branch: str = "main"
) -> None:
    """Restore a bundle or initialize an empty repository without replacing work on retries."""

    async def run(*args: str) -> None:
        result = await workspace.run(list(args), timeout=300)
        if result.exit_code:
            raise RuntimeError(result.stderr.strip())

    if not await workspace.exists(f"{root}/.git"):
        if bundle is None:
            await run("git", "init", "-b", default_branch, "--", root)
        else:
            # Stage the clone so an interrupted checkout cannot look complete on retry.
            staging = f"{bundle}.clone"
            if await workspace.exists(staging):
                await workspace.remove(staging)
            await run("git", "clone", "--", bundle, staging)
            await run("mv", "-T", "--", staging, root)

    head = await workspace.run(["git", "-C", root, "rev-parse", "--verify", "--quiet", "HEAD"], timeout=300)
    if head.exit_code == 1:
        await run(
            "git",
            "-C",
            root,
            "-c",
            "user.name=GitEdge",
            "-c",
            "user.email=agents@gitedge.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "Initialize agent workspace",
        )
    elif head.exit_code:
        raise RuntimeError(head.stderr.strip())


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
    blobs: BlobStorageClient,
    environment_id: uuid.UUID,
    repository_ids: list[uuid.UUID],
    script: str,
    instructions: str,
    execute: Callable[[Workspace, str], Awaitable[CommandResult]] = run_setup_script,
) -> list[dict[str, str | int]]:
    """Clone credential-free bundles and persist versioned setup files in each repo."""
    results: list[dict[str, str | int]] = []
    workspace = Workspace(sandbox)
    for repository_id in repository_ids:
        image = await blobs.get(f"agents/environments/{environment_id}/{repository_id}.bundle")
        if image is None:
            raise FileNotFoundError("Repository bundle unavailable")
        path = f"/workspace/{repository_id}"
        if image:
            bundle_path = f"/opt/gitedge/{repository_id}.bundle"
            await workspace.write_bytes(bundle_path, image)
            await prepare_repository(workspace, path, bundle=bundle_path)
        else:
            branch = await blobs.get(f"agents/environments/{environment_id}/{repository_id}.branch")
            await prepare_repository(workspace, path, default_branch=(branch or b"main").decode())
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
