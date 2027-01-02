"""Publish native Git commits without modifying a branch, index, or dirty worktree."""

import uuid
from typing import TYPE_CHECKING

from pydantic import HttpUrl
from pydantic_ai.workspaces import Workspace
from uncalled_for import FailedDependency, Provided

from app.agents.dependencies import PullsDep, RepositoriesDep, UserStoreDep, inject
from app.clients.agent_repositories import configure_git, git_environment, prepare_environment
from app.config import Settings, settings
from app.schemas.repositories import PullRequestCreate
from tests.git import FIRST_SUPERUSER, push_repo

if TYPE_CHECKING:
    import pytest
    from pydantic_ai.workspaces import WorkspaceBackend


async def test_publication_preserves_real_git_commits_and_uncommitted_changes(
    backend_url: str, agent_sandbox: WorkspaceBackend, infrastructure: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "AGENTS_GIT_BASE_URL", HttpUrl(backend_url))
    configured = Settings.model_validate(infrastructure)
    for name in infrastructure.keys() & Settings.model_fields.keys():
        monkeypatch.setattr(settings, name, getattr(configured, name))
    owner = FIRST_SUPERUSER.split("@")[0]
    name = "native-branch-publication"
    push_repo(backend_url, f"{owner}/{name}.git")

    @inject
    async def verify(
        sources: RepositoriesDep = Provided, pulls: PullsDep = Provided, users: UserStoreDep = Provided
    ) -> None:
        if isinstance(pulls, FailedDependency):
            raise pulls.error
        if isinstance(users, FailedDependency):
            raise users.error
        if isinstance(sources, FailedDependency):
            raise sources.error
        repository = await sources.repository_store.get_by_owner_and_name(owner, name)
        await prepare_environment(
            agent_sandbox,
            sources.repository_store,
            repository.owner_id,
            [repository.id],
            "",
            "Setup metadata is not a coding change.",
        )
        await configure_git(agent_sandbox, [repository.id], "Native Git Author", "native@example.com")
        workspace = Workspace(agent_sandbox)
        root = f"/workspace/{repository.id}"
        branch = "docs/native-readme-update"

        user = await users.get(repository.owner_id)
        env, secrets = git_environment(user.id, [repository], write=True)

        async def git(*args: str) -> str:
            result = await workspace.run(["git", "-C", root, *args], env=env | secrets)
            assert result.exit_code == 0, result.stderr
            return result.stdout.strip()

        assert await git("remote", "get-url", "origin") == f"{backend_url}/{owner}/{name}.git"
        assert "gitedge_git_" not in await workspace.read_text(f"{root}/.git/config")
        await git("pull", "--ff-only")
        base = await git("rev-parse", "HEAD")
        await git("branch", branch)
        await git("switch", branch)
        await workspace.write_text(f"{root}/README.md", "First committed change.\n")
        await git("push", "-u", "origin", branch)
        assert await sources.git.branch_heads(owner, name, "main", branch) == (base, base)
        assert await git("rev-parse", "HEAD") == base
        assert await workspace.read_text(f"{root}/README.md") == "First committed change.\n"
        await git("add", "README.md")
        await git("commit", "-m", "First native commit")
        first = await git("rev-parse", "HEAD")
        await git("push")
        assert await sources.git.branch_heads(owner, name, "main", branch) == (base, first)
        await workspace.write_text(f"{root}/README.md", "Second committed change.\n")
        await git("add", "-A")
        await git("commit", "-m", "Second native commit")
        head = await git("rev-parse", "HEAD")
        await git("branch", "docs/first-only", first)
        await git("push", "origin", "docs/first-only")
        assert await git("branch", "--show-current") == branch
        assert await sources.git.branch_heads(owner, name, "main", "docs/first-only") == (base, first)
        index = await git("write-tree")
        await workspace.write_text(f"{root}/README.md", "Uncommitted work stays in the sandbox.\n")

        for _ in range(2):
            await git("push")
            assert await git("rev-parse", "HEAD") == head
            assert await git("write-tree") == index
            assert await workspace.read_text(f"{root}/README.md") == "Uncommitted work stays in the sandbox.\n"
        assert await sources.git.branch_heads(owner, name, "main", branch) == (base, head)
        assert "gitedge_git_" not in await workspace.read_text(f"{root}/.git/config")
        commits = await sources.git.list_commits(owner, name, ref=branch)
        assert [commit.sha for commit in commits.data[:2]] == [head, first]
        assert [commit.message.strip() for commit in commits.data[:2]] == [
            "Second native commit",
            "First native commit",
        ]
        assert all(commit.author == "Native Git Author" for commit in commits.data[:2])
        assert all(commit.author_email == "native@example.com" for commit in commits.data[:2])

        conversation_id = uuid.uuid4()
        readme = await pulls.create_pull_request(
            owner, name, PullRequestCreate(title="README", head_branch=branch), user, conversation_id=conversation_id
        )
        partial = await pulls.create_pull_request(
            owner,
            name,
            PullRequestCreate(title="First", head_branch="docs/first-only"),
            user,
            conversation_id=conversation_id,
        )
        assert readme.number != partial.number
        assert (readme.head_branch, partial.head_branch) == (branch, "docs/first-only")

    await verify()
