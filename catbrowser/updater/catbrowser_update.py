#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Cat Browser offline-capable HTTPS manifest updater.

The updater intentionally has no dependency on the browser's disabled
application updater.  It downloads a JSON manifest and an artifact over HTTPS
only, enforces size/SHA-256 and anti-downgrade checks, and installs the
artifact atomically into an output directory.

This helper does not use a signing key or code-signing certificate.  Integrity
is checked with the manifest's SHA-256 digest and size, while authenticity of
the manifest itself relies on HTTPS (for example, GitHub Releases).  Use a
trusted HTTPS host under the release owner's control.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

PRODUCT = "Cat Browser"
MANIFEST_SCHEMA = 1
MAX_MANIFEST_BYTES = 64 * 1024
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
DEFAULT_TIMEOUT = 30.0

_VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*(?:-[0-9]+)?$")
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,199}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class UpdateError(Exception):
    """Raised for every rejected update or invalid update input."""


@dataclass(frozen=True)
class InstalledVersion:
    version: Optional[str] = None
    sequence: Optional[int] = None


@dataclass(frozen=True)
class Manifest:
    product: str
    version: str
    sequence: int
    filename: str
    url: str
    size: int
    sha256: str


def validate_https_url(url: object) -> str:
    if not isinstance(url, str) or not url:
        raise UpdateError("URL must be a non-empty string")
    if any(ch.isspace() for ch in url) or any(ord(ch) < 0x20 for ch in url):
        raise UpdateError("URL contains whitespace or control characters")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise UpdateError("refusing non-HTTPS URL")
    if not parsed.hostname:
        raise UpdateError("URL is missing a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise UpdateError("URL must not contain credentials")
    return url


def _parse_version(version: str) -> tuple[tuple[int, ...], int]:
    if not isinstance(version, str) or not _VERSION_RE.match(version):
        raise UpdateError("version must look like 162.0.2 or 162.0.2-1")
    base, sep, revision = version.partition("-")
    return tuple(int(part) for part in base.split(".")), (int(revision) if sep else 0)


def _version_is_newer(candidate: str, installed: str) -> bool:
    c_base, c_rev = _parse_version(candidate)
    i_base, i_rev = _parse_version(installed)
    width = max(len(c_base), len(i_base))
    c_padded = c_base + (0,) * (width - len(c_base))
    i_padded = i_base + (0,) * (width - len(i_base))
    return (c_padded, c_rev) > (i_padded, i_rev)


def validate_manifest(manifest_bytes: bytes) -> Manifest:
    if len(manifest_bytes) > MAX_MANIFEST_BYTES:
        raise UpdateError("manifest is too large")
    try:
        data = json.loads(manifest_bytes.decode("utf-8"))
    except Exception as exc:
        raise UpdateError("manifest is not valid UTF-8 JSON") from exc
    if not isinstance(data, dict):
        raise UpdateError("manifest must be a JSON object")
    if data.get("schema") != MANIFEST_SCHEMA:
        raise UpdateError("unsupported manifest schema")
    if data.get("product") != PRODUCT:
        raise UpdateError("manifest is for a different product")

    version = data.get("version")
    _parse_version(version)

    sequence = data.get("sequence")
    if type(sequence) is not int or sequence < 1:
        raise UpdateError("manifest sequence must be a positive integer")

    filename = data.get("filename")
    if (
        not isinstance(filename, str)
        or not _FILENAME_RE.match(filename)
        or filename in (".", "..")
        or "/" in filename
        or "\\" in filename
    ):
        raise UpdateError("manifest filename is unsafe")

    url = validate_https_url(data.get("url"))

    size = data.get("size")
    if type(size) is not int or size < 1 or size > MAX_ARTIFACT_BYTES:
        raise UpdateError("manifest size is invalid")

    sha256 = data.get("sha256")
    if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
        raise UpdateError("manifest sha256 is invalid")
    sha256 = sha256.lower()

    return Manifest(
        product=PRODUCT,
        version=version,
        sequence=sequence,
        filename=filename,
        url=url,
        size=size,
        sha256=sha256,
    )


def _read_state(path: Optional[Path]) -> Optional[InstalledVersion]:
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise UpdateError("update state file is corrupt") from exc
    if not isinstance(data, dict):
        raise UpdateError("update state file is corrupt")
    version = data.get("version")
    sequence = data.get("sequence")
    if version is not None:
        _parse_version(version)
    if sequence is not None and (type(sequence) is not int or sequence < 1):
        raise UpdateError("update state file is corrupt")
    if version is None and sequence is None:
        raise UpdateError("update state file has no installed version")
    return InstalledVersion(version=version, sequence=sequence)


def _write_state(path: Path, manifest: Manifest) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "product": PRODUCT,
            "version": manifest.version,
            "sequence": manifest.sequence,
            "filename": manifest.filename,
            "sha256": manifest.sha256,
        },
        sort_keys=True,
        indent=2,
    ).encode("utf-8") + b"\n"
    fd, temp_name = tempfile.mkstemp(prefix=".catbrowser-state-", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def _enforce_not_downgrade(
    manifest: Manifest,
    baseline_state: Optional[InstalledVersion],
    current_version: Optional[str],
    current_sequence: Optional[int],
) -> None:
    current_versions: list[str] = []
    current_sequences: list[int] = []
    if baseline_state is not None:
        if baseline_state.version is not None:
            current_versions.append(baseline_state.version)
        if baseline_state.sequence is not None:
            current_sequences.append(baseline_state.sequence)
    if current_version is not None:
        _parse_version(current_version)
        current_versions.append(current_version)
    if current_sequence is not None:
        if type(current_sequence) is not int or current_sequence < 1:
            raise UpdateError("current sequence must be a positive integer")
        current_sequences.append(current_sequence)
    if not current_versions and not current_sequences:
        raise UpdateError(
            "refusing update without an installed version or state file"
        )
    for installed_version in current_versions:
        if not _version_is_newer(manifest.version, installed_version):
            raise UpdateError(
                "refusing downgrade or same version: "
                f"{manifest.version} <= {installed_version}"
            )
    if any(manifest.sequence <= sequence for sequence in current_sequences):
        raise UpdateError(
            "refusing downgrade or same update sequence: "
            f"{manifest.sequence} <= {max(current_sequences)}"
        )


# ---------------------------------------------------------------------------
# HTTPS transfer
# ---------------------------------------------------------------------------


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_https_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_https(
    url: str,
    timeout: float,
    ssl_context: Optional[ssl.SSLContext] = None,
):
    validate_https_url(url)
    https_handler = (
        urllib.request.HTTPSHandler(context=ssl_context)
        if ssl_context is not None
        else urllib.request.HTTPSHandler()
    )
    opener = urllib.request.build_opener(
        _HttpsOnlyRedirectHandler(), https_handler
    )
    request = urllib.request.Request(
        url, headers={"User-Agent": "CatBrowser-Updater/1"}
    )
    try:
        response = opener.open(request, timeout=timeout)
    except UpdateError:
        raise
    except urllib.error.URLError as exc:
        raise UpdateError(f"HTTPS request failed: {exc.reason}") from exc
    except Exception as exc:
        raise UpdateError(f"HTTPS request failed: {exc}") from exc
    try:
        validate_https_url(response.geturl())
    except Exception:
        response.close()
        raise
    return response


def _fetch_bytes(
    url: str,
    max_bytes: int,
    timeout: float,
    ssl_context: Optional[ssl.SSLContext] = None,
    label: str = "resource",
) -> bytes:
    response = _open_https(url, timeout, ssl_context)
    with response:
        content_length = response.headers.get("Content-Length")
        if content_length is not None:
            try:
                if int(content_length) > max_bytes:
                    raise UpdateError(f"{label} is too large")
            except ValueError:
                pass
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise UpdateError(f"{label} is too large")
            chunks.append(chunk)
    return b"".join(chunks)


def _download_artifact(
    manifest: Manifest,
    output_dir: Path,
    timeout: float,
    ssl_context: Optional[ssl.SSLContext],
    max_artifact_bytes: int,
) -> Path:
    if manifest.size > max_artifact_bytes:
        raise UpdateError("artifact exceeds configured maximum size")
    output_dir.mkdir(parents=True, exist_ok=True)
    dest = output_dir / manifest.filename
    if dest.parent.resolve() != output_dir.resolve():
        raise UpdateError("artifact destination escapes output directory")
    response = _open_https(manifest.url, timeout, ssl_context)
    fd, temp_name = tempfile.mkstemp(prefix=".catbrowser-artifact-", dir=output_dir)
    temp_path = Path(temp_name)
    digest = hashlib.sha256()
    total = 0
    try:
        with response, os.fdopen(fd, "wb") as handle:
            content_length = response.headers.get("Content-Length")
            if content_length is not None:
                try:
                    if int(content_length) != manifest.size:
                        raise UpdateError(
                            "artifact Content-Length does not match manifest size"
                        )
                except ValueError:
                    pass
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > manifest.size or total > max_artifact_bytes:
                    raise UpdateError("artifact is larger than manifest declares")
                digest.update(chunk)
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if total != manifest.size:
            raise UpdateError("artifact size does not match manifest")
        if digest.hexdigest() != manifest.sha256:
            raise UpdateError("artifact SHA-256 does not match manifest")
        os.chmod(temp_path, 0o755)
        os.replace(temp_path, dest)
        return dest
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def download_update(
    manifest_url: str,
    output_dir: os.PathLike[str] | str,
    *,
    current_version: Optional[str] = None,
    current_sequence: Optional[int] = None,
    state_file: Optional[os.PathLike[str] | str] = None,
    timeout: float = DEFAULT_TIMEOUT,
    ssl_context: Optional[ssl.SSLContext] = None,
    max_artifact_bytes: int = MAX_ARTIFACT_BYTES,
) -> Path:
    """Download, validate, and atomically install one update artifact."""
    validate_https_url(manifest_url)
    state_path = Path(state_file) if state_file is not None else None
    baseline = _read_state(state_path)

    manifest_bytes = _fetch_bytes(
        manifest_url,
        MAX_MANIFEST_BYTES,
        timeout,
        ssl_context,
        "manifest",
    )
    manifest = validate_manifest(manifest_bytes)
    _enforce_not_downgrade(
        manifest, baseline, current_version, current_sequence
    )
    artifact_path = _download_artifact(
        manifest,
        Path(output_dir),
        timeout,
        ssl_context,
        max_artifact_bytes,
    )
    if state_path is not None:
        _write_state(state_path, manifest)
    return artifact_path


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest-url",
        default=os.environ.get("CATBROWSER_UPDATE_MANIFEST_URL"),
        help="HTTPS URL of the update manifest",
    )
    parser.add_argument(
        "--output-dir",
        required=True,
        help="Directory that receives the verified artifact",
    )
    parser.add_argument(
        "--state-file",
        default=os.environ.get("CATBROWSER_UPDATE_STATE_FILE"),
        help="JSON file remembering the last accepted version/sequence",
    )
    parser.add_argument(
        "--current-version",
        default=os.environ.get("CATBROWSER_CURRENT_VERSION"),
        help="Currently installed Cat Browser version (e.g. 162.0.1-1)",
    )
    parser.add_argument(
        "--current-sequence",
        type=int,
        default=None,
        help="Currently installed update sequence number",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help="HTTPS timeout in seconds",
    )
    args = parser.parse_args(argv)
    if not args.manifest_url:
        parser.error("--manifest-url or CATBROWSER_UPDATE_MANIFEST_URL is required")
    try:
        result = download_update(
            args.manifest_url,
            args.output_dir,
            current_version=args.current_version,
            current_sequence=args.current_sequence,
            state_file=args.state_file,
            timeout=args.timeout,
        )
    except UpdateError as exc:
        print(f"catbrowser-update: {exc}", file=sys.stderr)
        return 2
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
