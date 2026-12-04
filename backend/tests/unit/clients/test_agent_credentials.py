import uuid

import pytest
from cryptography.fernet import InvalidToken

from app.clients.agent_credentials import SQLAgentCredentialStore


def test_credential_cipher_round_trips_and_is_bound_to_provider() -> None:
    user_id = uuid.uuid4()
    encrypted = SQLAgentCredentialStore.cipher(user_id, "ollama").encrypt(b"secret")

    assert SQLAgentCredentialStore.cipher(user_id, "ollama").decrypt(encrypted) == b"secret"
    with pytest.raises(InvalidToken):
        SQLAgentCredentialStore.cipher(user_id, "opencode-zen").decrypt(encrypted)
