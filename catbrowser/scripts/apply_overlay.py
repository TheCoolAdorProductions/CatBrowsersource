#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Transactional apply/rollback of catbrowser/overlay into a prepared source.

The script backs up every destination file it will overwrite (including build
manifests), records files/directories it adds, applies overlay files atomically,
and automatically rolls back on any failure.  It operates only on the ignored
prepared source tree; it never touches ~/.var/app profiles or tracked files.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Iterator, Optional


class OverlayError(Exception):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _safe_rel(rel: str) -> Path:
    if not isinstance(rel, str) or not rel:
        raise OverlayError("empty overlay path")
    path = Path(rel)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise OverlayError(f"unsafe relative path: {rel!r}")
    if "\\" in rel or "\x00" in rel:
        raise OverlayError(f"unsafe relative path: {rel!r}")
    return path


def _validate_source_and_overlay(source: Path, overlay: Path) -> tuple[Path, Path]:
    source = source.resolve()
    overlay = overlay.resolve()
    if not source.is_dir():
        raise OverlayError(f"prepared source directory not found: {source}")
    if not overlay.is_dir():
        raise OverlayError(f"overlay directory not found: {overlay}")
    if source == overlay or source in overlay.parents:
        raise OverlayError("overlay must not live inside the destination source tree")
    return source, overlay


def _collect_overlay(overlay: Path) -> list[tuple[str, Path]]:
    entries: list[tuple[str, Path]] = []
    for root, dirs, files in os.walk(overlay, followlinks=False):
        dirs.sort()
        files.sort()
        root_path = Path(root)
        for name in dirs + files:
            candidate = root_path / name
            if candidate.is_symlink():
                raise OverlayError(
                    f"overlay must not contain symlinks: {candidate.relative_to(overlay)}"
                )
        for name in files:
            candidate = root_path / name
            if not candidate.is_file():
                raise OverlayError(
                    f"overlay contains non-regular file: {candidate.relative_to(overlay)}"
                )
            rel = candidate.relative_to(overlay).as_posix()
            _safe_rel(rel)
            entries.append((rel, candidate))
    if not entries:
        raise OverlayError("overlay contains no files")
    entries.sort(key=lambda item: item[0])
    return entries


def _check_destination_safety(source: Path, rel: str) -> Path:
    rel_path = _safe_rel(rel)
    dest = source / rel_path
    # Reject symlinked parents or destinations so writes cannot escape source.
    current = source
    for part in rel_path.parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise OverlayError(f"destination parent is a symlink: {rel}")
        if current.exists() and not current.is_dir():
            raise OverlayError(f"destination parent is not a directory: {rel}")
    if dest.is_symlink():
        raise OverlayError(f"destination is a symlink: {rel}")
    if dest.exists() and not dest.is_file():
        raise OverlayError(f"destination exists and is not a regular file: {rel}")
    return dest


def _atomic_copy(src: Path, dest: Path, mode: Optional[int], *, verify_sha: Optional[str] = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".catbrowser-overlay-", dir=dest.parent)
    temp_path = Path(temp_name)
    try:
        digest = hashlib.sha256()
        with src.open("rb") as reader, os.fdopen(fd, "wb") as writer:
            while True:
                chunk = reader.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        if verify_sha is not None and digest.hexdigest() != verify_sha:
            raise OverlayError(f"backup checksum mismatch while restoring {dest}")
        if mode is not None:
            os.chmod(temp_path, mode)
        os.replace(temp_path, dest)
    except Exception:
        with contextlib.suppress(OSError):
            temp_path.unlink()
        raise


def _created_dirs_for(source: Path, rels: list[str]) -> list[str]:
    missing: set[str] = set()
    for rel in rels:
        parent = (source / _safe_rel(rel)).parent
        while parent != source and not parent.exists():
            missing.add(parent.relative_to(source).as_posix())
            parent = parent.parent
    return sorted(missing, key=lambda p: (p.count("/"), p))


def _rollback_entries(source: Path, tx_dir: Path, manifest: dict) -> list[str]:
    errors: list[str] = []
    for entry in reversed(manifest.get("files", [])):
        rel = entry.get("path")
        try:
            rel_path = _safe_rel(rel)
            dest = source / rel_path
            if entry.get("existed"):
                backup_rel = _safe_rel(entry.get("backup", ""))
                backup = tx_dir / backup_rel
                if not backup.is_file():
                    raise OverlayError(f"missing backup for {rel}")
                if dest.is_symlink() or (dest.exists() and not dest.is_file()):
                    raise OverlayError(f"refusing to replace non-file during rollback: {rel}")
                _atomic_copy(
                    backup,
                    dest,
                    entry.get("mode"),
                    verify_sha=entry.get("original_sha256"),
                )
            else:
                if dest.is_symlink() or (dest.exists() and not dest.is_file()):
                    raise OverlayError(f"refusing to remove non-file during rollback: {rel}")
                with contextlib.suppress(FileNotFoundError):
                    dest.unlink()
        except Exception as exc:
            errors.append(f"{rel}: {exc}")
    for rel in sorted(
        manifest.get("created_dirs", []), key=lambda p: (p.count("/"), p), reverse=True
    ):
        try:
            rel_path = _safe_rel(rel)
            directory = source / rel_path
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise OverlayError("created directory was replaced by another file")
            if directory.exists():
                directory.rmdir()
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(f"{rel}: could not remove created directory: {exc}")
        except Exception as exc:
            errors.append(f"{rel}: {exc}")
    return errors


