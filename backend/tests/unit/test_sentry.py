"""Tests for Sentry configuration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import HttpUrl

from app.config import settings
from app.utils.sentry import init_sentry

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


def test_init_sentry_bounds_event_size(mocker: MockerFixture) -> None:
    """Keep error events small enough for the serverless runtime to upload them."""
    mocker.patch.object(settings, "SENTRY_DSN", HttpUrl("https://public@example.com/1"))
    mocker.patch.object(settings, "VERCEL_ENV", "preview")
    init = mocker.patch("app.utils.sentry.sentry_sdk.init")

    init_sentry()

    assert init.call_args.kwargs["include_local_variables"] is False
    assert init.call_args.kwargs["max_breadcrumbs"] == 50
    assert init.call_args.kwargs["max_request_body_size"] == "never"
    assert init.call_args.kwargs["max_value_length"] == 1024
