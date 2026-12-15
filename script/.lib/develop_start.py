"""Serialize preparation until Home Assistant owns its configuration lock."""

import fcntl
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time

from ha_cli.instance import develop_run, run_state


def main() -> int:
    """Launch one preparation at a time without holding the lock for the life of Home Assistant."""
    path = Path(".local") / "ha-develop-start.lock"
    path.parent.mkdir(exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, 0o600), "r+") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(f"Refusing an invalid development startup lock: {path}")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("This checkout is already preparing a Home Assistant instance.", file=sys.stderr)
            return 1

        env = {**os.environ, "HA_DEVELOP_STARTUP_PARENT_PID": str(os.getpid())}
        child = subprocess.Popen(sys.argv[1:], env=env)

        def forward(signum: int, _frame: object) -> None:
            if child.poll() is None:
                child.send_signal(signum)

        signal.signal(signal.SIGTERM, forward)
        signal.signal(signal.SIGINT, forward)
        while child.poll() is None:
            record = develop_run()
            config_dir = record.get("config_dir")
            if record.get("pid") == child.pid and isinstance(config_dir, str):
                state = run_state(Path(config_dir) / ".ha_run.lock")
                if state.running and state.pid == child.pid:
                    break
            time.sleep(0.1)

    status = child.wait()
    return 128 - status if status < 0 else status


if __name__ == "__main__":
    sys.exit(main())
