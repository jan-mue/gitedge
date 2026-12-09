"""Encrypted, account-scoped agent provider connections."""

import base64
import hashlib
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, override

from cryptography.fernet import Fernet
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
    async def connection(self, user_id: uuid.UUID, provider: str, *, lock: bool = False) -> AgentCredential | None:
        """Find one account's provider connection, optionally locking OAuth rotation."""

    @abstractmethod
    async def save_secret(self, user_id: uuid.UUID, provider: str, label: str, secret: str) -> AgentCredential:
        """Create or replace a provider connection from plaintext secret material."""

    @abstractmethod
    async def save(
        self,
        user_id: uuid.UUID,
        provider: str,
        label: str,
        secret: str | None,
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
    async def connection(self, user_id: uuid.UUID, provider: str, *, lock: bool = False) -> AgentCredential | None:
        """Find one account's connection, optionally locking OAuth rotation."""
        statement = select(AgentCredential).where(
            AgentCredential.user_id == user_id, AgentCredential.provider == provider
        )
        if lock:
            statement = statement.with_for_update()
        return await self.db.scalar(statement.execution_options(populate_existing=True))

    @override
    async def save_secret(self, user_id: uuid.UUID, provider: str, label: str, secret: str) -> AgentCredential:
        """Encrypt plaintext before writing; keep native credential validation in the caller."""
        encrypted = self.cipher(user_id, provider).encrypt(secret.encode()).decode()
        statement = insert(AgentCredential).values(
            user_id=user_id,
            provider=provider,
            label=label,
            base_url=None,
            encrypted_secret=encrypted,
        )
        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[AgentCredential.user_id, AgentCredential.provider],
                set_={"label": label, "base_url": None, "encrypted_secret": encrypted},
            )
        )
        await self.db.commit()
        stored = await self.connection(user_id, provider)
        if stored is None:
            raise RuntimeError("Agent connection was not saved")
        return stored

    @override
    async def save(
        self,
        user_id: uuid.UUID,
        provider: str,
        label: str,
        secret: str | None,
    ) -> AgentCredential:
        """Encrypt before writing and preserve omitted values on update."""
        spec = AGENT_PROVIDERS.get(provider)
        if spec is None:
            raise InvalidInputError("Unknown agent provider")
        existing = await self.connection(user_id, provider)
        encrypted = existing.encrypted_secret if existing is not None and not secret else None
        if secret:
            encrypted = self.cipher(user_id, provider).encrypt(secret.encode()).decode()
        if spec.secret_required and not encrypted:
            raise InvalidInputError("An API key is required")
        statement = insert(AgentCredential).values(
            user_id=user_id,
            provider=provider,
            label=label,
            base_url=None,
            encrypted_secret=encrypted,
        )
        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[AgentCredential.user_id, AgentCredential.provider],
                set_={
                    "label": label,
                    "base_url": None,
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
