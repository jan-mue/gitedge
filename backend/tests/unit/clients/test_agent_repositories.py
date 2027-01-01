"""Exercise workspace operations in temporary Git repositories without a sandbox service."""

import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic_ai.workspaces import LocalWorkspaceBackend, Workspace

from app.clients.agent_repositories import SandboxGit, run_setup_script
from app.entities.repositories import Repository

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
    mocker.patch("app.clients.agent_repositories.git_url", return_value=remote.as_uri())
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


async def test_clone_retries_an_interrupted_checkout(repo: SandboxGit, workspace: Workspace, tmp_path: Path) -> None:
    root = repo.root
    await workspace.write_text(f"{root}.clone/partial", "interrupted clone")
    await repo.clone()
    assert await repo.git("remote", "get-url", "origin") == (tmp_path / "remote.git").as_uri()
    assert "gitedge_git_" not in await workspace.read_text(f"{root}/.git/config")
    assert not await workspace.exists(f"{root}/partial")


async def test_optional_setup_runs_from_repository_root(workspace: Workspace, tmp_path: Path) -> None:
    root = str(tmp_path / "repo with spaces")
    await workspace.make_dir(root)
    assert (await run_setup_script(workspace, root)).exit_code == 0
    await workspace.write_text(f"{root}/.gitedge/agents/setup.sh", "pwd\nexit 7\n")
    result = await run_setup_script(workspace, root)
    assert result.stdout.strip() == root
    assert result.exit_code == 7
