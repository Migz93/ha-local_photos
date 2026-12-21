"""Whether Home Assistant is running locally, and since when.

The development instance is shared: the developer starts, stops, and restarts it
while an agent is working, and the agent does the same. Neither side may assume
its own last action still holds. This answers the question authoritatively and
cheaply, so nobody has to go digging through `ps` output.

`homeassistant/runner.py` holds an exclusive `flock` on `.ha_run.lock` for as
long as it runs, and deliberately never unlinks the file — so the file existing
proves nothing, and only the lock does. The contents are what the last run wrote
at startup, and are current only while that lock is held.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
import fcntl
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Generator

# script/ha exports the config directory of the active Home Assistant environment.
CONFIG_DIR = Path(os.environ.get("HA_CONFIG_DIR", "config"))
LOCK_FILE = CONFIG_DIR / ".ha_run.lock"
DEVELOP_RUN = Path(".local/ha-develop.json")


@dataclass(frozen=True)
class RunState:
    """What the run lock says about the local instance."""

    running: bool
    pid: int | None = None
    started: datetime | None = None

    @property
    def uptime(self) -> str:
        """Return how long the instance has been up, as a short human string."""
        if self.started is None:
            return "unknown"
        seconds = int((datetime.now(UTC) - self.started).total_seconds())
        if seconds < 60:
            return f"{seconds}s"
        if seconds < 3600:
            return f"{seconds // 60}m {seconds % 60}s"
        return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


@contextmanager
def run_lock(lock_file: Path | None = None) -> Generator[bool]:
    """Hold Home Assistant's single-instance lock, yielding whether we got it.

    `homeassistant.runner.ensure_single_execution` takes the same `flock` on the
    same file, so holding it means Home Assistant cannot start underneath us,
    and failing to take it means Home Assistant is already running.
    """
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    lock_file = lock_file or LOCK_FILE
    with os.fdopen(os.open(lock_file, flags, 0o600), "r+", encoding="utf-8") as handle:
        lock_stat = os.fstat(handle.fileno())
        if not stat.S_ISREG(lock_stat.st_mode) or lock_stat.st_nlink != 1:
            raise OSError(f"Home Assistant lock is not a regular unshared file: {lock_file}")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            # A maintenance lock must never advertise the previous process as its owner.
            handle.seek(0)
            handle.truncate()
            handle.flush()
            yield True


def run_state(lock_file: Path | None = None) -> RunState:
    """Return whether a local Home Assistant currently holds its run lock."""
    lock_file = lock_file or LOCK_FILE
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    running = False
    try:
        with os.fdopen(os.open(lock_file, flags), "rb") as handle:
            lock_stat = os.fstat(handle.fileno())
            if not stat.S_ISREG(lock_stat.st_mode):
                return RunState(running=False)
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                running = True
            else:
                return RunState(running=False)
            if lock_stat.st_nlink != 1:
                return RunState(running=True)
            raw = handle.read().strip()
    except FileNotFoundError:
        return RunState(running=running)
    except OSError:
        return RunState(running=True)

    if not raw:
        return RunState(running=True)
    try:
        info = json.loads(raw)
        started = datetime.fromtimestamp(float(info["start_ts"]), tz=UTC)
    except ValueError, KeyError, TypeError, OverflowError, OSError:
        return RunState(running=True)
    pid = info.get("pid")
    return RunState(running=True, pid=pid if type(pid) is int else None, started=started)


def is_unlinked_checkout_path(path: Path) -> bool:
    """Return whether a path is inside this checkout and crosses no symbolic link."""
    checkout = Path.cwd()
    absolute = path.absolute()
    if not absolute.is_relative_to(checkout):
        return False
    for part in absolute.relative_to(checkout).parts:
        if part == "..":
            return False
        checkout /= part
        if checkout.is_symlink():
            return False
    return True


def stop_development_instances(config_root: Path) -> None:
    """Signal only Home Assistant processes holding this checkout's configuration locks."""
    checkout = Path.cwd()
    default_config = checkout / "config"
    config_root = config_root.absolute()
    for root in (default_config, config_root):
        if not is_unlinked_checkout_path(root):
            raise RuntimeError(f"Refusing to stop Home Assistant through a linked configuration root: {root}")
    for lock in (default_config / ".ha_run.lock", *config_root.glob("*/.ha_run.lock")):
        if lock.is_symlink() or lock.parent.is_symlink():
            continue
        state = run_state(lock)
        if not state.running:
            continue
        if not isinstance(state.pid, int) or state.pid <= 1:
            raise RuntimeError(f"Cannot identify the running Home Assistant for {lock.parent}")
        argv = subprocess.run(
            ["ps", "-ww", "-p", str(state.pid), "-o", "command="], capture_output=True, text=True, check=False
        )
        suffix = f" --config {lock.parent} --debug"
        executable, marker, tail = argv.stdout.strip().rpartition(suffix)
        if (
            argv.returncode
            or not executable
            or not marker
            or tail
            or Path(executable.rsplit(maxsplit=1)[-1]).name != "hass"
        ):
            raise RuntimeError(f"The lock for {lock.parent} does not identify a Home Assistant development process")
        try:
            os.kill(state.pid, signal.SIGTERM)
        except ProcessLookupError:
            continue


def develop_run() -> dict[str, Any]:
    """Return what script/develop recorded about the instance it last started: environment, version, who."""
    try:
        record = json.loads(DEVELOP_RUN.read_text(encoding="utf-8"))
        return record if isinstance(record, dict) else {}
    except OSError, ValueError:
        return {}
