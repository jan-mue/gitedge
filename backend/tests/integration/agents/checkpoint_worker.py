"""A detached process that must survive a sandbox checkpoint to return its token."""

import os
import sys
import time
from pathlib import Path


def send(name: str, message: str) -> None:
    """Publish a complete file to the polling test."""
    pending = Path(f"{name}.tmp")
    pending.write_text(message)
    pending.replace(name)


def main(token: str) -> None:
    """Detach from the command session and wait for the test to resume the machine."""
    if os.fork():
        return
    os.setsid()
    os.closerange(0, 3)
    send("ready", str(os.getpid()))
    while not Path("release").exists():
        time.sleep(0.05)
    send("result", token)


if __name__ == "__main__":
    main(sys.argv[1])
