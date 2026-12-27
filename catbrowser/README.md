# Cat Browser

Cat Browser is an independent, community-built Linux browser fork prepared from
the LibreWolf 162.0.1-1 build scripts/source (Firefox 162.0.1, Gecko) with its
own name, icon, dark rounded-tab theme, start page, conservative ad hiding with
per-site notes, and AppImage packaging.

## Non-affiliation and credits

Cat Browser is **not affiliated with, endorsed by, or sponsored by** LibreWolf,
Mozilla, the Firefox project, Linux Mint, uBlock Origin, or Google. All product
names and marks belong to their respective owners. Cat Browser is an original
independent project name and icon; it does not claim to be an official edition
of any other project.

- **LibreWolf** (<https://librewolf.dev/>): upstream build scripts, defaults,
  patches and privacy configuration. Cat Browser is a fork of LibreWolf's
  source build and keeps factual credit and license notices.
- **Firefox / Mozilla / Gecko** (<https://www.mozilla.org/>): browser engine and
  source code, used under the Mozilla Public License 2.0 and other applicable
  licenses. Firefox is a trademark of the Mozilla Foundation.
- **uBlock Origin** by Raymond Hill and contributors: the upstream
  `lw/policies.json` installs the signed uBlock Origin add-on from AMO; Cat
  Browser does not bundle or modify uBlock Origin itself.
- Mozilla's full source notices and license texts remain in the prepared
  source tree and distributed browser files. Original Cat Browser scripts,
  extensions and theme files are licensed under the MPL 2.0 unless noted
  otherwise.

## Layout

- `catbrowser/overlay/` — staged source overlay applied to the prepared
  LibreWolf/Firefox tree (`librewolf-162.0.1-1/`).
- `catbrowser/scripts/apply_overlay.py` — transactional overlay apply/rollback
  with backups of every replaced manifest/file and automatic rollback on error.
- `catbrowser/scripts/pack_appimage.py` — builds a self-contained AppDir from
  `dist/bin` and runs `appimagetool`.
- `catbrowser/branding/` — original icon master and generated hicolor PNGs.
- `catbrowser/extensions/` and `catbrowser/overlay/browser/extensions/` — Cat
  Start (clock, default-engine search, offline Pong) and Cat Tools (per-site
  notes and conservative cosmetic ad hiding).
- `catbrowser/updater/` — HTTPS manifest update helper, examples and tests.
  It uses HTTPS plus SHA-256/size checks and anti-downgrade state, with no
  signing key required; releases are built and published by GitHub Actions.
- `catbrowser/tests/` — overlay transaction and runtime smoke tests.
- `.github/workflows/catbrowser.yml` — static checks, release AppImage build
  with compiled-object caching for fast incremental rebuilds, and GitHub
  Releases publishing on version tags. Set the repository variable
  `CATBROWSER_RUNNER` to a larger runner label for faster first-time builds.
- `.github/workflows/baseline.yml` — manual-dispatch unmodified LibreWolf
  baseline build and verification, with build logs uploaded for evidence.

## Browser behavior highlights

- Cat Browser branding (`Cat Browser`, binary `catbrowser`, desktop ID
  `org.catbrowser.CatBrowser`) with profile directory
  `~/.config/catbrowser/catbrowser` on XDG systems.
- Dark default theme with rounded tabs; users can still choose another theme.
- Cat Start new-tab page with local clock, default search engine box and a
  fully offline Cat bot Pong page.
- Passwords can be saved and autofilled; address/card autofill and Firefox
  Relay are disabled. Cookies persist across restarts while cache is cleared.
- Upstream application updater checks are disabled; security list and add-on
  updates remain enabled, with add-on signature requirements preserved.
- Cat Tools hides only conservative ad selectors by default, can be disabled
  per site, and stores per-site notes locally.
- The bundled HTTPS manifest updater rejects HTTP, bad hashes, size
  mismatches and downgrades. It uses no signing key; publish manifests from a
  trusted HTTPS host (the GitHub Actions workflow publishes release assets and
  `manifest.json`).

## Build, apply and package

```sh
# From the repository root with the prepared, bootstrapped source present:
python3 catbrowser/scripts/apply_overlay.py apply
# Incremental build; reuses obj-x86_64-pc-linux-gnu and picks safe job count:
catbrowser/scripts/build_local.sh
cd librewolf-162.0.1-1
./mach package
cd ..
python3 catbrowser/scripts/pack_appimage.py
# Roll back prepared source changes if needed:
python3 catbrowser/scripts/apply_overlay.py rollback
```

`build_local.sh` reuses the existing object directory, so follow-up builds
only recompile changed files. It picks jobs from available RAM/swap (with
Cargo jobs capped separately) and accepts `JOBS=N` or `CARGO_BUILD_JOBS=N`
overrides. On memory-constrained machines, set `JOBS=1` explicitly. The
build config also disables debug symbols for that reason while keeping
optimized code. The prepared source is ignored by git; the repository's
tracked upstream files are not modified.

## Tests

```sh
python3 -m unittest discover -s catbrowser/tests -v
python3 -m unittest discover -s catbrowser/updater/tests -v
```
