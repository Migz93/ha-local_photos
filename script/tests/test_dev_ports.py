"""Tests for script/.lib/dev_ports.py and for how script/ha finds the instance, against real sockets."""

from collections.abc import Iterator
import fcntl
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from types import ModuleType

import pytest

LIB = Path(__file__).parents[1] / ".lib"


@pytest.fixture
def dev_ports(monkeypatch: pytest.MonkeyPatch, socket_enabled: None, tmp_path: Path) -> ModuleType:
    """The module with free test ports as its defaults: a real instance may hold 8123 while the tests run."""
    monkeypatch.syspath_prepend(str(LIB))
    for variable in ("HA_PORT", "HA_DEBUGPY_PORT"):
        monkeypatch.delenv(variable, raising=False)
    module = importlib.import_module("dev_ports")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        base = probe.getsockname()[1]
    monkeypatch.setattr(module, "HTTP_PORT", base)
    monkeypatch.setattr(module, "REGISTRY_DIR", tmp_path / "reservations")
    return module


@pytest.fixture
def taken(socket_enabled: None) -> Iterator[socket.socket]:
    """A listener on the loopback address only, as a forwarded port is."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        yield server


def _config(tmp_path: Path, stable: int, pending: int | None = None) -> Path:
    (tmp_path / ".storage").mkdir()
    data = {
        "stable": {"server_port": stable, "cors_allowed_origins": ["*"], "error": None},
        "pending": None if pending is None else {"server_port": pending, "error": None},
        "yaml_migration_done": True,
    }
    (tmp_path / ".storage" / "http").write_text(json.dumps({"version": 3, "data": data}), encoding="utf-8")
    return tmp_path


def _data(config: Path) -> dict:
    return json.loads((config / ".storage" / "http").read_text(encoding="utf-8"))["data"]


@pytest.mark.unit
def test_a_loopback_listener_makes_a_port_taken(dev_ports: ModuleType, taken: socket.socket) -> None:
    """Binding 0.0.0.0 beside it succeeds on macOS, so the connection attempt has to find it."""
    assert not dev_ports.is_free(taken.getsockname()[1])


@pytest.mark.unit
def test_a_port_without_a_user_is_free(dev_ports: ModuleType) -> None:
    """What the other cases are measured against."""
    assert dev_ports.is_free(dev_ports.HTTP_PORT)


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "linux", reason="needs a second loopback address that no connection probes")
def test_a_listener_on_another_address_takes_the_port(dev_ports: ModuleType) -> None:
    """On Linux it keeps the wildcard from being bound, as one on a network interface does."""
    with socket.socket() as server:
        server.bind(("127.0.0.2", 0))
        server.listen()
        assert not dev_ports.is_free(server.getsockname()[1])


@pytest.mark.unit
def test_an_ipv6_loopback_listener_makes_a_port_taken(dev_ports: ModuleType) -> None:
    """Localhost may resolve to ::1, which the IPv4 bind does not see."""
    try:
        server = socket.create_server(("::1", 0), family=socket.AF_INET6)
    except OSError:
        pytest.skip("no IPv6 loopback")
    with server:
        assert not dev_ports.is_free(server.getsockname()[1])


@pytest.mark.unit
def test_a_taken_default_port_moves_on_and_returns_once_free(
    dev_ports: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, taken: socket.socket
) -> None:
    """The next free port is written into the store, and the default comes back with the next start."""
    busy = taken.getsockname()[1]
    monkeypatch.setattr(dev_ports, "HTTP_PORT", busy)
    config = _config(tmp_path, busy)

    port = dev_ports.http_port(config, fixed=False)

    assert port > busy
    assert _data(config)["stable"] == {"server_port": port, "cors_allowed_origins": ["*"], "error": None}
    taken.close()
    assert dev_ports.http_port(config, fixed=False) == busy
    assert _data(config)["stable"]["server_port"] == busy


@pytest.mark.unit
def test_a_live_reservation_blocks_other_launchers_before_bind(
    dev_ports: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both port selectors respect cooperating launchers even before their listeners bind."""
    config = _config(tmp_path, dev_ports.HTTP_PORT)
    other_config = tmp_path / "other"
    other_config.mkdir()
    _config(other_config, dev_ports.HTTP_PORT)
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) as launcher:
        try:
            assert dev_ports.http_port(config, fixed=False, owner=launcher.pid) == dev_ports.HTTP_PORT
            debugpy = dev_ports.first_free(dev_ports.HTTP_PORT + 1)
            monkeypatch.setenv("HA_DEBUGPY_PORT", str(debugpy))
            assert dev_ports.debugpy_port(owner=launcher.pid, exclude=dev_ports.HTTP_PORT) == debugpy
            monkeypatch.delenv("HA_DEBUGPY_PORT")
            assert dev_ports.is_free(dev_ports.HTTP_PORT)
            with pytest.raises(dev_ports.PortError, match="owns this configuration"):
                dev_ports.http_port(config, fixed=False, owner=os.getpid())
            assert _data(config)["stable"]["server_port"] == dev_ports.HTTP_PORT
            with pytest.raises(dev_ports.PortError, match="reserved"):
                dev_ports.http_port(other_config, fixed=True, owner=os.getpid())
            monkeypatch.setenv("HA_PORT", str(dev_ports.HTTP_PORT))
            with pytest.raises(dev_ports.PortError, match="reserved"):
                dev_ports.http_port(other_config, fixed=False, owner=os.getpid())
            monkeypatch.delenv("HA_PORT")
            port = dev_ports.http_port(other_config, fixed=False, owner=os.getpid())
            assert port > dev_ports.HTTP_PORT and port != debugpy
        finally:
            launcher.terminate()
            launcher.wait(timeout=5)

    assert dev_ports.http_port(config, fixed=False, owner=os.getpid()) == dev_ports.HTTP_PORT


