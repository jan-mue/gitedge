"""Short-lived credentials accepted only by Git smart HTTP."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.exceptions import InvalidPersonalAccessTokenError
from app.utils.security import ALGORITHM

PREFIX = "gitedge_git_"
AUDIENCE = "gitedge:agent-git"


class AgentPush(BaseModel):
    """The only branch update authorized by one publication."""

    branch: str
    commit: str
    base: str


class AgentGitToken(BaseModel):
    """Bind one Git command to the initiating user and repository."""

    user_id: uuid.UUID
    repository_id: uuid.UUID
    push: AgentPush | None = None

    def encode(self) -> str:
        """Keep the signing key on the server and expire alongside the Git command."""
        claims = self.model_dump(mode="json")
        claims.update(aud=AUDIENCE, exp=datetime.now(UTC) + timedelta(minutes=5))
        return PREFIX + jwt.encode(claims, settings.SECRET_KEY, algorithm=ALGORITHM)

    @classmethod
    def decode(cls, token: str) -> AgentGitToken:
        """Require a signed, unexpired credential intended for Git."""
        try:
            claims = jwt.decode(
                token.removeprefix(PREFIX),
                settings.SECRET_KEY,
                algorithms=[ALGORITHM],
                audience=AUDIENCE,
                options={"require": ["exp"]},
            )
            return cls.model_validate(claims)
        except (InvalidTokenError, ValidationError) as error:
            raise InvalidPersonalAccessTokenError() from error
