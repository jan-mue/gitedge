"""Only GitEdge repository permissions apply to short-lived Git credentials."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import jwt
import pytest

from app.config import settings
from app.entities.users import User
from app.exceptions import InvalidPersonalAccessTokenError
from app.schemas.agent_git import AUDIENCE, AgentGitToken
from app.utils.security import ALGORITHM
from tests.unit.utils.git import seed_merge_repository

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

    from tests.unit.utils.fakes import FakeStores


async def test_git_credentials_are_repository_and_operation_scoped(client: TestClient, fake_stores: FakeStores) -> None:
    user = next(iter(fake_stores.users.items.values()))
    seed_merge_repository(fake_stores, user.name, "repo")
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
    grant.write = True
    assert discover("repo", "receive") == 200
    assert discover("other", "receive") == 403
    reader = User(name="reader", lower_name="reader", email="reader@example.com", hashed_password="unused")
    fake_stores.users.persist(reader)
    grant.user_id = reader.id
    assert discover("repo", "upload") == 200
    assert discover("repo", "receive") == 403
    reader.is_active = False
    assert discover("repo", "receive") == 401


def test_git_credentials_expire_and_reject_other_audiences(fake_stores: FakeStores) -> None:
    user = next(iter(fake_stores.users.items.values()))
    grant = AgentGitToken(user_id=user.id, repository_id=user.id)
    claims = grant.model_dump(mode="json")
    now = datetime.now(UTC)
    for audience, expiry in [(AUDIENCE, now - timedelta(seconds=1)), ("other", now + timedelta(minutes=5))]:
        token = jwt.encode({**claims, "aud": audience, "exp": expiry}, settings.SECRET_KEY, algorithm=ALGORITHM)
        with pytest.raises(InvalidPersonalAccessTokenError):
            AgentGitToken.decode(token)