@contextlib.contextmanager
def _state_lock(state_root: Path) -> Iterator[None]:
    state_root.mkdir(parents=True, exist_ok=True)
    lock_path = state_root / "lock"
    with lock_path.open("a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def apply_overlay(source: Path, overlay: Path, state_root: Path) -> tuple[Path, int]:
    source, overlay = _validate_source_and_overlay(source, overlay)
    entries = _collect_overlay(overlay)
    rels = [rel for rel, _ in entries]
    for rel in rels:
        _check_destination_safety(source, rel)

    state_root = state_root.resolve()
    with _state_lock(state_root):
        active = state_root / "active"
        if active.exists():
            raise OverlayError(
                f"overlay is already applied (state: {active}); roll it back first"
            )
        tx_dir = state_root / f"tx-{time.time_ns()}-{os.getpid()}"
        backup_root = tx_dir / "backup"
        backup_root.mkdir(parents=True)
        manifest: dict = {
            "schema": 1,
            "source": str(source),
            "overlay": str(overlay),
            "created_dirs": _created_dirs_for(source, rels),
            "files": [],
        }
        try:
            for rel, overlay_file in entries:
                dest = source / rel
                if dest.exists():
                    backup = backup_root / rel
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dest, backup)
                    manifest["files"].append(
                        {
                            "path": rel,
                            "existed": True,
                            "backup": f"backup/{rel}",
                            "mode": stat.S_IMODE(dest.stat().st_mode),
                            "original_sha256": _sha256(dest),
                        }
                    )
                else:
                    manifest["files"].append({"path": rel, "existed": False})
            (tx_dir / "manifest.json").write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            for rel, overlay_file in entries:
                dest = source / rel
                mode = stat.S_IMODE(overlay_file.stat().st_mode)
                _atomic_copy(overlay_file, dest, mode)
            os.replace(tx_dir, active)
            return active, len(entries)
        except Exception as exc:
            errors = _rollback_entries(source, tx_dir, manifest)
            with contextlib.suppress(Exception):
                shutil.rmtree(tx_dir)
            detail = f"apply failed and was rolled back: {exc}"
            if errors:
                detail += "; rollback errors: " + "; ".join(errors)
            raise OverlayError(detail) from exc


def rollback_overlay(source: Path, state_root: Path) -> int:
    source = source.resolve()
    if not source.is_dir():
        raise OverlayError(f"prepared source directory not found: {source}")
    state_root = state_root.resolve()
    with _state_lock(state_root):
        active = state_root / "active"
        if not active.exists():
            raise OverlayError("no active overlay transaction to roll back")
        try:
            manifest = json.loads((active / "manifest.json").read_text(encoding="utf-8"))
        except Exception as exc:
            raise OverlayError("active overlay manifest is corrupt") from exc
        if manifest.get("schema") != 1:
            raise OverlayError("unsupported overlay state schema")
        if manifest.get("source") != str(source):
            raise OverlayError(
                "active overlay was applied to a different source directory"
            )
        errors = _rollback_entries(source, active, manifest)
        if errors:
            raise OverlayError(
                "rollback incomplete; state kept for retry: " + "; ".join(errors)
            )
        shutil.rmtree(active)
        return len(manifest.get("files", []))


def status(state_root: Path) -> Optional[dict]:
    active = state_root.resolve() / "active"
    if not active.exists():
        return None
    return json.loads((active / "manifest.json").read_text(encoding="utf-8"))


def main(argv: Optional[list[str]] = None) -> int:
    root_default = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=root_default / "librewolf-162.0.1-1")
    parser.add_argument("--overlay", type=Path, default=root_default / "catbrowser" / "overlay")
    parser.add_argument(
        "--state-root",
        type=Path,
        default=root_default / "catbrowser" / ".state",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("apply", help="Back up and apply the overlay transactionally")
    sub.add_parser("rollback", help="Restore the original prepared source files")
    sub.add_parser("status", help="Show whether the overlay is currently applied")
    args = parser.parse_args(argv)

    try:
        if args.command == "apply":
            active, count = apply_overlay(args.source, args.overlay, args.state_root)
            print(f"Applied {count} overlay files; backup state: {active}")
        elif args.command == "rollback":
            count = rollback_overlay(args.source, args.state_root)
            print(f"Rolled back {count} overlay files from {args.source}")
        else:
            current = status(args.state_root)
            if current is None:
                print("No overlay currently applied")
            else:
                print(
                    f"Overlay applied to {current['source']} "
                    f"({len(current.get('files', []))} files)"
                )
    except OverlayError as exc:
        print(f"apply-overlay: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
