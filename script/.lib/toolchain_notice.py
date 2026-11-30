"""Check the fixed list of tool releases in a GitHub Actions maintenance issue."""

import json
from pathlib import Path
import re
import sys
import tomllib

from version_guard import RENOVATE_CONFIG, lower, pins as read_pins, readers, version_key

TABLE_HEADER = "| Tool | Pinned | Latest |"
ROW = re.compile(r"\| \x60([^\x60|]+)\x60(?: [^|]*)? \| ([^|]+) \| ([^|]+) \|")


def issue_targets(body: str) -> dict[str, str]:
    """Read the original targets, including from notices created before batches were introduced."""
    lines = body.splitlines()
    if TABLE_HEADER not in lines:
        raise ValueError("Missing toolchain table in the open notice")
    start = lines.index(TABLE_HEADER) + 2
    targets = {}
    for line in lines[start:]:
        if not line.strip():
            break
        row = ROW.fullmatch(line)
        if row is None:
            raise ValueError("Invalid row in the open toolchain notice")
        tool, _, version = row.groups()
        if tool in targets:
            raise ValueError("Duplicate tool in the open toolchain notice")
        targets[tool] = version.strip()
    if not targets:
        raise ValueError("No targets in the open toolchain notice")
    return targets


def mise_pin(config: dict) -> str:
    """Return the oldest configured mise release across the minimum and installation pins."""
    oldest = config.get("min_version", "")
    if not RENOVATE_CONFIG.is_file():
        return oldest

    pin_readers = readers(json.loads(RENOVATE_CONFIG.read_text(encoding="utf-8")))
    paths = [Path(".devcontainer/devcontainer.json"), *Path(".github/workflows").glob("*.y*ml")]
    for path in paths:
        if not path.is_file():
            continue
        source = path.read_text(encoding="utf-8")
        for reader in pin_readers:
            if any(pattern.search(path.as_posix()) for pattern in reader.files):
                for version, _, _ in read_pins(source, reader).get("jdx/mise", ()):
                    if not oldest or lower(version, oldest):
                        oldest = version
    return oldest


def pending_targets(body: str) -> dict[str, str]:
    """Keep targets with pins still below them. Removed tools require no upgrade."""
    config = tomllib.loads(Path("mise.toml").read_text(encoding="utf-8"))
    container = Path("mise.devcontainer.toml")
    pins = dict(config["tools"])
    if container.is_file():
        pins.update(tomllib.loads(container.read_text(encoding="utf-8")).get("tools", {}))
    if version := mise_pin(config):
        pins["mise"] = version

    pending = {}
    for tool, target in issue_targets(body).items():
        if tool not in pins:
            continue
        pin = pins[tool]
        if isinstance(pin, dict):
            pin = pin.get("version")
        if pin == target:
            continue
        if not isinstance(pin, str) or version_key(pin) is None or version_key(target) is None or lower(pin, target):
            pending[tool] = target
    return pending


if __name__ == "__main__":
    if sys.argv[1] == "--mise-pin":
        print(mise_pin(tomllib.loads(Path("mise.toml").read_text(encoding="utf-8"))))
        sys.exit(0)
    if sys.argv[1] == "--newer":
        sys.exit(0 if lower(sys.argv[2], sys.argv[3]) else 1)
    for name, target in pending_targets(Path(sys.argv[1]).read_text(encoding="utf-8")).items():
        print(f"- {name} {target}")
