import re

import pytest
import restate
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_ai import RunCancelled

from app.agents.main import PRODUCTION_SERVICE_NAME, agent_runs, restate_service_name
from app.services.agent_runner import failure_code


def test_service_name_is_shared_outside_preview() -> None:
    assert restate_service_name("production", "main") == PRODUCTION_SERVICE_NAME
    assert restate_service_name("development", None) == PRODUCTION_SERVICE_NAME


def test_service_name_is_scoped_to_the_preview_branch() -> None:
    name = restate_service_name("preview", "feat/langfuse-pydan")

    assert name == "GitEdgeAgentRunsPreview-feat-langfuse-pydan"
    assert re.fullmatch(r"[A-Za-z0-9_.-]+", name)


def test_preview_requires_a_branch() -> None:
    with pytest.raises(RuntimeError):
        restate_service_name("preview", None)
    with pytest.raises(RuntimeError):
        restate_service_name("preview", "  ")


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
