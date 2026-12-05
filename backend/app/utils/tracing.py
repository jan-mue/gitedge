"""Langfuse tracing for durable PydanticAI agent runs."""

from __future__ import annotations

from langfuse import Langfuse, get_client
from opentelemetry import trace as trace_api
from pydantic_ai import Agent
from pydantic_ai.models.instrumented import InstrumentationSettings
from restate.ext.tracing import RestateTracerProvider

from app.config import settings


def _tracing_enabled() -> bool:
    return bool(settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY)


def init_tracing() -> None:
    """Initialize Langfuse and route PydanticAI spans through Restate."""
    if not _tracing_enabled():
        return
    Langfuse(
        public_key=settings.LANGFUSE_PUBLIC_KEY,
        secret_key=settings.LANGFUSE_SECRET_KEY,
        base_url=settings.LANGFUSE_BASE_URL,
        environment=settings.VERCEL_ENV,
    )
    Agent.instrument_all(
        InstrumentationSettings(tracer_provider=RestateTracerProvider(trace_api.get_tracer_provider()))
    )


def flush_tracing() -> None:
    """Flush buffered spans before the serverless function is frozen."""
    if _tracing_enabled():
        get_client().flush()
