#!/usr/bin/env python3
"""Update pinned release version/hash values in a Nix file.

Usage:
  update-pins.py <project> <nix_file>
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_LOOKBACK = 20
HTTP_TIMEOUT_SECONDS = 30
DOWNLOAD_TIMEOUT_SECONDS = 60
DOWNLOAD_CHUNK_BYTES = 1024 * 1024
SRI_SHA256_PATTERN = re.compile(r"sha256-[0-9A-Za-z+/]{43}=")
PLACEHOLDER_SRI_HASH = "sha256-" + ("A" * 43) + "="


@dataclass(frozen=True)
class AssetSpec:
    asset_name: str
    url_key: str = "url"
    hash_key: str = "hash"


@dataclass(frozen=True)
class SourceSpec:
    hash_var: str


@dataclass(frozen=True)
class ProjectConfig:
    repo: str
    tag_regex: str
    version_var: str
    assets: dict[str, tuple[AssetSpec, ...]]
    source: SourceSpec | None = None


@dataclass(frozen=True)
class ManifestAssetSpec:
    manifest_url: str
    platform_dir: str
    asset_name: str
    url_key: str = "url"
    hash_key: str = "hash"


@dataclass(frozen=True)
class ElectronManifestProjectConfig:
    base_url: str
    version_var: str
    build_id_var: str
    assets: dict[str, ManifestAssetSpec]


PROJECTS: dict[str, ProjectConfig | ElectronManifestProjectConfig] = {
    # Updater manifest host is defined in the bundled resources/app-update.yml.
    "antigravity": ElectronManifestProjectConfig(
        base_url="https://storage.googleapis.com/antigravity-public/antigravity-hub",
        version_var="antigravityVersion",
        build_id_var="antigravityBuildId",
        assets={
            "x86_64-linux": ManifestAssetSpec(
                manifest_url=(
                    "https://antigravity-hub-auto-updater-974169037036."
                    "us-central1.run.app/manifest/latest-x64-linux.yml"
                ),
                platform_dir="linux-x64",
                asset_name="Antigravity.tar.gz",
            ),
            "aarch64-darwin": ManifestAssetSpec(
                manifest_url=(
                    "https://antigravity-hub-auto-updater-974169037036."
                    "us-central1.run.app/manifest/latest-arm64-mac.yml"
                ),
                platform_dir="darwin-arm",
                asset_name="Antigravity.zip",
            ),
        },
    ),
    "codex": ProjectConfig(
        repo="openai/codex",
        tag_regex=r"^rust-v(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$",
        version_var="codexVersion",
        assets={
            "x86_64-linux": (
                AssetSpec(
                    asset_name="codex-package-x86_64-unknown-linux-musl.tar.gz",
                ),
            ),
            "aarch64-darwin": (
                AssetSpec(
                    asset_name="codex-package-aarch64-apple-darwin.tar.gz",
                ),
            ),
        },
    ),
    "nvm": ProjectConfig(
        repo="nvm-sh/nvm",
        tag_regex=r"^v(\d+\.\d+\.\d+)$",
        version_var="nvmVersion",
        assets={},
        source=SourceSpec(hash_var="nvmHash"),
    ),
}


def default_headers() -> dict[str, str]:
    return {
        "User-Agent": "release-pin-updater",
    }


def github_headers() -> dict[str, str]:
    headers = {
        **default_headers(),
        "Accept": "application/vnd.github+json",
    }
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def read_json(url: str) -> Any:
    request = urllib.request.Request(url, headers=github_headers())
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
        return json.load(response)


def read_text(url: str) -> str:
    request = urllib.request.Request(url, headers=default_headers())
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
        return response.read().decode("utf-8")


def parse_electron_manifest(
    manifest_text: str,
    base_url: str,
    platform_dir: str,
) -> tuple[str, str]:
    version_match = re.search(
        r"^version:\s*['\"]?([0-9]+(?:\.[0-9]+)+)['\"]?\s*$",
        manifest_text,
        re.MULTILINE,
    )
    if not version_match:
        raise RuntimeError("Could not parse version from Electron update manifest.")
    version = version_match.group(1)

    build_id_pattern = re.compile(
        rf"{re.escape(base_url)}/{re.escape(version)}-(\d+)/{re.escape(platform_dir)}/"
    )
    build_ids = set(build_id_pattern.findall(manifest_text))
    if not build_ids:
        raise RuntimeError(
            f"Could not parse build ID for version '{version}' ({platform_dir}) from manifest."
        )
    if len(build_ids) != 1:
        raise RuntimeError(
            f"Inconsistent build IDs in manifest for version '{version}': {sorted(build_ids)}"
        )
    return version, next(iter(build_ids))


def fetch_url_sha256_sri(url: str) -> str:
    request = urllib.request.Request(url, headers=default_headers())
    digest = hashlib.sha256()
    bytes_read = 0
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        content_length_header = response.headers.get("Content-Length")
        expected_length = (
            int(content_length_header)
            if content_length_header and content_length_header.isdigit()
            else None
        )
        while True:
            chunk = response.read(DOWNLOAD_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
            bytes_read += len(chunk)

    if expected_length is not None and bytes_read != expected_length:
        raise RuntimeError(
            f"Truncated download for '{url}': expected {expected_length} bytes, got {bytes_read}."
        )
    if bytes_read == 0:
        raise RuntimeError(f"Empty response while downloading '{url}'.")
    return sha256_hex_to_sri(digest.hexdigest())


def parse_repo(repo: str) -> tuple[str, str]:
    if "/" not in repo:
        raise ValueError(f"Invalid --repo '{repo}'. Expected format 'owner/name'.")
    owner, name = repo.split("/", 1)
    if not owner or not name:
        raise ValueError(f"Invalid --repo '{repo}'. Expected format 'owner/name'.")
    return owner, name


def parse_numeric_version(version_text: str) -> tuple[int, ...]:
    core, _, _ = version_text.partition("-")
    try:
        return tuple(int(part) for part in core.split("."))
    except ValueError as exc:
        raise ValueError(
            f"Tag version '{version_text}' is not numeric dotted form."
        ) from exc


def parse_prerelease_identifiers(
    version_text: str,
) -> tuple[tuple[int, int | str], ...]:
    _, sep, prerelease = version_text.partition("-")
    if not sep:
        return ()
    identifiers: list[tuple[int, int | str]] = []
    for identifier in prerelease.split("."):
        if identifier.isdigit():
            identifiers.append((0, int(identifier)))
        else:
            identifiers.append((1, identifier))
    return tuple(identifiers)


def latest_release(
    releases: list[dict[str, Any]],
    tag_pattern: re.Pattern[str],
    include_prerelease: bool,
) -> tuple[str, str, dict[str, Any]]:
    candidates: list[
        tuple[
            tuple[int, ...],
            int,
            tuple[tuple[int, int | str], ...],
            str,
            str,
            dict[str, Any],
        ]
    ] = []
    for release in releases:
        if release.get("draft"):
            continue
        if release.get("prerelease") and not include_prerelease:
            continue

        tag = release.get("tag_name", "")
        match = tag_pattern.match(tag)
        if not match:
            continue

        version_text = match.group(1) if match.groups() else match.group(0)
        try:
            numeric = parse_numeric_version(version_text)
        except ValueError:
            continue
        prerelease_identifiers = parse_prerelease_identifiers(version_text)
        # Stable releases sort above prereleases for the same numeric core.
        stable_rank = 1 if not prerelease_identifiers else 0
        candidates.append(
            (
                numeric,
                stable_rank,
                prerelease_identifiers,
                version_text,
                tag,
                release,
            )
        )

    if not candidates:
        release_type = "stable/prerelease" if include_prerelease else "stable"
        raise RuntimeError(
            f"No matching {release_type} releases found for the provided --tag-regex."
        )

    _, _, _, version, tag, release = max(
        candidates, key=lambda item: (item[0], item[1], item[2])
    )
    return version, tag, release


def sha256_hex_to_sri(hex_digest: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{64}", hex_digest):
        raise RuntimeError(f"Invalid sha256 hex digest: {hex_digest}")
    return "sha256-" + base64.b64encode(bytes.fromhex(hex_digest)).decode("ascii")


def release_digest_to_sri(asset_name: str, digest: str) -> str:
    if not digest:
        raise RuntimeError(
            f"Missing digest for asset '{asset_name}'. "
            "GitHub release did not provide a digest value."
        )

    if digest.startswith("sha256:"):
        return sha256_hex_to_sri(digest.split(":", 1)[1])
    if digest.startswith("sha256-"):
        return digest

    raise RuntimeError(
        f"Unsupported digest format for asset '{asset_name}': {digest}. "
        "Expected 'sha256:<hex>' or 'sha256-<base64>'."
    )


def prefetch_source_hash(url: str) -> str:
    try:
        result = subprocess.run(
            ["nix", "store", "prefetch-file", "--json", "--unpack", url],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("Could not prefetch source: 'nix' was not found.") from exc
    except subprocess.CalledProcessError as exc:
        details = exc.stderr.strip()
        suffix = f": {details}" if details else "."
        raise RuntimeError(f"Could not prefetch source{suffix}") from exc

    try:
        result_json = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Nix returned invalid JSON while prefetching source.") from exc

    if not isinstance(result_json, dict):
        raise RuntimeError("Nix returned an unexpected prefetch result.")
    source_hash = result_json.get("hash")
    if not isinstance(source_hash, str) or not re.fullmatch(
        r"sha256-[0-9A-Za-z+/]+={0,2}", source_hash
    ):
        raise RuntimeError("Nix prefetch result did not contain a valid SRI hash.")
    return source_hash


def read_string_assignment(text: str, variable: str) -> str | None:
    pattern = re.compile(rf'(?<![A-Za-z0-9_-]){re.escape(variable)}\s*=\s*"([^"]+)"\s*;')
    match = pattern.search(text)
    return match.group(1) if match else None


def read_stanza_assignment(text: str, entry_key: str, key: str) -> str | None:
    stanza_pattern = re.compile(
        rf"({re.escape(entry_key)}\s*=\s*\{{)([\s\S]*?)(\n\s*\}};)"
    )
    stanza_match = stanza_pattern.search(text)
    if not stanza_match:
        return None
    key_pattern = re.compile(rf'(?<![A-Za-z0-9_-]){re.escape(key)}\s*=\s*"([^"]*)"\s*;')
    key_match = key_pattern.search(stanza_match.group(2))
    return key_match.group(1) if key_match else None


def replace_string_assignment(text: str, variable: str, new_value: str) -> str:
    pattern = re.compile(
        rf'((?<![A-Za-z0-9_-]){re.escape(variable)}\s*=\s*")[^"]+(";)'
    )
    updated, count = pattern.subn(
        lambda match: f"{match.group(1)}{new_value}{match.group(2)}", text, count=1
    )
    if count != 1:
        raise RuntimeError(f"Could not locate string assignment for '{variable}'.")
    return updated


def replace_assignment(
    block_text: str,
    key: str,
    new_value: str,
    entry_key: str,
) -> str:
    pattern = re.compile(rf'((?<![A-Za-z0-9_-]){re.escape(key)}\s*=\s*")[^"]*(";)')
    updated, count = pattern.subn(
        lambda match: f"{match.group(1)}{new_value}{match.group(2)}",
        block_text,
        count=1,
    )
    if count != 1:
        raise RuntimeError(f"Could not locate key '{key}' inside stanza '{entry_key}'.")
    return updated


def update_asset_stanza(
    text: str,
    entry_key: str,
    asset_spec: AssetSpec | ManifestAssetSpec,
    new_url: str,
    new_hash: str,
) -> str:
    pattern = re.compile(rf"({re.escape(entry_key)}\s*=\s*\{{)([\s\S]*?)(\n\s*\}};)")
    match = pattern.search(text)
    if not match:
        raise RuntimeError(f"Could not locate stanza for entry_key='{entry_key}'.")

    block_body = match.group(2)
    block_body = replace_assignment(block_body, asset_spec.url_key, new_url, entry_key)
    block_body = replace_assignment(
        block_body, asset_spec.hash_key, new_hash, entry_key
    )
    return text[: match.start(2)] + block_body + text[match.end(2) :]


def write_updated_file(
    file_path: Path,
    original: str,
    updated: str,
    dry_run: bool,
) -> None:
    if dry_run and updated != original:
        print(f"[dry-run] Would update {file_path}")
    elif dry_run:
        print(f"[dry-run] No changes needed in {file_path}")
    elif updated != original:
        file_path.write_text(updated, encoding="utf-8")
        print(f"Updated {file_path}")
    else:
        print(f"No changes needed in {file_path}")


def build_tag_expression(tag: str, version: str, version_var: str) -> str:
    if version not in tag:
        raise RuntimeError(f"Version '{version}' not found in release tag '{tag}'.")
    return tag.replace(version, f"${{{version_var}}}", 1)


def update_file(
    file_path: Path,
    project_config: ProjectConfig,
    version_value: str,
    tag: str,
    repo: str,
    hashes: dict[tuple[str, str], str],
    source_hash: str | None,
    dry_run: bool,
) -> None:
    original = file_path.read_text(encoding="utf-8")
    updated = replace_string_assignment(
        original, project_config.version_var, version_value
    )
    if project_config.source is not None:
        if source_hash is None:
            raise RuntimeError(
                f"Missing prefetched source hash for '{project_config.repo}'."
            )
        updated = replace_string_assignment(
            updated, project_config.source.hash_var, source_hash
        )
    tag_expression = build_tag_expression(
        tag, version_value, project_config.version_var
    )
    for entry_key, specs in project_config.assets.items():
        for spec in specs:
            new_hash = hashes[(entry_key, spec.asset_name)]
            new_url = (
                f"https://github.com/{repo}/releases/download/"
                f"{tag_expression}/{spec.asset_name}"
            )
            updated = update_asset_stanza(
                updated,
                entry_key=entry_key,
                asset_spec=spec,
                new_url=new_url,
                new_hash=new_hash,
            )

    write_updated_file(file_path, original, updated, dry_run)


def manifest_url_expression(
    project_config: ElectronManifestProjectConfig,
    spec: ManifestAssetSpec,
) -> str:
    return (
        f"{project_config.base_url}/"
        f"${{{project_config.version_var}}}-${{{project_config.build_id_var}}}/"
        f"{spec.platform_dir}/{spec.asset_name}"
    )


def manifest_file_matches_release(
    original: str,
    project_config: ElectronManifestProjectConfig,
    version_value: str,
    build_id_value: str,
) -> bool:
    if read_string_assignment(original, project_config.version_var) != version_value:
        return False
    if read_string_assignment(original, project_config.build_id_var) != build_id_value:
        return False
    for entry_key, spec in project_config.assets.items():
        current_url = read_stanza_assignment(original, entry_key, spec.url_key)
        current_hash = read_stanza_assignment(original, entry_key, spec.hash_key)
        if current_url != manifest_url_expression(project_config, spec):
            return False
        if (
            current_hash is None
            or current_hash == PLACEHOLDER_SRI_HASH
            or not SRI_SHA256_PATTERN.fullmatch(current_hash)
        ):
            return False
    return True


def update_manifest_file(
    file_path: Path,
    project_config: ElectronManifestProjectConfig,
    version_value: str,
    build_id_value: str,
    hashes: dict[str, str],
    dry_run: bool,
) -> None:
    original = file_path.read_text(encoding="utf-8")
    updated = replace_string_assignment(
        original, project_config.version_var, version_value
    )
    updated = replace_string_assignment(
        updated, project_config.build_id_var, build_id_value
    )
    for entry_key, spec in project_config.assets.items():
        new_url = manifest_url_expression(project_config, spec)
        updated = update_asset_stanza(
            updated,
            entry_key=entry_key,
            asset_spec=spec,
            new_url=new_url,
            new_hash=hashes[entry_key],
        )

    write_updated_file(file_path, original, updated, dry_run)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Update pinned version/hash values for a configured project."
    )
    parser.add_argument(
        "project",
        help=f"Project key ({', '.join(sorted(PROJECTS.keys()))})",
    )
    parser.add_argument(
        "file",
        type=Path,
        help="Target Nix file to update.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print updates without writing files.",
    )
    parser.add_argument(
        "--pre-release",
        action="store_true",
        help="Allow prerelease versions when selecting the latest release.",
    )
    return parser.parse_args()


def run_manifest_project(
    project_config: ElectronManifestProjectConfig,
    file_path: Path,
    dry_run: bool,
    include_prerelease: bool,
) -> int:
    if include_prerelease:
        print(
            "--pre-release is not supported for manifest-based projects.",
            file=sys.stderr,
        )
        return 1

    try:
        original_text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    resolved_release: tuple[str, str] | None = None
    for entry_key, spec in project_config.assets.items():
        print(f"Reading manifest for {entry_key} ...")
        try:
            manifest_text = read_text(spec.manifest_url)
            release_id = parse_electron_manifest(
                manifest_text,
                base_url=project_config.base_url,
                platform_dir=spec.platform_dir,
            )
        except (
            OSError,
            urllib.error.URLError,
            http.client.HTTPException,
            ValueError,
            RuntimeError,
        ) as exc:
            print(str(exc), file=sys.stderr)
            return 1

        if resolved_release is None:
            resolved_release = release_id
        elif release_id != resolved_release:
            print(
                f"Manifest release mismatch for {entry_key}: "
                f"{release_id[0]}-{release_id[1]} != "
                f"{resolved_release[0]}-{resolved_release[1]}",
                file=sys.stderr,
            )
            return 1

    if resolved_release is None:
        print("No assets configured for manifest-based project.", file=sys.stderr)
        return 1

    version, build_id = resolved_release
    print(f"Latest release: {version}-{build_id}")

    if manifest_file_matches_release(original_text, project_config, version, build_id):
        write_updated_file(file_path, original_text, original_text, dry_run)
        return 0

    hashes: dict[str, str] = {}
    for entry_key, spec in project_config.assets.items():
        asset_url = (
            f"{project_config.base_url}/{version}-{build_id}/"
            f"{spec.platform_dir}/{spec.asset_name}"
        )
        print(f"Hashing {entry_key} {spec.asset_name} ...")
        try:
            hashes[entry_key] = fetch_url_sha256_sri(asset_url)
        except (
            OSError,
            urllib.error.URLError,
            http.client.HTTPException,
            RuntimeError,
        ) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"  {entry_key} {spec.asset_name}: {hashes[entry_key]}")

    try:
        update_manifest_file(
            file_path=file_path,
            project_config=project_config,
            version_value=version,
            build_id_value=build_id,
            hashes=hashes,
            dry_run=dry_run,
        )
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    return 0


def run_github_project(
    project_config: ProjectConfig,
    file_path: Path,
    dry_run: bool,
    include_prerelease: bool,
) -> int:
    try:
        owner, repo_name = parse_repo(project_config.repo)
        tag_pattern = re.compile(project_config.tag_regex)
    except (ValueError, re.error) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    releases_url = f"https://api.github.com/repos/{owner}/{repo_name}/releases?per_page={DEFAULT_LOOKBACK}"
    try:
        releases = read_json(releases_url)
    except (
        OSError,
        urllib.error.URLError,
        http.client.HTTPException,
        json.JSONDecodeError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if not isinstance(releases, list):
        print("Unexpected GitHub API response for releases.", file=sys.stderr)
        return 1

    try:
        version, tag, release = latest_release(
            releases,
            tag_pattern,
            include_prerelease=include_prerelease,
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    assets = {
        asset["name"]: asset for asset in release.get("assets", []) if "name" in asset
    }

    print(f"Latest release: {tag}")
    hashes: dict[tuple[str, str], str] = {}
    for entry_key, specs in project_config.assets.items():
        for spec in specs:
            asset = assets.get(spec.asset_name)
            if not asset:
                print(
                    f"Missing asset '{spec.asset_name}' "
                    f"in release '{release.get('tag_name')}'.",
                    file=sys.stderr,
                )
                return 1
            print(f"Reading digest for {spec.asset_name} ...")
            try:
                hashes[(entry_key, spec.asset_name)] = release_digest_to_sri(
                    spec.asset_name, str(asset.get("digest", ""))
                )
            except RuntimeError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(
                f"  {entry_key} {spec.asset_name}: "
                f"{hashes[(entry_key, spec.asset_name)]}"
            )

    source_hash = None
    if project_config.source is not None:
        source_url = (
            f"https://github.com/{project_config.repo}/archive/refs/tags/{tag}.tar.gz"
        )
        print(f"Prefetching source archive for {tag} ...")
        try:
            source_hash = prefetch_source_hash(source_url)
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"  source: {source_hash}")

    try:
        update_file(
            file_path=file_path,
            project_config=project_config,
            version_value=version,
            tag=tag,
            repo=project_config.repo,
            hashes=hashes,
            source_hash=source_hash,
            dry_run=dry_run,
        )
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    return 0


def main() -> int:
    args = parse_args()

    project_config = PROJECTS.get(args.project)
    if project_config is None:
        known_projects = ", ".join(sorted(PROJECTS.keys()))
        print(
            f"Unknown project '{args.project}'. Known projects: {known_projects}",
            file=sys.stderr,
        )
        return 1

    if not args.file.is_file():
        print(f"File not found: {args.file}", file=sys.stderr)
        return 1

    if isinstance(project_config, ElectronManifestProjectConfig):
        return run_manifest_project(
            project_config=project_config,
            file_path=args.file,
            dry_run=args.dry_run,
            include_prerelease=args.pre_release,
        )

    return run_github_project(
        project_config=project_config,
        file_path=args.file,
        dry_run=args.dry_run,
        include_prerelease=args.pre_release,
    )


if __name__ == "__main__":
    raise SystemExit(main())
