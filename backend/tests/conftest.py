from __future__ import annotations

import asyncio
import concurrent.futures
import os
import random
import socket
import string
import sys
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx2
import psycopg
import pytest
import redis
import redis.asyncio as aioredis
import restate
from alembic.command import upgrade
from alembic.config import Config
from pydantic import PostgresDsn, TypeAdapter
from restate.harness import create_app_server, create_restate_container
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.mailpit import MailpitContainer
from testcontainers.minio import MinioContainer
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer
from xprocess import ProcessStarter

from app.agents.main import agent_runs
from app.clients.blob_storage import S3Client
from app.clients.database import create_session_factory
from app.config import settings
from app.constants import BACKEND_DIR
from app.utils.security import get_password_hash
from tests.integration.agents.containers import RESTATE_IMAGE

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Coroutine, Generator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
    from xprocess import XProcess


FIRST_SUPERUSER = os.environ.get("FIRST_SUPERUSER", "admin@example.com")
FIRST_SUPERUSER_PASSWORD = os.environ.get("FIRST_SUPERUSER_PASSWORD", "changethis_admin_password_secure")


@pytest.fixture(scope="session")
def mailpit_container() -> Generator[MailpitContainer]:
    """Start a Mailpit container for email testing."""
    with MailpitContainer() as container:
        yield container


@pytest.fixture(scope="session")
def mailpit_http_url(mailpit_container: MailpitContainer) -> str:
    """Get the Mailpit HTTP API URL."""
    return mailpit_container.get_base_api_url()


@pytest.fixture(scope="session")
def mailpit_smtp_host(mailpit_container: MailpitContainer) -> str:
    """Get the Mailpit SMTP host."""
    return mailpit_container.get_container_host_ip()


@pytest.fixture(scope="session")
def mailpit_smtp_port(mailpit_container: MailpitContainer) -> int:
    """Get the Mailpit SMTP port."""
    return mailpit_container.get_exposed_smtp_port()


@pytest.fixture(scope="session")
def infrastructure(mailpit_smtp_host: str, mailpit_smtp_port: int) -> Generator[dict[str, str]]:
    """Start the database, Redis, storage, and Restate harness for the session."""
    with (
        PostgresContainer("postgres:18.2", driver="psycopg") as postgres,
        RedisContainer("redis:8.6.0") as redis,
        MinioContainer(
            "cgr.dev/chainguard/minio@sha256:9dcc028b309030afa86fc1fc8d93907ae373ea3fb75277cca3fc77e4645932b7"
        ) as minio,
        create_restate_container(
            restate_image=RESTATE_IMAGE, always_replay=True, disable_retries=True
        ) as restate_server,
    ):
        db_url = postgres.get_connection_url()
        redis_url = f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"

        minio_endpoint = f"{minio.get_container_host_ip()}:{minio.get_exposed_port(9000)}"

        env = {
            "DATABASE_URL": db_url,
            "REDIS_URL": redis_url,
            "BLOB_STORAGE_KIND": "s3",
            "S3_ENDPOINT": minio_endpoint,
            "S3_ACCESS_KEY": minio.access_key,
            "S3_SECRET_KEY": minio.secret_key,
            "S3_BUCKET": "gitedge-test",
            "S3_SECURE": "False",
            "SMTP_HOST": mailpit_smtp_host,
            "SMTP_PORT": str(mailpit_smtp_port),
            "SMTP_TLS": "False",
            "EMAILS_FROM_EMAIL": "noreply@example.com",
            # We want settings to pick these up, but subprocesses definitely need them in os.environ
            "NODE_ENV": "test",
        }

        config = Config(BACKEND_DIR / "alembic.ini")
        config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
        # Migrate the ephemeral Postgres test container via settings.DATABASE_URL.
        settings.DATABASE_URL = TypeAdapter(PostgresDsn).validate_python(db_url)
        os.environ["DATABASE_URL"] = db_url
        upgrade(config, "head")

        user_id = str(uuid.uuid4())
        hashed_password = get_password_hash(FIRST_SUPERUSER_PASSWORD)
        username = FIRST_SUPERUSER.split("@")[0]

        with psycopg.connect(db_url.replace("postgresql+psycopg://", "postgresql://")) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO principal (id, name, lower_name, display_name, type)
                    VALUES (%s, %s, %s, 'Admin User', 'user')
                    ON CONFLICT (lower_name) DO NOTHING
                """,
                    (user_id, username, username.lower()),
                )
                cur.execute(
                    """
                    INSERT INTO "user" (id, email, is_active, is_superuser, hashed_password)
                    VALUES (%s, %s, True, True, %s)
                    ON CONFLICT (email) DO NOTHING
                """,
                    (user_id, "admin@example.com", hashed_password),
                )
            conn.commit()

        app = restate.app([agent_runs], protocol="request_response")
        with create_app_server(app) as bind_address:
            response = restate_server.get_admin_client().post(
                "/deployments", headers={"content-type": "application/json"}, json={"uri": bind_address}
            )
            if not response.is_success:
                raise RuntimeError(f"Unable to register agent service: {response.status_code} {response.text}")
            env["RESTATE_INGRESS_URL"] = restate_server.ingress_url()
            env["RESTATE_ADMIN_API_URL"] = restate_server.admin_url()
            yield env


@pytest.fixture(scope="session")
def db_engine(infrastructure: dict[str, str]) -> Generator[AsyncEngine]:
    """Create one loop-neutral engine for all in-process integration tests."""
    del infrastructure
    engine = create_async_engine(str(settings.DATABASE_URL), poolclass=NullPool)
    yield engine
    asyncio.run(engine.dispose())


@pytest.fixture(scope="session")
def session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Reuse one session factory while each test gets an isolated transaction."""
    return create_session_factory(db_engine)


