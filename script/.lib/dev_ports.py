"""Ports for script/develop, so several instances on one host never share one unnoticed.

    dev_ports.py http --config-dir DIR [--fixed] [--owner PID]   choose the HTTP port and write it into DIR/.storage/http
    dev_ports.py debugpy [--exclude PORT] [--owner PID]          choose the debugpy port
    dev_ports.py wait PORT...                      give a stopped instance a moment to release its ports

http and debugpy print the port, or end with status 1 when the one asked for (HA_PORT, HA_DEBUGPY_PORT) is taken.
"""

import argparse
from collections.abc import Callable
import fcntl
import json
import os
from pathlib import Path
import socket
import stat
import sys
import tempfile
import time
from typing import Any

from ha_cli.instance import is_unlinked_checkout_path, run_lock
import psutil

HTTP_PORT = 8123
DEBUGPY_PORT = 5678
SEARCH = 100
# Shared by checkouts for this user, but private to a container's own /tmp.
REGISTRY_DIR = Path("/tmp") / f"ha-dev-ports-{os.getuid()}"  # noqa: S108 - private directory and files validated before use
# Beside the store it describes, so script/setup/reset and a copied environment take both.
MARKER = "dev_http_port"


class PortError(Exception):
    """No usable port; the message says what to do."""


def is_free(port: int) -> bool:
    """Whether nothing answers on port and it can be bound."""
    # A bind alone is not enough: macOS lets 0.0.0.0 bind beside a 127.0.0.1 listener, such as a forwarded port,
    # which then receives what is meant for localhost.
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as client:
                client.settimeout(0.5)
                if client.connect_ex((host, port)) == 0:
                    return False
        except OSError:
            continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            # Must stay the wildcard, as Home Assistant and debugpy bind it: a narrower address misses taken ports.
            # CodeQL's py/bind-socket-all-network-interfaces is a false positive here, as nothing ever listens.
            server.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True


def requested_port(variable: str) -> int | None:
    """The port the environment variable asks for, if it is set."""
    value = os.environ.get(variable)
    if not value:
        return None
    if not value.isdecimal() or not 0 < int(value) < 65536:
        raise PortError(f"{variable}={value} is not a port number")
    return int(value)


def exactly(port: int, hint: str, *, reserved: frozenset[int] = frozenset()) -> int:
    """Return port, or fail when something else uses it."""
    if port in reserved:
        raise PortError(f"port {port} is reserved by another Home Assistant development instance. {hint}")
    if not is_free(port):
        raise PortError(f"port {port} is in use by another process, which is left running. {hint}")
    return port


def first_free(start: int, *, exclude: int | None = None, reserved: frozenset[int] = frozenset()) -> int:
    """The first free port from start on, excluding another selected port."""
    for port in range(start, min(start + SEARCH, 65536)):
        if port != exclude and port not in reserved and is_free(port):
            return port
    raise PortError(f"no free port between {start} and {start + SEARCH - 1}")