@pytest.mark.unit
def test_a_requested_port_that_is_taken_ends_the_start(
    dev_ports: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, taken: socket.socket
) -> None:
    """HA_PORT never moves on, and a failed start leaves the store as it was."""
    config = _config(tmp_path, dev_ports.HTTP_PORT)
    monkeypatch.setenv("HA_PORT", str(taken.getsockname()[1]))

    with pytest.raises(dev_ports.PortError, match="in use"):
        dev_ports.http_port(config, fixed=False)

    assert _data(config)["stable"]["server_port"] == dev_ports.HTTP_PORT


@pytest.mark.unit
def test_a_fixed_default_port_that_is_taken_ends_the_start(
    dev_ports: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, taken: socket.socket
) -> None:
    """A dev container forwards one port, so another one would be unreachable from the host."""
    monkeypatch.setattr(dev_ports, "HTTP_PORT", taken.getsockname()[1])

    with pytest.raises(dev_ports.PortError, match="forwards only"):
        dev_ports.http_port(_config(tmp_path, taken.getsockname()[1]), fixed=True)


@pytest.mark.unit
@pytest.mark.parametrize("marker_fault", [None, "malformed", "unreadable"])
def test_a_port_set_in_the_network_settings_is_never_replaced(
    dev_ports: ModuleType,
    tmp_path: Path,
    taken: socket.socket,
    monkeypatch: pytest.MonkeyPatch,
    marker_fault: str | None,
) -> None:
    """A taken port or unreadable preference marker must leave the existing storage alone."""
    config = _config(tmp_path, taken.getsockname()[1])
    store = config / ".storage" / "http"
    existing_store = store.read_bytes()
    marker = store.with_name(dev_ports.MARKER)
    if marker_fault is not None:
        marker.write_text("{" if marker_fault == "malformed" else "{}", encoding="utf-8")
        existing_marker = marker.read_bytes()
        monkeypatch.setenv("HA_PORT", str(dev_ports.HTTP_PORT))
        if marker_fault == "unreadable":
            read_text = Path.read_text

            def fail_marker(path: Path, *args, **kwargs) -> str:
                if path == marker:
                    raise PermissionError("marker unavailable")
                return read_text(path, *args, **kwargs)

            monkeypatch.setattr(Path, "read_text", fail_marker)
        with pytest.raises(dev_ports.PortError, match="marker"):
            dev_ports.http_port(config, fixed=False)
        assert marker.read_bytes() == existing_marker
    else:
        with pytest.raises(dev_ports.PortError, match="Network"):
            dev_ports.http_port(config, fixed=False)
    assert store.read_bytes() == existing_store


