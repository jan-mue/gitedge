"""Sentry error monitoring configuration."""

import logging

import sentry_sdk
from redis_fastapi import get_settings as get_redis_settings
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.redis import RedisIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration

from app.clients.cache import uses_redis_cache
from app.config import settings


def init_sentry() -> None:
    """Initialize Sentry when a DSN is configured."""
    if not settings.SENTRY_DSN or settings.VERCEL_ENV == "development":
        return

    sentry_sdk.init(
        dsn=str(settings.SENTRY_DSN),
        enable_logs=True,
        traces_sample_rate=settings.SENTRY_SAMPLE_RATE,
        environment=settings.VERCEL_ENV,
        release=settings.SENTRY_RELEASE or settings.VERCEL_GIT_COMMIT_SHA or None,
        include_local_variables=False,
        max_breadcrumbs=50,
        max_request_body_size="never",
        max_value_length=1024,
        integrations=[
            FastApiIntegration(transaction_style="endpoint"),
            LoggingIntegration(
                level=logging.getLevelNamesMapping()[settings.LOG_LEVEL.value],
                event_level=logging.ERROR,
            ),
            SqlalchemyIntegration(),
            RedisIntegration(
                cache_prefixes=[f"{get_redis_settings().pattern_prefix('cache')}:"] if uses_redis_cache() else [],
            ),
        ],
    )
