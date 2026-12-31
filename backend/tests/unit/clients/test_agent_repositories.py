"""Exercise workspace operations in temporary Git repositories without a sandbox service."""

from typing import TYPE_CHECKING

import pytest
from pydantic_ai.workspaces import LocalWorkspaceBackend, Workspace

from app.clients.agent_repositories import create_branch_bundle, prepare_repository, run_setup_script
from app.exceptions import ConflictError, InvalidInputError

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace(LocalWorkspaceBackend(tmp_path))


async def git(workspace: Workspace, root: str, *args: str) -> str:
    result = await workspace.run(
        ["git", "-C", root, "-c", "user.name=Test", "-c", "user.email=test@example.org", *args]
    )
    assert result.exit_code == 0, result.stderr
    return result.stdout.strip()


async def test_prepare_empty_repository_preserves_work_on_retry(workspace: Workspace) -> None:
    root = "new repo"
    await prepare_repository(workspace, root, default_branch="release/$version")
    assert await git(workspace, root, "branch", "--show-current") == "release/$version"
    initial = await git(workspace, root, "rev-parse", "HEAD")
    await workspace.write_text(f"{root}/work", "unfinished")
    await prepare_repository(workspace, root, default_branch="release/$version")
    assert await git(workspace, root, "rev-parse", "HEAD") == initial
    assert await workspace.read_text(f"{root}/work") == "unfinished"


async def test_prepare_and_publish_only_committed_changes(workspace: Workspace, tmp_path: Path) -> None:
    await prepare_repository(workspace, "source")
    bundle = str(tmp_path / "source bundle")
    await git(workspace, "source", "bundle", "create", bundle, "--all")
    root = "clone with spaces"
    await workspace.write_text(f"{bundle}.clone/partial", "interrupted clone")
    await prepare_repository(workspace, root, bundle=bundle)

    branch = "feature/$change"
    artifact = str(tmp_path / "published bundle")
    await git(workspace, root, "switch", "-c", branch)
    with pytest.raises(ConflictError, match="no coding changes"):
        await create_branch_bundle(workspace, root, "main", branch, artifact)
    assert not await workspace.exists(artifact)

    await workspace.write_text(f"{root}/file", "committed")
    await git(workspace, root, "add", "file")
    await git(workspace, root, "commit", "-m", "Change")
    await workspace.write_text(f"{root}/file", "unfinished")
    contents = await create_branch_bundle(workspace, root, "main", branch, artifact)
    assert contents == await workspace.read_bytes(artifact)
    head = await git(workspace, root, "rev-parse", "HEAD")
    assert await git(workspace, root, "bundle", "list-heads", artifact) == f"{head} refs/heads/{branch}"
    assert await workspace.read_text(f"{root}/file") == "unfinished"


async def test_publication_rejects_setup_metadata_even_after_removal(workspace: Workspace, tmp_path: Path) -> None:
    root = "repo"
    artifact = str(tmp_path / "bundle")
    await prepare_repository(workspace, root)
    await git(workspace, root, "update-ref", "refs/remotes/origin/main", "HEAD")
    await git(workspace, root, "switch", "-c", "feature")
    await workspace.write_text(f"{root}/.gitedge/agents/instructions.md", "private setup")
    await git(workspace, root, "add", ".gitedge")
    await git(workspace, root, "commit", "-m", "Include setup metadata")
    with pytest.raises(InvalidInputError, match="Setup metadata"):
        await create_branch_bundle(workspace, root, "main", "feature", artifact)

    await git(workspace, root, "rm", "-r", ".gitedge")
    await git(workspace, root, "commit", "-m", "Remove setup metadata")
    with pytest.raises(InvalidInputError, match="Setup metadata"):
        await create_branch_bundle(workspace, root, "main", "feature", artifact)
    assert not await workspace.exists(artifact)


async def test_optional_setup_runs_from_repository_root(workspace: Workspace, tmp_path: Path) -> None:
    root = str(tmp_path / "repo with spaces")
    await workspace.make_dir(root)
    assert (await run_setup_script(workspace, root)).exit_code == 0
    await workspace.write_text(f"{root}/.gitedge/agents/setup.sh", "pwd\nexit 7\n")
    result = await run_setup_script(workspace, root)
    assert result.stdout.strip() == root
    assert result.exit_code == 7
