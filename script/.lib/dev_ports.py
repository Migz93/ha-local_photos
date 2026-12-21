"""Ports for script/develop, so several instances on one host never share one unnoticed.

    dev_ports.py http --config-dir DIR [--fixed]   choose the HTTP port and write it into DIR/.storage/http
    dev_ports.py debugpy [--exclude PORT]          choose the debugpy port
    dev_ports.py wait PORT...                      give a stopped instance a moment to release its ports

http and debugpy print the port, or end with status 1 when the one asked for (HA_PORT, HA_DEBUGPY_PORT) is taken.
"""

import argparse
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from typing import Any

from ha_cli.instance import is_unlinked_checkout_path, run_lock

HTTP_PORT = 8123
DEBUGPY_PORT = 5678
SEARCH = 100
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


def exactly(port: int, hint: str) -> int:
    """Return port, or fail when something else uses it."""
    if not is_free(port):
        raise PortError(f"port {port} is in use by another process, which is left running. {hint}")
    return port


def first_free(start: int, *, exclude: int | None = None) -> int:
    """The first free port from start on, excluding another selected port."""
    for port in range(start, min(start + SEARCH, 65536)):
        if port != exclude and is_free(port):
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


def _validate_storage(config_dir: Path) -> None:
    """Refuse to modify storage linked outside this checkout."""
    storage = config_dir / ".storage"
    for path in (config_dir, storage, storage / "http", storage / MARKER, config_dir / ".ha_run.lock"):
        if not is_unlinked_checkout_path(path) or (path.is_file() and path.stat().st_nlink != 1):
            raise PortError(f"Refusing linked Home Assistant storage: {path}")


def http_port(config_dir: Path, *, fixed: bool) -> int:
    """Choose the HTTP port and make the store say it, the only place Home Assistant reads it from.

    A stored port other than 8123 that this script did not write was set under Settings > System > Network: it is
    used or the start fails, and it comes back after a run with another HA_PORT.
    """
    # Hold the same lock as Home Assistant while updating its store.
    with run_lock(config_dir / ".ha_run.lock") as acquired:
        if not acquired:
            raise PortError(f"Home Assistant is already running on {config_dir}/ — stop it first")
        return _choose_http_port(config_dir, fixed=fixed)


def _choose_http_port(config_dir: Path, *, fixed: bool) -> int:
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
    marker = read_json(marker_file)
    if marker is None:
        marker = {}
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
        port = exactly(requested, "Choose another HA_PORT, or leave it unset.")
    elif preferred != HTTP_PORT:
        port = exactly(preferred, "It is the port set under Settings > System > Network; HA_PORT=<port> overrides it.")
    elif fixed:
        port = exactly(HTTP_PORT, "This container forwards only that one — stop what holds it, or set HA_PORT.")
    else:
        port = first_free(HTTP_PORT)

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


def debugpy_port(*, exclude: int | None = None) -> int:
    """Choose the port the debugpy integration listens on."""
    if (requested := requested_port("HA_DEBUGPY_PORT")) is not None:
        if requested == exclude:
            raise PortError("HA_PORT and HA_DEBUGPY_PORT need distinct ports")
        return exactly(requested, "Choose another HA_DEBUGPY_PORT, or leave it unset.")
    return first_free(DEBUGPY_PORT, exclude=exclude)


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
    sub.add_parser("debugpy").add_argument("--exclude", type=int)
    sub.add_parser("wait").add_argument("ports", type=int, nargs="+")
    args = parser.parse_args(argv)

    try:
        if args.command == "wait":
            wait_until_free(args.ports)
        elif args.command == "http":
            _validate_storage(args.config_dir)
            print(http_port(args.config_dir, fixed=args.fixed))
        else:
            print(debugpy_port(exclude=args.exclude))
    except PortError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        print("error: Cannot read or update Home Assistant development storage", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
