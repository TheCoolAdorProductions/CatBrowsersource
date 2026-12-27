#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Build a self-contained Cat Browser AppImage from Mozilla's dist/bin output.

The AppDir layout keeps the browser under usr/lib/catbrowser (all build-tree
symlinks dereferenced so the AppImage is self-contained), exposes launchers in
usr/bin, installs hicolor icons, bundles the offline updater helper and docs,
and uses appimagetool to produce the final .AppImage.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

APP_NAME = "catbrowser"
APP_ID = "org.catbrowser.CatBrowser"
DESKTOP_EXEC = "catbrowser %u"


class PackageError(Exception):
    pass


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _version_from_dist(dist_dir: Path, override: Optional[str]) -> str:
    if override:
        return override
    # Prefer the source tree's display version (e.g. 162.0.1-1) when the
    # dist directory belongs to a prepared Mozilla source tree.
    if len(dist_dir.parents) >= 3:
        version_display = (
            dist_dir.parents[2] / "browser" / "config" / "version_display.txt"
        )
        if version_display.is_file():
            value = version_display.read_text(
                encoding="utf-8", errors="replace"
            ).strip()
            if value:
                return value
    platform_ini = dist_dir / "platform.ini"
    if platform_ini.is_file():
        for line in platform_ini.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Milestone="):
                milestone = line.split("=", 1)[1].strip()
                if milestone:
                    return milestone
    raise PackageError("could not determine version; pass --version")


def _desktop_entry() -> str:
    return """[Desktop Entry]
Type=Application
Version=1.0
Name=Cat Browser
Name[en_US]=Cat Browser
GenericName=Web Browser
Comment=Browse the Web with Cat Browser
Exec=catbrowser %u
TryExec=catbrowser
Icon=catbrowser
Terminal=false
StartupNotify=true
StartupWMClass=catbrowser
Categories=Network;WebBrowser;
MimeType=text/html;text/xml;application/xhtml+xml;application/xml;application/vnd.mozilla.xul+xml;x-scheme-handler/http;x-scheme-handler/https;x-scheme-handler/ftp;x-scheme-handler/chrome;video/webm;audio/webm;application/x-xpinstall;
"""


