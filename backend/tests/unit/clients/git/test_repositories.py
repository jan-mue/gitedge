"""Verify server-side branch protection independently of the sandbox Git command."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import jwt
import pytest
from dulwich.objects import ObjectID
from dulwich.refs import Ref

from app.clients.git.blob_backend import BlobBackend
from app.config import settings
from app.exceptions import ConflictError, InvalidPersonalAccessTokenError, PermissionDeniedError
from app.schemas.agent_git import AUDIENCE, AgentGitToken, AgentPush
from app.utils.security import ALGORITHM
from tests.unit.utils.git import build_repository_service, seed_merge_repository

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from pytest_mock import MockerFixture

    from tests.unit.utils.fakes import FakeStores


@pytest.mark.parametrize("change", ["extra", "delete", "wrong-commit", "rewind", "race", "missing-base", "allowed"])
async def test_agent_push(change: str, fake_stores: FakeStores, mocker: MockerFixture) -> None:
    owner = next(iter(fake_stores.users.items.values())).name
    base, first, head = seed_merge_repository(fake_stores, owner, "repo")
    git = build_repository_service(
        BlobBackend(), fake_stores.blob, fake_stores.redis, fake_stores.cache, fake_stores.repository, fake_stores.stars
    ).git
    repo = await git.load_repository(owner, "repo")
    branch = "feature" if change == "rewind" else "agent"
    push = AgentPush(branch=branch, commit=first, base="main")
    repo.refs[Ref(f"refs/heads/{branch}".encode())] = ObjectID(first.encode())
    if change == "extra":
        repo.refs[Ref(b"refs/heads/main")] = ObjectID(head.encode())
    if change == "delete":
        del repo.refs[Ref(b"refs/heads/main")]
    if change == "wrong-commit":
        push.commit = head
    if change == "race":
        mocker.patch.object(git.git_refs, "publish_branch", return_value=False)
    if change == "missing-base":
        push.base = "missing"
    if change == "allowed":
        await git.save_agent_push(owner, "repo", push)
    else:
        with pytest.raises(ConflictError if change in {"race", "rewind", "missing-base"} else PermissionDeniedError):
            await git.save_agent_push(owner, "repo", push)
    assert await git.git_refs.branch_heads(owner, "repo", "main", "feature") == (base, head)
    assert await git.git_refs.branch_heads(owner, "repo", "main", "agent") == (
        base,
        first if change == "allowed" else None,
    )


async def test_git_credentials_are_repository_and_operation_scoped(client: TestClient, fake_stores: FakeStores) -> None:
    user = next(iter(fake_stores.users.items.values()))
    _, _, head = seed_merge_repository(fake_stores, user.name, "repo")
    seed_merge_repository(fake_stores, user.name, "other")
    repo = await fake_stores.repository.get_by_owner_and_name(user.name, "repo")
    grant = AgentGitToken(user_id=user.id, repository_id=repo.id)

    def discover(repository: str, service: str) -> int:
        return client.get(
            f"/{user.name}/{repository}.git/info/refs?service=git-{service}-pack",
            headers={"Authorization": f"Bearer {grant.encode()}"},
        ).status_code

    assert discover("repo", "upload") == 200
    assert discover("other", "upload") == 403
    assert discover("repo", "receive") == 403
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {grant.encode()}"}).status_code in {
        401,
        403,
    }
    grant.push = AgentPush(branch="agent", commit=head, base="main")
    assert discover("repo", "receive") == 200
    assert discover("repo", "upload") == 403
    grant.push.branch = "main"
    assert discover("repo", "receive") == 403


def test_git_credentials_expire_and_reject_other_audiences(fake_stores: FakeStores) -> None:
    user = next(iter(fake_stores.users.items.values()))
    grant = AgentGitToken(user_id=user.id, repository_id=user.id)
    claims = grant.model_dump(mode="json")
    now = datetime.now(UTC)
    for audience, expiry in [(AUDIENCE, now - timedelta(seconds=1)), ("other", now + timedelta(minutes=5))]:
        token = jwt.encode({**claims, "aud": audience, "exp": expiry}, settings.SECRET_KEY, algorithm=ALGORITHM)
        with pytest.raises(InvalidPersonalAccessTokenError):
            AgentGitToken.decode(token)