@pytest.fixture
async def redis_client(infrastructure: dict[str, str]) -> AsyncGenerator[aioredis.Redis]:
    """Use the real Redis testcontainer for every command and script."""
    async with aioredis.from_url(infrastructure["REDIS_URL"], decode_responses=False) as client:
        await client.flushdb()
        try:
            yield client
        finally:
            await client.flushdb()


def _delete_repository_rows() -> None:
    """Delete all repository-related rows from the database."""
    db_url = str(settings.DATABASE_URL).replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(db_url) as conn:
        conn.execute("DELETE FROM activity")
        conn.execute("DELETE FROM comment")
        conn.execute("DELETE FROM star")
        conn.execute("DELETE FROM watcher")
        conn.execute("DELETE FROM release")
        conn.execute("DELETE FROM pull_request")
        conn.execute("DELETE FROM issue")
        conn.execute("DELETE FROM repository")


def create_repository_row(owner: str, name: str, *, is_private: bool = False) -> None:
    """Insert a repository row for an owner without any stored Git data.

    Args:
        owner: Owner (user or organization) name.
        name: Repository name.
        is_private: Whether the repository is private.
    """
    db_url = str(settings.DATABASE_URL).replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(db_url) as conn:
        conn.execute(
            """
            INSERT INTO repository (id, owner_id, name, is_private, default_branch)
            SELECT %s, id, %s, %s, 'main' FROM principal WHERE lower_name = %s
            """,
            (str(uuid.uuid4()), name, is_private, owner.lower()),
        )


def _delete_redis_keys(redis_url: str) -> None:
    """Delete all keys from Redis.

    Args:
        redis_url: Redis connection URL.
    """
    client = redis.Redis.from_url(redis_url)
    try:
        for key in client.scan_iter("*"):
            client.delete(key)
    finally:
        client.close()


async def _delete_blob_objects(infrastructure: dict[str, str]) -> None:
    """Delete all objects from blob storage.

    Args:
        infrastructure: Infrastructure connection details.
    """
    client = S3Client(
        endpoint=infrastructure["S3_ENDPOINT"],
        access_key=infrastructure["S3_ACCESS_KEY"],
        secret_key=infrastructure["S3_SECRET_KEY"],
        bucket=infrastructure["S3_BUCKET"],
        secure=infrastructure["S3_SECURE"] == "True",
    )
    for key in await client.list_keys(""):
        await client.delete(key)


def _run_async(coroutine: Coroutine[Any, Any, None]) -> None:
    """Run a coroutine in a dedicated thread with its own event loop.

    Args:
        coroutine: The coroutine to run.
    """
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(asyncio.run, coroutine).result()


def delete_all_repositories(infrastructure: dict[str, str]) -> None:
    """Delete all repositories from the database, Redis and blob storage.

    Args:
        infrastructure: Infrastructure connection details.
    """
    _delete_repository_rows()
    _delete_redis_keys(infrastructure["REDIS_URL"])
    _run_async(_delete_blob_objects(infrastructure))


@pytest.fixture
def clean_repositories(infrastructure: dict[str, str]) -> Generator[None]:
    """Remove all repositories after each test.

    Args:
        infrastructure: Infrastructure connection details.

    Yields:
        None.
    """
    yield
    delete_all_repositories(infrastructure)


@pytest.fixture(scope="session")
def backend_url(infrastructure: dict[str, str], xprocess: XProcess) -> Generator[str]:
    """Start the backend server for integration and browser tests."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        backend_port = s.getsockname()[1]

    backend_env = os.environ.copy()
    backend_env.update(infrastructure)
    backend_cwd = BACKEND_DIR

    class BackendStarter(ProcessStarter):  # type: ignore[misc]
        terminate_on_interrupt = True
        pattern = "Application startup complete"
        env = backend_env
        args = [sys.executable, "-m", "uvicorn", "app.index:app", "--port", str(backend_port)]
        popen_kwargs = {"cwd": backend_cwd}
        max_read_lines = 1000

    backend_base_url = f"http://127.0.0.1:{backend_port}"
    xprocess.ensure("backend", BackendStarter, restart=True)

    yield backend_base_url

    xprocess.getinfo("backend").terminate()


@pytest.fixture
def random_email() -> str:
    """Generate a random email address for testing."""
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=7))
    return f"test_{suffix}@example.com"


@pytest.fixture
def random_password() -> str:
    """Generate a random password for testing."""
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=12))


@dataclass
class UserCredentials:
    """Test user data container."""

    email: str
    password: str


@pytest.fixture
def test_user(backend_url: str, random_email: str, random_password: str) -> UserCredentials:
    """Create a test user via the API and return credentials."""
    create_user_via_api(backend_url, random_email, random_password)
    return UserCredentials(email=random_email, password=random_password)


def create_user_via_api(api_base_url: str, email: str, password: str) -> dict[str, Any]:
    """Create a user via the private API."""
    with httpx2.Client() as client:
        response = client.post(
            f"{api_base_url}/api/v1/private/users/",
            json={"email": email, "password": password, "display_name": "Test User"},
        )
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result