@pytest.mark.unit
@pytest.mark.parametrize("failed_write", [None, "dev_http_port", "http"])
def test_the_port_from_the_network_settings_comes_back_after_ha_port(
    dev_ports: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_write: str | None
) -> None:
    """HA_PORT holds for its run only, although it has to be written into the store."""
    own = dev_ports.first_free(dev_ports.HTTP_PORT + 1)
    other = dev_ports.first_free(own + 1)
    config = _config(tmp_path, own)
    monkeypatch.setenv("HA_PORT", str(other))
    assert dev_ports.http_port(config, fixed=False) == other
    assert _data(config)["stable"]["server_port"] == other

    if failed_write is not None:
        another = dev_ports.first_free(other + 1)
        write_json = dev_ports.write_json

        def fail_write(path: Path, content: dict) -> None:
            if path.name == failed_write:
                raise OSError("interrupted write")
            write_json(path, content)

        with monkeypatch.context() as interrupted:
            interrupted.setenv("HA_PORT", str(another))
            interrupted.setattr(dev_ports, "write_json", fail_write)
            with pytest.raises(OSError, match="interrupted write"):
                dev_ports.http_port(config, fixed=False)
        assert _data(config)["stable"]["server_port"] == other

    monkeypatch.delenv("HA_PORT")

    assert dev_ports.http_port(config, fixed=False) == own
    assert _data(config)["stable"]["server_port"] == own


@pytest.mark.unit
@pytest.mark.parametrize(
    ("outcome", "same_timestamp"), [("failed", False), ("promoted", False), ("failed", True), ("promoted", True)]
)
def test_a_pending_config_gets_the_port_too(
    dev_ports: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str, *, same_timestamp: bool
) -> None:
    """A temporary port serves both slots and preserves the preference of whichever HA retains."""
    stable_port = dev_ports.HTTP_PORT
    pending_port = dev_ports.first_free(stable_port + 1)
    config = _config(tmp_path, stable_port, pending=pending_port)
    data = _data(config)
    data["stable"]["created_at"] = "2026-12-01T12:00:00+00:00"
    data["pending"]["created_at"] = data["stable"]["created_at"] if same_timestamp else "2026-12-01T13:00:00+00:00"
    store = config / ".storage" / "http"
    store.write_text(json.dumps({"version": 3, "data": data}), encoding="utf-8")
    asked = dev_ports.first_free(pending_port + 1)
    monkeypatch.setenv("HA_PORT", str(asked))

    assert dev_ports.http_port(config, fixed=False) == asked

    data = _data(config)
    assert [data[slot]["server_port"] for slot in ("stable", "pending")] == [asked, asked]
    if outcome == "promoted":
        data["stable"] = data["pending"]
        data["pending"] = None
    else:
        data["pending"]["error"] = "not_promoted"
    store.write_text(json.dumps({"version": 3, "data": data}), encoding="utf-8")
    monkeypatch.delenv("HA_PORT")

    expected = pending_port if outcome == "promoted" else stable_port
    assert dev_ports.http_port(config, fixed=False) == expected
    assert _data(config)["stable"]["server_port"] == expected


