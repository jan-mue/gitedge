"""Provider workspaces using PydanticAI's standard interfaces."""

import math
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic_ai.workspaces import WorkspaceCommand


def command_argv(command: WorkspaceCommand, *, shell: bool, env: Mapping[str, str] | None) -> list[str]:
    """Use a shell only for explicit shell commands."""
    if isinstance(command, str) != shell:
        raise TypeError("String commands require shell=True; argv commands require shell=False")
    if not isinstance(command, str) and not command:
        raise ValueError("Command argv must not be empty")
    environment = env or {}
    if any(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) is None for key in environment):
        raise ValueError("Invalid environment variable name")
    return ["/bin/sh", "-c", command] if isinstance(command, str) else list(command)


def validate_timeout(timeout: float | None) -> None:
    """Reject invalid command deadlines before contacting a provider."""
    if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("Timeout must be a positive finite number or None")
