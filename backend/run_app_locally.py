"""Run the FastAPI application locally with auto-reload."""

import logging
import threading

import httpx2
import uvicorn
from tenacity import after_log, before_log, retry, retry_if_exception_type, stop_after_attempt, wait_fixed

from app.config import settings

logger = logging.getLogger(__name__)

PORT = 8000
RESTATE_DEPLOYMENT_URL = f"http://host.docker.internal:{PORT}/restate"
REGISTRATION_ATTEMPTS = 30
REGISTRATION_WAIT_SECONDS = 1


@retry(
    stop=stop_after_attempt(REGISTRATION_ATTEMPTS),
    wait=wait_fixed(REGISTRATION_WAIT_SECONDS),
    retry=retry_if_exception_type(httpx2.HTTPError),
    before=before_log(logger, logging.INFO),
    after=after_log(logger, logging.WARNING),
)
def register_restate_deployment() -> None:
    """Register the local endpoint, retrying until the server can be discovered."""
    headers = {"Authorization": f"Bearer {settings.RESTATE_AUTH_TOKEN}"} if settings.RESTATE_AUTH_TOKEN else {}
    with httpx2.Client(timeout=5) as client:
        response = client.post(
            f"{settings.RESTATE_ADMIN_URL.rstrip('/')}/deployments",
            json={"uri": RESTATE_DEPLOYMENT_URL, "force": True, "use_http_11": True},
            headers=headers,
        )
        response.raise_for_status()


def start_restate_registration() -> None:
    """Register only in local development, without delaying the dev server."""
    if settings.VERCEL_ENV != "development" or not settings.RESTATE_ADMIN_URL:
        return
    threading.Thread(target=register_restate_deployment, name="restate-registration", daemon=True).start()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    start_restate_registration()
    uvicorn.run("app.index:app", port=PORT, reload=True, timeout_graceful_shutdown=5)
