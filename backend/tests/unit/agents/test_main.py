import restate
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_ai import RunCancelled

from app.agents.main import agent_runs
from app.services.agent_runner import failure_code


def test_discovery_advertises_bounded_invocation_retries() -> None:
    app = FastAPI()
    app.mount("/restate", restate.app(services=[agent_runs], protocol="request_response"))
    with TestClient(app) as client:
        response = client.get(
            "/restate/discover", headers={"Accept": "application/vnd.restate.endpointmanifest.v4+json"}
        )
    assert response.status_code == 200
    service = response.json()["services"][0]
    assert service["retryPolicyMaxAttempts"] == 3
    assert service["retryPolicyOnMaxAttempts"] == "PAUSE"


def test_failure_code_hides_unknown_error_messages() -> None:
    error = ValueError("private provider response")
    assert failure_code(error) == "ValueError"


def test_failure_code_preserves_cancellation() -> None:
    assert failure_code(RunCancelled("Run stopped")) == "RunCancelled"
