import asyncio
import shutil
import uuid
from typing import TYPE_CHECKING

import anyio
import pytest
from pydantic_ai.workspaces import Workspace

from app.services.agent_runner import AgentRunnerService

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType

    from pydantic_ai_harness.smol_sandbox import SmolSandbox, SmolSandboxBackend


@pytest.fixture
def native_smol_checkpoints() -> ModuleType:
    if shutil.which("mkfs.ext4") is None:
        pytest.skip("Native Smol checkpoints require e2fsprogs (mkfs.ext4) on the host PATH")
    return pytest.importorskip("smol")


async def test_native_checkpoint_resume_and_fork_isolation(
    native_smol_checkpoints: ModuleType,
    smol_sandbox: SmolSandboxBackend,
    smol_sandbox_capability: SmolSandbox,
    tmp_path: Path,
) -> None:
    smol = native_smol_checkpoints
    snapshots: list[str] = []
    forks = []
    first = Workspace(smol_sandbox)
    try:
        await first.write_text("/usr/local/gitedge-test/value", "dependency\n")
        await first.write_text("/workspace/value", "initial\n")
        assert (await first.run(["chmod", "751", "/workspace/value"])).exit_code == 0
        assert (await first.run(["ln", "-s", "/workspace/value", "/workspace/link"])).exit_code == 0
        image = await AgentRunnerService.snapshot_workspace(smol_sandbox, checkpoint_dir=tmp_path)
        snapshots.append(image)
        await AgentRunnerService.stop_workspace(smol_sandbox)
        for _ in range(2):
            fork = await AgentRunnerService.workspace_backend(
                smol_sandbox_capability, f"fork-{uuid.uuid4()}", snapshot_id=image
            )
            forks.append(fork)
            workspace = Workspace(fork)
            assert await workspace.read_text("/usr/local/gitedge-test/value") == "dependency\n"
            assert await workspace.read_text("/workspace/link") == "initial\n"
            assert (await workspace.run(["stat", "-c", "%a", "/workspace/value"])).stdout == "751\n"
        await Workspace(forks[0]).write_text("/workspace/value", "changed\n")
        await Workspace(forks[0]).remove("/usr/local/gitedge-test/value")
        next_image = await AgentRunnerService.snapshot_workspace(forks[0], checkpoint_dir=tmp_path)
        snapshots.append(next_image)
        assert await Workspace(forks[1]).read_text("/workspace/value") == "initial\n"
        await AgentRunnerService.stop_workspace(forks[0])
        forks[0] = await AgentRunnerService.workspace_backend(
            smol_sandbox_capability, f"resume-{uuid.uuid4()}", snapshot_id=next_image
        )
        assert await Workspace(forks[0]).read_text("/workspace/value") == "changed\n"
        assert not await Workspace(forks[0]).exists("/usr/local/gitedge-test/value")
    finally:
        for fork in forks:
            await AgentRunnerService.stop_workspace(fork)
        for image in snapshots:
            await smol.AsyncMachine.delete_checkpoint(image, smol.ConnectOptions(target="local"))


async def wait_for_file(workspace: Workspace, path: str) -> str:
    """Wait for a complete message from the checkpoint worker."""
    async with asyncio.timeout(10):
        while not await workspace.exists(path):  # noqa: ASYNC110 - the VM cannot signal a host event
            await asyncio.sleep(0.05)
        return await workspace.read_text(path)


async def test_native_checkpoint_preserves_a_running_process(
    native_smol_checkpoints: ModuleType,
    smol_sandbox: SmolSandboxBackend,
    smol_sandbox_capability: SmolSandbox,
    tmp_path: Path,
) -> None:
    smol = native_smol_checkpoints
    token = uuid.uuid4().hex
    worker = anyio.Path(__file__).with_name("checkpoint_worker.py")
    restored = None
    image = None
    try:
        workspace = Workspace(smol_sandbox)
        await workspace.write_bytes("/workspace/worker.py", await worker.read_bytes())
        launch = await workspace.run(["python3", "/workspace/worker.py", token], timeout=10)
        assert launch.exit_code == 0, launch.stderr
        pid = await wait_for_file(workspace, "/workspace/ready")
        assert pid.isdigit()
        image = await AgentRunnerService.snapshot_workspace(smol_sandbox, checkpoint_dir=tmp_path)
        await AgentRunnerService.stop_workspace(smol_sandbox)
        restored = await AgentRunnerService.workspace_backend(
            smol_sandbox_capability, "process-restore", snapshot_id=image
        )
        workspace = Workspace(restored)
        assert await workspace.exists(f"/proc/{pid}")
        await workspace.write_text("/workspace/release", "continue")
        assert await wait_for_file(workspace, "/workspace/result") == token
    finally:
        if restored is not None:
            await AgentRunnerService.stop_workspace(restored)
        if image is not None:
            await smol.AsyncMachine.delete_checkpoint(image, smol.ConnectOptions(target="local"))
