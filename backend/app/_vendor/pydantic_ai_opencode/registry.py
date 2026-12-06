"""OpenCode model catalog fetched from the public inference APIs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast

import httpx2

if TYPE_CHECKING:
    from collections.abc import Mapping

    from httpx2 import AsyncClient

__all__ = [
    "CATALOG_URLS",
    "CatalogError",
    "ModelInfo",
    "ServiceName",
    "UnknownModelError",
    "WireFormat",
    "list_model_info",
    "list_models",
    "model_info",
    "split_model_id",
]

type ServiceName = Literal["opencode", "opencode-go"]
type WireFormat = Literal["responses", "messages", "chat", "google"]

SERVICE_NAMES: tuple[ServiceName, ServiceName] = ("opencode", "opencode-go")
CATALOG_URLS: Mapping[ServiceName, str] = {
    "opencode": "https://opencode.ai/inference/v1/models",
    "opencode-go": "https://opencode.ai/inference/go/v1/models",
}

CATALOG_TIMEOUT_SECONDS = 5.0


class CatalogError(ValueError):
    """The OpenCode model catalog is unavailable or malformed."""


class UnknownModelError(CatalogError):
    """The requested model is absent from the current catalog."""


_WIRE_FORMATS: Mapping[str, WireFormat] = {
    "chat-completions": "chat",
    "generate-content": "google",
    "interactions": "google",
    "messages": "messages",
    "responses": "responses",
}


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """Routing metadata for an OpenCode model id."""

    id: str
    service: ServiceName
    name: str
    wire: WireFormat


def _validate_service(service: str) -> ServiceName:
    if service not in CATALOG_URLS:
        raise ValueError("Unknown OpenCode service. Use 'opencode' or 'opencode-go'.")
    return cast(ServiceName, service)


def _wire_format(model: Mapping[str, Any]) -> WireFormat | None:
    recommended = model.get("recommended_api")
    if isinstance(recommended, str) and recommended in _WIRE_FORMATS:
        return _WIRE_FORMATS[recommended]

    apis = model.get("api")
    if isinstance(apis, dict):
        for api, wire in _WIRE_FORMATS.items():
            if api in apis:
                return wire
    return None


def _parse_catalog(payload: object) -> dict[str, WireFormat]:
    if not isinstance(payload, dict):
        raise CatalogError("OpenCode model catalog must be a JSON object.")
    data = payload.get("data")
    if not isinstance(data, list):
        raise CatalogError("OpenCode model catalog must contain a data list.")

    models: dict[str, WireFormat] = {}
    for entry in data:
        if not isinstance(entry, dict) or entry.get("type") != "chat":
            continue
        model_id = entry.get("id")
        if not isinstance(model_id, str) or not model_id:
            continue
        wire = _wire_format(entry)
        if wire is not None:
            models[model_id] = wire
    return models


async def _fetch_catalog(service: ServiceName, *, http_client: AsyncClient | None = None) -> dict[str, WireFormat]:
    url = CATALOG_URLS[service]
    if http_client is None:
        async with httpx2.AsyncClient(timeout=CATALOG_TIMEOUT_SECONDS) as client:
            response = await client.get(url)
            response.raise_for_status()
            return _parse_catalog(response.json())

    response = await http_client.get(url, timeout=CATALOG_TIMEOUT_SECONDS)
    response.raise_for_status()
    return _parse_catalog(response.json())


def split_model_id(model_id: str) -> tuple[ServiceName, str]:
    """Split and validate an OpenCode model id into service and model name."""
    if "/" not in model_id:
        raise ValueError(
            f"Expected 'service/model', got {model_id!r}. Try 'opencode/gpt-5.5' or 'opencode-go/glm-5.1'."
        )

    service, name = model_id.split("/", 1)
    service = _validate_service(service)
    if not name:
        raise ValueError(f"Expected a model name after the service in {model_id!r}.")
    return service, name


async def model_info(model_id: str, *, http_client: AsyncClient | None = None) -> ModelInfo:
    """Return routing metadata for an available OpenCode model id."""
    service, name = split_model_id(model_id)
    registry = await _fetch_catalog(service, http_client=http_client)
    wire = registry.get(name)
    if wire is None:
        known = ", ".join(f"{service}/{model}" for model in registry)
        raise UnknownModelError(f"Unknown model {name!r} for service {service!r}. Known models: {known}.")
    return ModelInfo(id=f"{service}/{name}", service=service, name=name, wire=wire)


async def list_model_info(
    service: str | None = None,
    *,
    wire: WireFormat | None = None,
    http_client: AsyncClient | None = None,
) -> list[ModelInfo]:
    """Return routing metadata for available models, optionally filtered."""
    services = SERVICE_NAMES if service is None else (_validate_service(service),)
    models: list[ModelInfo] = []

    for service_name in services:
        for name, model_wire in (await _fetch_catalog(service_name, http_client=http_client)).items():
            if wire is None or model_wire == wire:
                models.append(
                    ModelInfo(
                        id=f"{service_name}/{name}",
                        service=service_name,
                        name=name,
                        wire=model_wire,
                    )
                )

    return models


async def list_models(
    service: str | None = None,
    *,
    wire: WireFormat | None = None,
    http_client: AsyncClient | None = None,
) -> list[str]:
    """Return available OpenCode model ids, optionally filtered by service or wire."""
    return [model.id for model in await list_model_info(service, wire=wire, http_client=http_client)]
