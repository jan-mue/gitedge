"""Exercise workspace operations in temporary Git repositories without a sandbox service."""

import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.workspaces import LocalWorkspaceBackend, Workspace

from app.clients.agent_repositories import SandboxGit, run_setup_script
from app.entities.repositories import Repository
from app.exceptions import ConflictError, InvalidInputError

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace(LocalWorkspaceBackend(tmp_path))


async def git(workspace: Workspace, root: str, *args: str) -> str:
    result = await workspace.run(
        ["git", "-C", root, "-c", "user.name=Test", "-c", "user.email=test@example.org", *args]
    )
    assert result.exit_code == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
async def repo(workspace: Workspace, tmp_path: Path, mocker: MockerFixture) -> SandboxGit:
    remote = tmp_path / "remote.git"
    await git(workspace, ".", "init", "--bare", "-b", "main", str(remote))
    mocker.patch.object(SandboxGit, "root", str(tmp_path / "working tree"))
    mocker.patch.object(SandboxGit, "url", remote.as_uri())
    repository = Repository(id=uuid.uuid4(), name="repo", owner_id=uuid.uuid4(), default_branch="main")
    return SandboxGit(workspace, repository, repository.owner_id)


async def test_prepare_empty_repository_preserves_work_on_retry(repo: SandboxGit) -> None:
    repo.repository.default_branch = "release/$version"
    await repo.clone()
    assert await repo.git("branch", "--show-current") == "release/$version"
    initial = await repo.git("rev-parse", "HEAD")
    await repo.workspace.write_text(f"{repo.root}/work", "unfinished")
    await repo.clone()
    assert await repo.git("rev-parse", "HEAD") == initial
    assert await repo.workspace.read_text(f"{repo.root}/work") == "unfinished"


async def test_clone_push_pull_and_preserve_uncommitted_work(repo: SandboxGit, workspace: Workspace) -> None:
    root = repo.root
    await workspace.write_text(f"{root}.clone/partial", "interrupted clone")
    await repo.clone()
    await repo.git("push", "origin", "main")
    assert await repo.git("remote", "get-url", "origin") == repo.url
    assert "gitedge_git_" not in await workspace.read_text(f"{root}/.git/config")
    branch = "feature/$change"
    await repo.git("switch", "-c", branch)
    with pytest.raises(ConflictError, match="no coding changes"):
        await repo.push(branch, "main")
    await workspace.write_text(f"{root}/file", "committed")
    await repo.git("add", "file")
    await git(workspace, root, "commit", "-m", "Change")
    await workspace.write_text(f"{root}/file", "unfinished")
    await repo.push(branch, "main")
    await repo.push(branch, "main")
    head = await repo.git("rev-parse", "HEAD")
    assert await workspace.read_text(f"{root}/file") == "unfinished"
    await repo.git("restore", "file")
    await repo.git("switch", "main")
    await repo.pull(branch)
    assert await repo.git("rev-parse", "HEAD") == head
    assert await workspace.read_text(f"{root}/file") == "committed"


@pytest.mark.parametrize("branch", ["", "-option", "agents/../main", "invalid branch", "main", "base", "a:b"])
async def test_reject_invalid_or_protected_branches(repo: SandboxGit, branch: str) -> None:
    with pytest.raises(InvalidInputError):
        await repo.push(branch, "base")


async def test_publication_rejects_setup_metadata_even_after_removal(repo: SandboxGit, workspace: Workspace) -> None:
    root = repo.root
    await repo.clone()
    await repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    await repo.git("switch", "-c", "feature")
    await workspace.write_text(f"{root}/.gitedge/agents/instructions.md", "private setup")
    await git(workspace, root, "add", ".gitedge")
    await git(workspace, root, "commit", "-m", "Include setup metadata")
    with pytest.raises(InvalidInputError, match="Setup metadata"):
        await repo.push("feature", "main")

    await git(workspace, root, "rm", "-r", ".gitedge")
    await git(workspace, root, "commit", "-m", "Remove setup metadata")
    with pytest.raises(InvalidInputError, match="Setup metadata"):
        await repo.push("feature", "main")


async def test_optional_setup_runs_from_repository_root(workspace: Workspace, tmp_path: Path) -> None:
    root = str(tmp_path / "repo with spaces")
    await workspace.make_dir(root)
    assert (await run_setup_script(workspace, root)).exit_code == 0
    await workspace.write_text(f"{root}/.gitedge/agents/setup.sh", "pwd\nexit 7\n")
    result = await run_setup_script(workspace, root)
    assert result.stdout.strip() == root
    assert result.exit_code == 7