def read_json(path: Path) -> Any:
    """The decoded file, or None when it is missing or not JSON."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None


def write_json(path: Path, content: Any) -> None:
    """Replace path atomically, readable by the owner only."""
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(content, stream, indent=2)
        Path(name).replace(path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def _private_file(path: Path, flags: int) -> int:
    """Open a regular, unshared file owned by this user without following links."""
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
    except BaseException:
        os.close(fd)
        raise
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        os.close(fd)
        raise PortError(f"Unsafe development port registry file: {path}")
    return fd


def _process_birth(pid: int) -> float | None:
    """Identify a live process belonging to this user, including across exec."""
    try:
        process = psutil.Process(pid)
        if process.uids().real != os.getuid() or process.status() == psutil.STATUS_ZOMBIE:
            return None
        return process.create_time()
    except psutil.NoSuchProcess:
        return None
    except psutil.Error as err:
        raise PortError("Cannot verify a development port reservation owner") from err


def _live_reservations(path: Path) -> dict[str, Any]:
    """Read the private registry and discard records of exited or reused PIDs."""
    try:
        with os.fdopen(_private_file(path, os.O_RDONLY), "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise PortError(f"Invalid development port registry: {path}")
    live = {}
    for pid, record in data.items():
        if (
            not pid.isdecimal()
            or int(pid) <= 0
            or not isinstance(record, dict)
            or type(record.get("birth")) not in (int, float)
            or not isinstance(record.get("ports"), list)
            or (record.get("config") is not None and not isinstance(record["config"], str))
            or any(type(port) is not int or not 0 < port < 65536 for port in record["ports"])
        ):
            raise PortError(f"Invalid development port registry: {path}")
        if _process_birth(int(pid)) == record["birth"]:
            live[pid] = record
    return live


def _reserve_port(owner: int | None, choose: Callable[[frozenset[int]], int], *, config_dir: Path | None = None) -> int:
    """Serialize cooperating launchers and keep their port reserved until they exit."""
    if owner is None:
        return choose(frozenset())
    if owner <= 0 or (birth := _process_birth(owner)) is None:
        raise PortError("The development port reservation owner is not running")

    REGISTRY_DIR.mkdir(mode=0o700, exist_ok=True)
    info = REGISTRY_DIR.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise PortError(f"Unsafe development port registry directory: {REGISTRY_DIR}")

    path = REGISTRY_DIR / "reservations.json"
    key = str(owner)
    with os.fdopen(_private_file(REGISTRY_DIR / "lock", os.O_RDWR | os.O_CREAT), "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        live = _live_reservations(path)
        previous = live.get(key, {})
        config = str(config_dir.resolve()) if config_dir is not None else previous.get("config")
        others = [record for pid, record in live.items() if pid != key]
        if config is not None and any(record.get("config") == config for record in others):
            raise PortError("Another Home Assistant development launcher owns this configuration")
        reserved = frozenset(port for record in others for port in record["ports"])
        port = choose(reserved)
        ports = previous.get("ports", [])
        live[key] = {"birth": birth, "ports": sorted({*ports, port}), "config": config}
        write_json(path, live)
        return port


def _validate_storage(config_dir: Path) -> None:
    """Refuse to modify storage linked outside this checkout."""
    storage = config_dir / ".storage"
    for path in (config_dir, storage, storage / "http", storage / MARKER, config_dir / ".ha_run.lock"):
        if not is_unlinked_checkout_path(path) or (path.is_file() and path.stat().st_nlink != 1):
            raise PortError(f"Refusing linked Home Assistant storage: {path}")


def http_port(config_dir: Path, *, fixed: bool, owner: int | None = None) -> int:
    """Choose the HTTP port and make the store say it, the only place Home Assistant reads it from.

    A stored port other than 8123 that this script did not write was set under Settings > System > Network: it is
    used or the start fails, and it comes back after a run with another HA_PORT.
    """
    # Hold the same lock as Home Assistant while updating its store.
    with run_lock(config_dir / ".ha_run.lock") as acquired:
        if not acquired:
            raise PortError(f"Home Assistant is already running on {config_dir}/ — stop it first")
        return _reserve_port(
            owner, lambda reserved: _choose_http_port(config_dir, fixed=fixed, reserved=reserved), config_dir=config_dir
        )


def _choose_http_port(config_dir: Path, *, fixed: bool, reserved: frozenset[int]) -> int:
    store_file = config_dir / ".storage" / "http"
    store = read_json(store_file)
    if not isinstance(store, dict) or not isinstance(store.get("data"), dict):
        raise PortError(f"{store_file} is missing or unreadable — run script/setup/seed-http-config")
    data = store["data"]
    stable = data.get("stable", data)
    pending = data.get("pending")
    # Home Assistant starts with a pending config until that one has failed its trial.
    trial = pending if pending and pending.get("error") is None else None
    slots = {"stable": stable}
    if trial is not None:
        slots["pending"] = trial
    active = "pending" if trial is not None else "stable"

    marker_file = store_file.with_name(MARKER)
    try:
        marker = json.loads(marker_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        marker = {}
    except (OSError, ValueError) as err:
        raise PortError(f"Cannot read development HTTP port marker: {marker_file}") from err
    if not isinstance(marker, dict):
        raise PortError(f"{marker_file} is invalid")
    preferences = {}
    for name, slot in slots.items():
        previous = marker.get(name)
        # Home Assistant promotes the pending configuration by assigning it to stable,
        # preserving created_at. A rejected trial leaves the stable identity unchanged.
        # When timestamps coincide and pending has cleared, promotion takes precedence:
        # a cancellation with otherwise identical configurations cannot be distinguished.
        old_pending = marker.get("pending")
        if (
            name == "stable"
            and slot.get("created_at") is not None
            and isinstance(old_pending, dict)
            and old_pending.get("created_at") == slot["created_at"]
            and (pending is None or not isinstance(previous, dict) or previous.get("created_at") != slot["created_at"])
        ):
            previous = old_pending
        # The original marker held only the active slot; recover that preference if possible.
        if previous is None and name == active and "written" in marker:
            previous = marker
        preferences[name] = _slot_preference(slot, previous)
    preferred = preferences[active]

    if (requested := requested_port("HA_PORT")) is not None:
        port = exactly(requested, "Choose another HA_PORT, or leave it unset.", reserved=reserved)
    elif preferred != HTTP_PORT:
        port = exactly(
            preferred,
            "It is the port set under Settings > System > Network; HA_PORT=<port> overrides it.",
            reserved=reserved,
        )
    elif fixed:
        port = exactly(
            HTTP_PORT, "This container forwards only that one — stop what holds it, or set HA_PORT.", reserved=reserved
        )
    else:
        port = first_free(HTTP_PORT, reserved=reserved)

    # Write the marker first. If changing the HTTP store fails after this, the next
    # attempt can recover the preference from either the before or written port.
    write_json(
        marker_file,
        {
            name: {
                "before": slot.get("server_port", HTTP_PORT),
                "written": port,
                "preferred": preferences[name],
                "created_at": slot.get("created_at"),
            }
            for name, slot in slots.items()
        },
    )
    if any(slot.get("server_port", HTTP_PORT) != port for slot in slots.values()):
        for slot in slots.values():
            slot["server_port"] = port
        write_json(store_file, store)
    return port


def _slot_preference(slot: dict, previous: Any) -> int:
    """Recover the intended port only if this is still the configuration we changed."""
    stored = slot.get("server_port", HTTP_PORT)
    preferred = stored
    if (
        isinstance(previous, dict)
        and stored in (previous.get("before"), previous.get("written"))
        and ("created_at" not in previous or previous["created_at"] == slot.get("created_at"))
    ):
        preferred = previous.get("preferred", stored)
    if any(type(value) is not int or not 0 < value < 65536 for value in (stored, preferred)):
        raise PortError("Home Assistant's stored HTTP port is invalid")
    return preferred


def debugpy_port(*, exclude: int | None = None, owner: int | None = None) -> int:
    """Choose the port the debugpy integration listens on."""
    return _reserve_port(owner, lambda reserved: _choose_debugpy_port(exclude, reserved))


def _choose_debugpy_port(exclude: int | None, reserved: frozenset[int]) -> int:
    if (requested := requested_port("HA_DEBUGPY_PORT")) is not None:
        if requested == exclude:
            raise PortError("HA_PORT and HA_DEBUGPY_PORT need distinct ports")
        return exactly(requested, "Choose another HA_DEBUGPY_PORT, or leave it unset.", reserved=reserved)
    return first_free(DEBUGPY_PORT, exclude=exclude, reserved=reserved)


def wait_until_free(ports: list[int], seconds: float = 5.0) -> None:
    """Return once every port is free, or after seconds: someone else may hold one."""
    deadline = time.monotonic() + seconds
    while not all(is_free(port) for port in ports) and time.monotonic() < deadline:
        time.sleep(0.2)


def main(argv: list[str] | None = None) -> int:
    """Run one of the three commands."""
    parser = argparse.ArgumentParser(prog="dev_ports.py")
    sub = parser.add_subparsers(dest="command", required=True)
    http = sub.add_parser("http")
    http.add_argument("--config-dir", type=Path, required=True)
    http.add_argument("--fixed", action="store_true")
    http.add_argument("--owner", type=int)
    debugpy = sub.add_parser("debugpy")
    debugpy.add_argument("--exclude", type=int)
    debugpy.add_argument("--owner", type=int)
    sub.add_parser("wait").add_argument("ports", type=int, nargs="+")
    args = parser.parse_args(argv)

    try:
        if args.command == "wait":
            wait_until_free(args.ports)
        elif args.command == "http":
            _validate_storage(args.config_dir)
            print(http_port(args.config_dir, fixed=args.fixed, owner=args.owner))
        else:
            print(debugpy_port(exclude=args.exclude, owner=args.owner))
    except PortError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        print("error: Cannot read or update Home Assistant development storage", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
