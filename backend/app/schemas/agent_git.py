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


class AgentGitToken(BaseModel):
    """Bind Git access to the initiating user and one selected repository."""

    user_id: uuid.UUID
    repository_id: uuid.UUID
    write: bool = False

    def encode(self) -> str:
        """Issue a short-lived credential for a setup clone or coding turn."""
        claims = self.model_dump(mode="json")
        claims.update(aud=AUDIENCE, exp=datetime.now(UTC) + timedelta(minutes=15 if self.write else 5))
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