@pytest.mark.unit
def test_the_store_of_a_running_instance_is_left_alone(dev_ports: ModuleType, tmp_path: Path) -> None:
    """Whoever holds the run lock would overwrite the store with what it has in memory."""
    config = _config(tmp_path, dev_ports.HTTP_PORT)

    with (config / ".ha_run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(dev_ports.PortError, match="already running"):
            dev_ports.http_port(config, fixed=False)


@pytest.mark.unit
def test_debugpy_moves_on_unless_a_port_is_asked_for(
    dev_ports: ModuleType, monkeypatch: pytest.MonkeyPatch, taken: socket.socket
) -> None:
    """The same rule as for the HTTP port."""
    busy = taken.getsockname()[1]
    monkeypatch.setattr(dev_ports, "DEBUGPY_PORT", busy)
    assert dev_ports.debugpy_port() > busy

    monkeypatch.setenv("HA_DEBUGPY_PORT", str(busy))

    with pytest.raises(dev_ports.PortError, match="in use"):
        dev_ports.debugpy_port()

    monkeypatch.delenv("HA_DEBUGPY_PORT")
    selected_http = dev_ports.first_free(busy + 1)
    monkeypatch.setattr(dev_ports, "DEBUGPY_PORT", selected_http)
    assert dev_ports.debugpy_port(exclude=selected_http) > selected_http

    monkeypatch.setenv("HA_DEBUGPY_PORT", str(selected_http))
    with pytest.raises(dev_ports.PortError, match="distinct ports"):
        dev_ports.debugpy_port(exclude=selected_http)


@pytest.mark.unit
def test_script_ha_takes_ha_url_then_the_recorded_port_then_8123(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the seeded token may use the recorded port; explicit tokens need an explicit URL."""
    monkeypatch.syspath_prepend(str(LIB))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("HA_URL", raising=False)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    client = importlib.import_module("ha_cli.client")
    assert client.default_url() == "http://127.0.0.1:8123"

    (tmp_path / ".local").mkdir()
    (tmp_path / ".local" / "ha-develop.json").write_text('{"port": 8125}\n', encoding="utf-8")
    assert client.default_url() == "http://127.0.0.1:8125"

    monkeypatch.setenv("HA_TOKEN", "explicit-example")
    assert client.default_url() is None
    cli = importlib.import_module("ha_cli.__main__")
    assert cli.main(["status"]) == client.EXIT_ERROR
    assert "HA_URL or use --url" in capsys.readouterr().err
    assert (
        cli.build_parser("example").parse_args(["--url", "http://localhost:8126", "status"]).url
        == "http://localhost:8126"
    )

    monkeypatch.setenv("HA_URL", "http://homeassistant.test:8123")
    assert client.default_url() == "http://homeassistant.test:8123"


CODESPACE = {
    "CODESPACES": "true",
    "CODESPACE_NAME": "fuzzy-space",
    "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "app.github.dev",
}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("env", "url", "hint"),
    [
        ({}, "http://localhost:8124", ""),
        ({"REMOTE_CONTAINERS": "true"}, "http://localhost:8124", "Ports view"),
        (CODESPACE, "https://fuzzy-space-8124.app.github.dev", "Ports view"),
        ({"SSH_CONNECTION": "192.0.2.1 50000 192.0.2.2 22"}, "http://localhost:8124", "forwarded"),
    ],
)
def test_the_ui_address_fits_where_home_assistant_runs(
    system_path: str, env: dict[str, str], url: str, hint: str
) -> None:
    """script/develop and the dev container's greeting name an address a browser can open, never an IP address."""
    result = subprocess.run(
        ["bash", "-c", f'source "{LIB / "output.sh"}"; ha_ui_url 8124; echo; ha_ui_hint 8124'],
        env={"PATH": system_path, **env},
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [*result.stdout.split("\n"), ""]

    assert lines[0] == url
    assert hint in lines[1] if hint else lines[1] == ""
    assert "192.0.2" not in result.stdout


@pytest.mark.unit
def test_a_rejected_token_without_a_local_instance_names_the_other_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rotating the token would be the wrong advice when another checkout's instance answered."""
    monkeypatch.syspath_prepend(str(LIB))
    client = importlib.import_module("ha_cli.client")
    instance = importlib.import_module("ha_cli.instance")
    monkeypatch.setattr(instance, "LOCK_FILE", tmp_path / ".ha_run.lock")

    assert "not running" in str(client.rejected_token("http://127.0.0.1:8123", seeded_token=True))

    with (tmp_path / ".ha_run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert "--rotate" in str(client.rejected_token("http://127.0.0.1:8123", seeded_token=True))


@pytest.mark.unit
def test_a_remote_instance_is_not_answered_with_starting_the_local_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """With HA_URL pointing elsewhere, script/develop fixes neither a refused connection nor a rejected token."""
    monkeypatch.syspath_prepend(str(LIB))
    client = importlib.import_module("ha_cli.client")
    url = "http://homeassistant.test:8123"

    assert "script/develop" not in str(client.unreachable(url))
    assert "HA_TOKEN" in str(client.rejected_token(url, seeded_token=False))
    assert "script/develop" not in str(client.rejected_token(url, seeded_token=False))
    assert "script/develop" in str(client.unreachable("http://127.0.0.1:8124"))
