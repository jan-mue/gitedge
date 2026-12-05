"""Tests for Langfuse and Restate tracing setup."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic_ai.models.instrumented import InstrumentationSettings
from restate.ext.tracing import RestateTracer

from app.config import settings
from app.utils import tracing

if TYPE_CHECKING:
    import pytest
    from pytest_mock import MockerFixture


def test_init_tracing_is_disabled_without_credentials(monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture) -> None:
    """Leave tracing untouched when the Langfuse credentials are absent."""
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", None)
    monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", None)
    client = mocker.patch.object(tracing, "Langfuse")
    instrument = mocker.patch("pydantic_ai.Agent.instrument_all")

    tracing.init_tracing()

    client.assert_not_called()
    instrument.assert_not_called()


def test_init_tracing_uses_langfuse_and_restate_tracer(monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture) -> None:
    """Build one Langfuse client and route PydanticAI spans through Restate."""
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setattr(settings, "LANGFUSE_BASE_URL", "https://langfuse.example.test")
    monkeypatch.setattr(settings, "VERCEL_ENV", "preview")
    client = mocker.patch.object(tracing, "Langfuse")
    instrument = mocker.patch("pydantic_ai.Agent.instrument_all")

    tracing.init_tracing()

    client.assert_called_once_with(
        public_key="pk-lf-test",
        secret_key="sk-lf-test",
        base_url="https://langfuse.example.test",
        environment="preview",
    )
    instrument.assert_called_once()
    instrumentation = instrument.call_args.args[0]
    assert isinstance(instrumentation, InstrumentationSettings)
    assert isinstance(instrumentation.tracer, RestateTracer)


def test_flush_tracing_flushes_the_configured_client(monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture) -> None:
    """Export buffered spans at the end of the serverless invocation."""
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", "sk-lf-test")
    client = mocker.patch.object(tracing, "get_client").return_value

    tracing.flush_tracing()

    client.flush.assert_called_once_with()


def test_flush_tracing_is_disabled_without_credentials(monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture) -> None:
    """Do not initialize Langfuse just to flush when tracing is disabled."""
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", None)
    monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", None)
    get_client = mocker.patch.object(tracing, "get_client")

    tracing.flush_tracing()

    get_client.assert_not_called()