def _copy_tree_following_symlinks(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["cp", "-aL", f"{src}/.", str(dest)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        raise PackageError(
            f"could not copy browser tree: {result.stderr.strip()}"
        )


def _copy_docs(root: Path, doc_dir: Path) -> None:
    candidates = [
        root / "catbrowser" / "README.md",
        root / "catbrowser" / "CREDITS.md",
        root / "LICENSE",
    ]
    for source in candidates:
        if source.is_file():
            destination = doc_dir / source.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)


def build_appdir(
    root: Path,
    dist_dir: Path,
    appdir: Path,
    version: str,
    binary_name: str = "catbrowser",
) -> Path:
    root = root.resolve()
    dist_dir = dist_dir.resolve()
    appdir = appdir.resolve()
    if not dist_dir.is_dir():
        raise PackageError(f"dist/bin directory not found: {dist_dir}")
    if not (dist_dir / binary_name).exists():
        raise PackageError(
            f"expected built browser executable not found: {dist_dir / binary_name}"
        )
    if appdir.exists():
        if appdir == root or appdir in root.parents:
            raise PackageError("refusing to replace unsafe AppDir path")
        shutil.rmtree(appdir)
    lib_dir = appdir / "usr" / "lib" / "catbrowser"
    _copy_tree_following_symlinks(dist_dir, lib_dir)

    # Launchers and AppRun.
    _write_executable(
        appdir / "usr" / "bin" / "catbrowser",
        """#!/bin/sh
set -eu
HERE="$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "$0")")/.." && pwd)"
exec "$HERE/lib/catbrowser/catbrowser" "$@"
""",
    )
    _write_executable(
        appdir / "AppRun",
        """#!/bin/sh
set -eu
HERE="$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "$0")")" && pwd)"
export PATH="$HERE/usr/bin:$HERE/usr/lib/catbrowser${PATH:+:$PATH}"
export LD_LIBRARY_PATH="$HERE/usr/lib/catbrowser${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export MOZ_APP_LAUNCHER="$HERE/usr/lib/catbrowser/catbrowser"
exec "$HERE/usr/lib/catbrowser/catbrowser" "$@"
""",
    )

    # Bundled updater helper and docs.
    updater_src = root / "catbrowser" / "updater" / "catbrowser_update.py"
    if updater_src.is_file():
        updater_dst = lib_dir / "tools" / "catbrowser-update.py"
        updater_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(updater_src, updater_dst)
        updater_dst.chmod(0o755)
        _write_executable(
            appdir / "usr" / "bin" / "catbrowser-update",
            """#!/bin/sh
set -eu
HERE="$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "$0")")/.." && pwd)"
exec python3 "$HERE/lib/catbrowser/tools/catbrowser-update.py" "$@"
""",
        )
    updater_readme = root / "catbrowser" / "updater" / "README.md"
    if updater_readme.is_file():
        doc_dir = appdir / "usr" / "share" / "doc" / "catbrowser"
        doc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(updater_readme, doc_dir / "updater-README.md")
    _copy_docs(root, appdir / "usr" / "share" / "doc" / "catbrowser")

    # Icons from the Cat Browser branding directory.
    icons_dir = root / "catbrowser" / "branding" / "icons"
    if not icons_dir.is_dir():
        raise PackageError(f"icons directory not found: {icons_dir}")
    for icon in sorted(icons_dir.glob("catbrowser-*.png")):
        match = re.fullmatch(r"catbrowser-(\d+)\.png", icon.name)
        if not match:
            continue
        size = match.group(1)
        dest = (
            appdir
            / "usr"
            / "share"
            / "icons"
            / "hicolor"
            / f"{size}x{size}"
            / "apps"
            / "catbrowser.png"
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon, dest)
    root_icon = icons_dir / "catbrowser-256.png"
    if not root_icon.is_file():
        root_icon = icons_dir / "catbrowser-512.png"
    if not root_icon.is_file():
        raise PackageError("no suitable Cat Browser icon found")
    shutil.copy2(root_icon, appdir / "catbrowser.png")
    dir_icon = appdir / ".DirIcon"
    if dir_icon.exists() or dir_icon.is_symlink():
        dir_icon.unlink()
    os.symlink("catbrowser.png", dir_icon)

    # Desktop entry at both AppDir root and standard location.
    desktop = _desktop_entry()
    desktop_path = appdir / f"{APP_NAME}.desktop"
    desktop_path.write_text(desktop, encoding="utf-8")
    system_desktop = appdir / "usr" / "share" / "applications" / f"{APP_NAME}.desktop"
    system_desktop.parent.mkdir(parents=True, exist_ok=True)
    system_desktop.write_text(desktop, encoding="utf-8")

    validator = shutil.which("desktop-file-validate")
    if validator:
        check = subprocess.run(
            [validator, str(desktop_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if check.returncode != 0:
            raise PackageError(
                "desktop-file-validate failed:\n" + check.stdout + check.stderr
            )
    return appdir


def build_appimage(
    root: Path,
    dist_dir: Path,
    output_dir: Path,
    version: Optional[str] = None,
    *,
    binary_name: str = "catbrowser",
    appimagetool: str = "appimagetool",
    appdir_only: bool = False,
) -> Path:
    root = root.resolve()
    output_dir = output_dir.resolve()
    version = _version_from_dist(dist_dir, version)
    output_dir.mkdir(parents=True, exist_ok=True)
    appdir = output_dir / "appimage" / f"{APP_NAME}.AppDir"
    build_dir = Path(tempfile.mkdtemp(prefix=".catbrowser-appimage-", dir=output_dir))
    try:
        staged_appdir = build_dir / f"{APP_NAME}.AppDir"
        build_appdir(root, dist_dir, staged_appdir, version, binary_name)
        if appdir.parent.exists():
            # Replace only the generated AppDir location inside output_dir.
            appdir.parent.mkdir(parents=True, exist_ok=True)
        if appdir.exists():
            shutil.rmtree(appdir)
        shutil.move(str(staged_appdir), str(appdir))
        if appdir_only:
            return appdir
        output = output_dir / f"CatBrowser-{version}-x86_64.AppImage"
        tool = shutil.which(appimagetool) or appimagetool
        if not Path(tool).exists():
            raise PackageError(f"appimagetool not found: {tool}")
        env = os.environ.copy()
        env.setdefault("ARCH", "x86_64")
        command = [tool, "--no-appstream", str(appdir), str(output)]
        result = subprocess.run(
            command,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        if result.returncode != 0:
            raise PackageError(
                "appimagetool failed:\n" + result.stdout[-4000:]
            )
        if not output.is_file():
            raise PackageError("appimagetool did not produce the expected file")
        output.chmod(output.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return output
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)


def main(argv: Optional[list[str]] = None) -> int:
    root_default = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=root_default)
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=root_default
        / "librewolf-162.0.1-1"
        / "obj-x86_64-pc-linux-gnu"
        / "dist"
        / "bin",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=root_default / "catbrowser" / "output"
    )
    parser.add_argument("--version", default=None)
    parser.add_argument("--binary-name", default="catbrowser")
    parser.add_argument("--appimagetool", default="appimagetool")
    parser.add_argument(
        "--appdir-only",
        action="store_true",
        help="Only assemble the AppDir (do not run appimagetool)",
    )
    args = parser.parse_args(argv)
    try:
        result = build_appimage(
            args.root,
            args.dist_dir,
            args.output_dir,
            args.version,
            binary_name=args.binary_name,
            appimagetool=args.appimagetool,
            appdir_only=args.appdir_only,
        )
    except (PackageError, OSError, subprocess.CalledProcessError) as exc:
        print(f"package-appimage: {exc}", file=sys.stderr)
        return 1
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
