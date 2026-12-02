#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

GRANT_LIST_PATHS = frozenset(
    {
        ("userSettings", "globalPermissionGrants", "allow"),
        ("userSettings", "globalPermissionGrants", "ask"),
        ("userSettings", "globalPermissionGrants", "deny"),
    }
)
CONFIG_FILE_MODE = 0o600


def read_json_object(path: Path, label: str) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as source:
        data = json.load(source)
    if not isinstance(data, dict):
        raise ValueError(f"{label} must be a JSON object")
    return data


def require_str_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{label} must be a list of strings")
    return list(value)


def merge_grant_lists(declared: list[str], existing: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for entry in [*declared, *existing]:
        if entry in seen:
            continue
        seen.add(entry)
        merged.append(entry)
    return merged


def merge_dicts(
    declared: dict[str, Any],
    existing: dict[str, Any],
    path: tuple[str, ...] = (),
) -> dict[str, Any]:
    merged = dict(existing)
    for key, value in declared.items():
        child_path = (*path, key)
        label = ".".join(child_path)
        existing_value = existing.get(key)

        if child_path in GRANT_LIST_PATHS:
            declared_entries = require_str_list(value, f"declared {label}")
            existing_entries = (
                []
                if existing_value is None
                else require_str_list(existing_value, f"existing {label}")
            )
            merged[key] = merge_grant_lists(declared_entries, existing_entries)
        elif isinstance(value, dict):
            if existing_value is None:
                existing_nested: dict[str, Any] = {}
            elif isinstance(existing_value, dict):
                existing_nested = existing_value
            else:
                raise ValueError(f"existing {label} must be a JSON object")
            merged[key] = merge_dicts(value, existing_nested, child_path)
        else:
            merged[key] = value
    return merged


def write_config(destination: Path, contents: bytes) -> None:
    try:
        st = destination.lstat()
    except FileNotFoundError:
        st = None

    if (
        st is not None
        and stat.S_ISREG(st.st_mode)
        and stat.S_IMODE(st.st_mode) == CONFIG_FILE_MODE
        and destination.read_bytes() == contents
    ):
        return

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.NamedTemporaryFile(
        mode="wb", prefix=".config.json.", dir=destination.parent, delete=False
    )
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(contents)
            temporary.flush()
            os.fsync(temporary.fileno())
            os.fchmod(temporary.fileno(), CONFIG_FILE_MODE)
        temporary_path.replace(destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def sync_config(generated: Path, destination: Path) -> None:
    declared = read_json_object(generated, "generated Antigravity config")
    try:
        existing = read_json_object(destination, "existing Antigravity config")
    except FileNotFoundError:
        existing = {}

    merged = merge_dicts(declared, existing)
    rendered = (
        json.dumps(
            merged,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    )
    write_config(destination, rendered.encode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("generated", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        sync_config(args.generated, args.destination)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        parser.exit(1, f"Unable to sync Antigravity configuration: {error}\n")


if __name__ == "__main__":
    main()
