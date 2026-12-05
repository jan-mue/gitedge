"""Encrypted, account-scoped agent provider connections."""

import base64
import hashlib
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, override

from cryptography.fernet import Fernet
from pydantic import AnyHttpUrl, TypeAdapter
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.agents.catalog import AGENT_PROVIDERS
from app.clients.database import SQLStore
from app.config import settings
from app.entities.agents import AgentCredential
from app.exceptions import InvalidInputError

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession


class AgentCredentialStore(ABC):
    """Store provider settings and encrypted secrets for one account."""

    @abstractmethod
    async def list_for_user(self, user_id: uuid.UUID) -> list[AgentCredential]:
        """Return connection metadata owned by one account."""

    @abstractmethod
    async def connection(self, user_id: uuid.UUID, provider: str) -> AgentCredential | None:
        """Find one account's provider connection."""

    @abstractmethod
    async def save(
        self,
        user_id: uuid.UUID,
        provider: str,
        label: str,
        secret: str | None,
        base_url: str | None,
    ) -> AgentCredential:
        """Create or replace a provider connection."""

    @abstractmethod
    async def remove(self, user_id: uuid.UUID, provider: str) -> None:
        """Revoke one account's provider connection."""

    @abstractmethod
    def decrypt(self, connection: AgentCredential) -> str | None:
        """Decrypt secret material only in the backend."""


class SQLAgentCredentialStore(AgentCredentialStore, SQLStore[AgentCredential]):
    """Keep provider secrets encrypted at rest and scoped to their owner."""

    def __init__(self, db: AsyncSession) -> None:
        """Use the request or durable invocation's database session."""
        super().__init__(db, AgentCredential)

    @staticmethod
    def cipher(user_id: uuid.UUID, provider: str) -> Fernet:
        """Bind ciphertext to its owner and provider using the dedicated encryption key."""
        key = hashlib.sha256(f"{settings.AGENT_CREDENTIALS_KEY}:agent:{user_id}:{provider}".encode()).digest()
        return Fernet(base64.urlsafe_b64encode(key))

    @override
    async def list_for_user(self, user_id: uuid.UUID) -> list[AgentCredential]:
        """Return safe metadata to the account's owner."""
        return list(
            await self.db.scalars(
                select(AgentCredential).where(AgentCredential.user_id == user_id).order_by(AgentCredential.provider)
            )
        )

    @override
    async def connection(self, user_id: uuid.UUID, provider: str) -> AgentCredential | None:
        """Find one account's connection."""
        return await self.db.scalar(
            select(AgentCredential)
            .where(AgentCredential.user_id == user_id, AgentCredential.provider == provider)
            .execution_options(populate_existing=True)
        )

    @override
    async def save(
        self,
        user_id: uuid.UUID,
        provider: str,
        label: str,
        secret: str | None,
        base_url: str | None,
    ) -> AgentCredential:
        """Encrypt before writing and preserve omitted values on update."""
        spec = AGENT_PROVIDERS.get(provider)
        if spec is None:
            raise InvalidInputError("Unknown agent provider")
        existing = await self.connection(user_id, provider)
        normalized_url = _base_url(base_url) if base_url else (existing.base_url if existing else None)
        if spec.requires_base_url and not normalized_url:
            raise InvalidInputError("A base URL is required")
        if not spec.requires_base_url:
            normalized_url = None
        encrypted = existing.encrypted_secret if existing is not None and not secret else None
        if secret:
            encrypted = self.cipher(user_id, provider).encrypt(secret.encode()).decode()
        if spec.secret_required and not encrypted:
            raise InvalidInputError("An API key is required")
        statement = insert(AgentCredential).values(
            user_id=user_id,
            provider=provider,
            label=label,
            base_url=normalized_url,
            encrypted_secret=encrypted,
        )
        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[AgentCredential.user_id, AgentCredential.provider],
                set_={
                    "label": label,
                    "base_url": normalized_url,
                    "encrypted_secret": encrypted,
                },
            )
        )
        await self.db.commit()
        stored = await self.connection(user_id, provider)
        if stored is None:
            raise RuntimeError("Agent connection was not saved")
        return stored

    @override
    async def remove(self, user_id: uuid.UUID, provider: str) -> None:
        """Revoke only this user's connection."""
        await self.db.execute(
            delete(AgentCredential).where(AgentCredential.user_id == user_id, AgentCredential.provider == provider)
        )
        await self.db.commit()

    @override
    def decrypt(self, connection: AgentCredential) -> str | None:
        """Decrypt secret material after ownership checks."""
        if connection.encrypted_secret is None:
            return None
        return (
            self.cipher(connection.user_id, connection.provider).decrypt(connection.encrypted_secret.encode()).decode()
        )


def _base_url(value: str) -> str:
    """Validate a user-configured OpenAI-compatible endpoint."""
    try:
        return str(TypeAdapter(AnyHttpUrl).validate_python(value))
    except ValueError as error:
        raise InvalidInputError("Invalid base URL") from error
