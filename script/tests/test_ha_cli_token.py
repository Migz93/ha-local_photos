"""Tests for which targets script/ha sends the seeded development token to."""

import importlib
from pathlib import Path
from types import ModuleType

import pytest

LIB = Path(__file__).parents[1] / ".lib"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    """ha_cli.client with a made-up token file and no HA_TOKEN."""
    monkeypatch.syspath_prepend(str(LIB))
    module = importlib.import_module("ha_cli.client")
    token_file = tmp_path / "dev_access_token"
    token_file.write_text("seeded\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "TOKEN_FILE", token_file)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    return module


@pytest.mark.unit
@pytest.mark.parametrize(
    ("url", "linked"),
    [
        ("http://127.0.0.1:8123", False),
        ("http://localhost:8124", False),
        ("http://LocalHost:8123", False),
        ("http://[::1]:8123", False),
        ("http://127.0.0.1:8123", True),
    ],
)
def test_a_loopback_target_requires_a_checkout_owned_seeded_token(client: ModuleType, url: str, linked: bool) -> None:
    """Only an unlinked token in the checkout can be read implicitly."""
    if linked:
        original = client.TOKEN_FILE.with_name("separate-token")
        client.TOKEN_FILE.rename(original)
        client.TOKEN_FILE.symlink_to(original)
        with pytest.raises(client.HaError, match="checkout-owned"):
            client.read_token(url)
    else:
        assert client.read_token(url) == ("seeded", True)


@pytest.mark.unit
@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.1.10:8123",
        "https://name-8123.app.github.dev",
        "http://localhost.example.com:8123",
        "http://127.0.0.1@example.com:8123",
        "http://example.com/127.0.0.1",
        "localhost:8123",
    ],
)
def test_any_other_target_does_not_get_it(client: ModuleType, url: str) -> None:
    """The development token never leaves this machine."""
    with pytest.raises(client.HaError, match="HA_TOKEN") as err:
        client.read_token(url)

    assert err.value.code == client.EXIT_AUTH


@pytest.mark.unit
def test_ha_token_is_used_for_a_remote_target(client: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """A token the developer names goes wherever they point."""
    monkeypatch.setenv("HA_TOKEN", " named ")

    assert client.read_token("http://192.168.1.10:8123") == ("named", False)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ha_url", "argv", "expected_error"),
    [
        ("http://192.0.2.1:8123", ["states"], "set HA_TOKEN"),
        ("http://sample-user:private-value@192.0.2.1:8123/hidden?token=private-value", ["states"], "set HA_TOKEN"),
        ("http://127.0.0.1:8123", ["--url", "http://192.0.2.1:8123", "states"], "set HA_TOKEN"),
        ("", ["states"], "URL is empty"),
        ("http://127.0.0.1:8123", ["--url", " ", "states"], "URL is empty"),
        ("http://localhost:badport", ["states"], "Invalid Home Assistant URL"),
    ],
)
def test_the_command_checks_the_url_it_connects_to(
    client: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    ha_url: str,
    argv: list[str],
    *,
    expected_error: str,
) -> None:
    """Validate the effective URL before sending a token."""
    monkeypatch.setenv("HA_URL", ha_url)
    cli = importlib.import_module("ha_cli.__main__")

    if expected_error == "set HA_TOKEN":
        expected_exit = client.EXIT_AUTH
    else:
        monkeypatch.setenv("HA_TOKEN", "unused-for-invalid-url")
        expected_exit = client.EXIT_ERROR
    assert cli.main(argv) == expected_exit
    stderr = capsys.readouterr().err
    assert expected_error in stderr
    assert "private-value" not in stderr


@pytest.mark.unit
@pytest.mark.parametrize("linked", [False, True])
def test_token_metadata_needs_no_token(
    client: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    linked: bool,
) -> None:
    """The token command can read local metadata without a valid URL or bearer token."""
    commands = importlib.import_module("ha_cli.commands")
    meta = tmp_path / "meta.json"
    meta.write_text('{"expires": "soon"}', encoding="utf-8")
    if linked:
        other = tmp_path / "separate-meta.json"
        meta.rename(other)
        meta.symlink_to(other)
    monkeypatch.setattr(commands, "META_FILE", meta)
    monkeypatch.setenv("HA_URL", "http://localhost:badport")
    cli = importlib.import_module("ha_cli.__main__")

    result = cli.main(["token"])
    output = capsys.readouterr()
    if linked:
        assert result == client.EXIT_ERROR
        assert "checkout-owned" in output.err
        assert output.out == ""
    else:
        assert result == client.EXIT_OK
        assert "soon" in output.out
