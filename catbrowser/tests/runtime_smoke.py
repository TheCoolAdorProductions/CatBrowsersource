#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Headless runtime smoke checks for a built Cat Browser binary.

Usage:
    python3 catbrowser/tests/runtime_smoke.py path/to/catbrowser

Uses an isolated temporary HOME/XDG_CONFIG_HOME/profile and the Marionette
protocol; it never reads or modifies an existing user browser profile.
"""

from __future__ import annotations

import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path


class MarionetteError(RuntimeError):
    def __init__(self, error, message="", stacktrace=""):
        super().__init__(f"{error}: {message}\n{stacktrace}")
        self.error = error
        self.message = message


class Marionette:
    def __init__(self, port: int, timeout: float = 30.0):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""
        self.next_id = 1
        self.greeting = json.loads(self._recv_packet())

    def _recv_packet(self) -> bytes:
        while b":" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise EOFError("Marionette connection closed")
            self.buf += chunk
        length_b, rest = self.buf.split(b":", 1)
        length = int(length_b)
        self.buf = rest
        while len(self.buf) < length:
            chunk = self.sock.recv(min(65536, length - len(self.buf)))
            if not chunk:
                raise EOFError("Marionette connection closed during packet")
            self.buf += chunk
        packet, self.buf = self.buf[:length], self.buf[length:]
        return packet

    def _send_packet(self, payload: object) -> None:
        data = json.dumps(payload, separators=(",", ":")).encode()
        self.sock.sendall(str(len(data)).encode() + b":" + data)

    def request(self, name: str, params: dict | None = None):
        msg_id = self.next_id
        self.next_id += 1
        self._send_packet([0, msg_id, name, params or {}])
        while True:
            packet = json.loads(self._recv_packet())
            if packet[0] == 1 and packet[1] == msg_id:
                err, result = packet[2], packet[3]
                if err:
                    raise MarionetteError(
                        err.get("error"),
                        err.get("message", ""),
                        err.get("stacktrace", ""),
                    )
                return result

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class BrowserSession:
    def __init__(
        self,
        binary: Path,
        profile: Path,
        *,
        home: Path,
        xdg_config_home: Path,
        startup_timeout: float = 120.0,
    ):
        self.binary = binary
        self.profile = profile
        self.home = home
        self.xdg_config_home = xdg_config_home
        self.startup_timeout = startup_timeout
        self.port = self._choose_port()
        self.proc = None
        self.marionette = None
        self.log_path = profile.parent / "browser.log"
        self._log_file = None

    @staticmethod
    def _choose_port() -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        return port

    def start(self):
        self.profile.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(parents=True, exist_ok=True)
        self.xdg_config_home.mkdir(parents=True, exist_ok=True)
        (self.profile / "user.js").write_text(
            "\n".join(
                [
                    f'user_pref("marionette.port", {self.port});',
                    'user_pref("browser.shell.checkDefaultBrowser", false);',
                    'user_pref("remote.experimental.dynamicstart.prompt.enabled", false);',
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(self.home),
                "XDG_CONFIG_HOME": str(self.xdg_config_home),
                "MOZ_HEADLESS": "1",
                "DISPLAY": "77",
                "MOZ_CRASHREPORTER": "0",
                "MOZ_CRASHREPORTER_DISABLE": "1",
                "MOZ_CRASHREPORTER_NO_REPORT": "1",
                "MOZ_CRASHREPORTER_SHUTDOWN": "1",
                "MOZ_TELEMETRY_REPORTING": "0",
                "MOZ_DATA_REPORTING": "0",
            }
        )
        self._log_file = open(self.log_path, "wb")
        self.proc = subprocess.Popen(
            [
                str(self.binary),
                "-no-remote",
                "-marionette",
                "-headless",
                "-profile",
                str(self.profile),
            ],
            env=env,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + self.startup_timeout
        last_error = None
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"browser exited early rc={self.proc.returncode}\n{self._tail_log()}"
                )
            try:
                self.marionette = Marionette(self.port, timeout=60.0)
                self.marionette.request(
                    "WebDriver:NewSession",
                    {"strictFileInteractability": True},
                )
                return
            except (OSError, EOFError, MarionetteError) as exc:
                last_error = exc
                if self.marionette:
                    self.marionette.close()
                    self.marionette = None
                time.sleep(0.25)
        self.stop()
        raise RuntimeError(
            f"timed out waiting for Marionette: {last_error}\n{self._tail_log()}"
        )

    def _tail_log(self, n=80):
        try:
            lines = self.log_path.read_text(errors="replace").splitlines()
            return "\n".join(lines[-n:])
        except OSError:
            return "<no log>"

    def set_context(self, context: str):
        self.marionette.request("Marionette:SetContext", {"value": context})

    def execute(
        self,
        script: str,
        args: list | None = None,
        *,
        chrome=False,
        async_script=False,
    ):
        self.set_context("chrome" if chrome else "content")
        params = {
            "script": script,
            "args": args or [],
            "newSandbox": True,
            "sandbox": "default",
        }
        if async_script:
            return self.marionette.request("WebDriver:ExecuteAsyncScript", params)
        return self.marionette.request("WebDriver:ExecuteScript", params)

    def stop(self):
        if self.marionette:
            try:
                self.marionette.close()
            except OSError:
                pass
            self.marionette = None
        if self.proc and self.proc.poll() is None:
            try:
                self.marionette = None
                self.proc.terminate()
                self.proc.wait(timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait(timeout=5)
        if self._log_file:
            self._log_file.close()
            self._log_file = None


INFO_JS = r"""
const { Services } = ChromeUtils.importESModule("resource://gre/modules/Services.sys.mjs");
const { AppConstants } = ChromeUtils.importESModule("resource://gre/modules/AppConstants.sys.mjs");
const prefs = Services.prefs;
function get(name) {
  try {
    const t = prefs.getPrefType(name);
    if (t === prefs.PREF_BOOL) return prefs.getBoolPref(name);
    if (t === prefs.PREF_INT) return prefs.getIntPref(name);
    if (t === prefs.PREF_STRING) return prefs.getStringPref(name);
  } catch (e) {
    return "ERR:" + e;
  }
  return null;
}
const names = [
  "signon.rememberSignons",
  "signon.autofillForms",
  "signon.firefoxRelay.feature",
  "browser.promo.relay.enabled",
  "extensions.formautofill.addresses.enabled",
  "extensions.formautofill.creditCards.enabled",
  "privacy.sanitize.sanitizeOnShutdown",
  "privacy.clearOnShutdown_v2.cookiesAndStorage",
  "privacy.clearOnShutdown_v2.cache",
  "xpinstall.signatures.required",
  "extensions.update.enabled",
  "extensions.systemAddon.update.enabled",
  "app.update.auto",
  "app.update.enabled",
  "browser.safebrowsing.malware.enabled",
  "browser.safebrowsing.phishing.enabled",
  "browser.safebrowsing.downloads.enabled",
  "browser.safebrowsing.downloads.remote.enabled",
  "ui.systemUsesDarkTheme",
  "browser.theme.native-theme",
  "browser.theme.toolbar-theme",
  "browser.theme.content-theme",
  "extensions.cat-start.enabled",
  "extensions.cat-tools.enabled",
  "app.support.baseURL",
  "devtools.enabled",
  "devtools.policy.disabled",
];
const prefValues = {};
for (const name of names) prefValues[name] = get(name);
let policies = null;
try { policies = Services.policies.getActivePolicies(); } catch (e) {}
const win = Services.wm.getMostRecentWindow("navigator:browser");
let ui = null;
if (win) {
  const root = win.document.documentElement;
  ui = {
    title: win.document.title,
    lwtheme: root.getAttribute("lwtheme"),
    darkTheme: win.matchMedia("(prefers-color-scheme: dark)").matches,
    selectedTabURI: win.gBrowser?.selectedBrowser?.currentURI?.spec ?? null,
  };
}
return {
  appInfo: {
    name: Services.appinfo.name,
    version: Services.appinfo.version,
    vendor: Services.appinfo.vendor,
    ID: Services.appinfo.ID,
    remotingName: Services.appinfo.remotingName,
  },
  consts: {
    MOZ_REQUIRE_SIGNING: AppConstants.MOZ_REQUIRE_SIGNING,
    MOZ_APP_NAME: AppConstants.MOZ_APP_NAME,
    MOZ_APP_VENDOR: AppConstants.MOZ_APP_VENDOR,
    MOZ_APP_DISPLAYNAME: AppConstants.MOZ_APP_DISPLAYNAME_DO_NOT_USE,
    MOZ_DEVTOOLS: AppConstants.MOZ_DEVTOOLS,
  },
  profileDir: Services.dirsvc.get("ProfD", Ci.nsIFile).path,
  prefValues,
  policies,
  ui,
};
"""

NAVIGATE_JS = r"""
const { Services } = ChromeUtils.importESModule("resource://gre/modules/Services.sys.mjs");
const win = Services.wm.getMostRecentWindow("navigator:browser");
const url = arguments[0];
const timeoutMs = arguments[1] || 30000;
const waitForTitle = arguments[2] || null;
const browser = win.gBrowser.selectedBrowser;
browser.fixupAndLoadURIString(url, {
  triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal(),
});
const started = Date.now();
while (Date.now() - started < timeoutMs) {
  await new Promise(resolve => setTimeout(resolve, 250));
  let loading = true;
  try { loading = browser.webProgress.isLoadingDocument; } catch (e) {}
  let title = "";
  try { title = browser.contentTitle || ""; } catch (e) {}
  let uri = "";
  try { uri = browser.currentURI?.spec || ""; } catch (e) {}
  if (!loading && uri && (!waitForTitle || title.includes(waitForTitle))) {
    return { uri, title, elapsedMs: Date.now() - started };
  }
}
return {
  timedOut: true,
  uri: (() => { try { return browser.currentURI.spec; } catch (e) { return ""; } })(),
  title: (() => { try { return browser.contentTitle; } catch (e) { return ""; } })(),
};
"""

ADDONS_JS = r"""
const { AddonManager } = ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
const result = [];
for (const id of ["cat-start@catbrowser.invalid", "cat-tools@catbrowser.invalid", "uBlock0@raymondhill.net"]) {
  const addon = await AddonManager.getAddonByID(id);
  let resource = null;
  try {
    if (addon && addon.getResourceURI) resource = addon.getResourceURI("popup.html").spec;
  } catch (e) {}
  result.push(addon ? {
    id: addon.id,
    name: addon.name,
    version: addon.version,
    isActive: addon.isActive,
    userDisabled: addon.userDisabled,
    appDisabled: addon.appDisabled,
    location: addon.location?.name ?? null,
    resource,
  } : { id, present: false });
}
return result;
"""

EXT_BASE_JS = r"""
return location.origin;
"""

SET_CAT_TOOLS_STATE_JS = r"""
const site = arguments[0];
const hide = arguments[1];
await browser.storage.local.set({
  catToolsSiteSettings: { [site]: { hideAds: hide } },
});
return await browser.storage.local.get("catToolsSiteSettings");
"""


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        body = (
            b"<!doctype html><html><head><title>Cat Tools Probe</title></head><body>"
            b'<div id="cat-ad" class="ad-banner" aria-label="Advertisement">ad</div>'
            b'<div id="cat-content">legitimate content</div>'
            b"</body></html>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _start_http():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}", flush=True)


def run(binary: Path) -> None:
    root = Path(tempfile.mkdtemp(prefix="catbrowser-runtime-smoke-"))
    server = _start_http()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    session = BrowserSession(
        binary,
        root / "profile",
        home=root / "home",
        xdg_config_home=root / "xdg",
    )
    try:
        session.start()
        info = session.execute(INFO_JS, chrome=True)
        app = info["appInfo"]
        consts = info["consts"]
        prefs = info["prefValues"]
        print(json.dumps({"appInfo": app, "consts": consts, "prefs": prefs}, indent=2), flush=True)

        _check(app["name"] == "Cat Browser", "app name is Cat Browser")
        _check(app["vendor"] == "Cat Browser", "app vendor is Cat Browser")
        _check(app["ID"] == "{6d1b7f6a-3c2e-4f4a-9b6a-2f0c4c0b7c01}", "app ID is Cat Browser's")
        _check("162.0.1" in app["version"], "app version is 162.0.1-x")
        _check(consts["MOZ_APP_NAME"] == "catbrowser", "compiled MOZ_APP_NAME is catbrowser")
        _check(consts["MOZ_REQUIRE_SIGNING"] is True, "compiled add-on signing enforcement is on")
        _check(consts["MOZ_DEVTOOLS"] is True, "DevTools is compiled in")
        _check(prefs["signon.rememberSignons"] is True, "password saving is enabled")
        _check(prefs["signon.autofillForms"] is True, "password autofill is enabled")
        _check(prefs["signon.firefoxRelay.feature"] == "disabled", "Relay is disabled")
        _check(prefs["browser.promo.relay.enabled"] is False, "Relay promo is disabled")
        _check(prefs["extensions.formautofill.addresses.enabled"] is False, "address autofill is off")
        _check(prefs["extensions.formautofill.creditCards.enabled"] is False, "card autofill is off")
        _check(prefs["privacy.clearOnShutdown_v2.cookiesAndStorage"] is False, "cookies persist on shutdown")
        _check(prefs["privacy.clearOnShutdown_v2.cache"] is True, "cache clears on shutdown")
        _check(prefs["xpinstall.signatures.required"] is True, "external add-on signing is required")
        _check(prefs["extensions.update.enabled"] is True, "add-on updates remain enabled")
        _check(prefs["extensions.systemAddon.update.enabled"] is True, "system add-on updates remain enabled")
        _check(prefs["app.update.auto"] is False, "upstream app update auto is off")
        _check(prefs["app.update.enabled"] is False, "upstream app update is off")
        _check(prefs["browser.safebrowsing.malware.enabled"] is True, "Safe Browsing malware protection is on")
        _check(prefs["browser.safebrowsing.phishing.enabled"] is True, "Safe Browsing phishing protection is on")
        _check(prefs["browser.safebrowsing.downloads.enabled"] is True, "Safe Browsing download protection is on")
        _check(prefs["browser.safebrowsing.downloads.remote.enabled"] is True, "Safe Browsing remote checks are on")
        _check(prefs["ui.systemUsesDarkTheme"] == 1, "dark theme default is set")
        _check(prefs["extensions.cat-start.enabled"] is True, "Cat Start enable pref is set")
        _check(prefs["extensions.cat-tools.enabled"] is True, "Cat Tools enable pref is set")
        _check(prefs["devtools.policy.disabled"] is False, "DevTools is not policy-disabled")
        policies = info["policies"] or {}
        _check(policies.get("DisableAppUpdate") is True, "upstream updater is disabled by policy")
        extension_settings = policies.get("ExtensionSettings", {})
        _check(
            "uBlock0@raymondhill.net" in extension_settings,
            "uBlock Origin remains in ExtensionSettings policy",
        )
        _check(
            (policies.get("SupportMenu") or {}).get("URL", "").startswith("about:catbrowser"),
            "Support menu points at about:catbrowser",
        )

        addons = session.execute(ADDONS_JS, chrome=True)
        by_id = {item["id"]: item for item in addons}
        print("ADDONS", json.dumps(addons, indent=2), flush=True)
        for addon_id in ("cat-start@catbrowser.invalid", "cat-tools@catbrowser.invalid"):
            addon = by_id[addon_id]
            _check(addon.get("present") is not False, f"{addon_id} is installed")
            _check(addon.get("isActive") is True, f"{addon_id} is active")
        _check(
            by_id["cat-start@catbrowser.invalid"].get("location") == "app-builtin",
            "Cat Start is loaded as a built-in add-on",
        )
        _check(
            by_id["cat-tools@catbrowser.invalid"].get("location") == "app-builtin",
            "Cat Tools is loaded as a built-in add-on",
        )

        nav = session.execute(
            NAVIGATE_JS, ["about:catbrowser", 30000, None], chrome=True, async_script=True
        )
        _check(not nav.get("timedOut"), "about:catbrowser loads")
        about = session.execute(
            "return { title: document.title, text: document.body ? document.body.innerText : '' };"
        )
        _check("Cat Browser" in (about.get("title") or ""), "about:catbrowser title is branded")
        _check(
            "not affiliated" in (about.get("text") or "").lower(),
            "about:catbrowser keeps non-affiliation notice",
        )

        nav = session.execute(
            NAVIGATE_JS, ["about:newtab", 30000, "Cat Browser Start"],
            chrome=True, async_script=True,
        )
        _check(not nav.get("timedOut"), "Cat Start new-tab override loads")
        newtab = session.execute(
            r"""
const clock = document.querySelector('[data-testid="clock-time"]');
const pong = document.querySelector('[data-testid="pong-link"]');
return {
  title: document.title,
  href: location.href,
  clock: clock ? clock.textContent.trim() : null,
  pongHref: pong ? pong.href : null,
  hasSearch: !!document.querySelector('#search-form'),
};
"""
        )
        print("NEWTAB", json.dumps(newtab, indent=2), flush=True)
        _check(newtab["title"] == "Cat Browser Start", "Cat Start title renders")
        _check(newtab["clock"] and newtab["clock"] != "--:--", "Cat Start clock renders")
        _check(newtab["hasSearch"], "Cat Start search form renders")
        _check(
            newtab["pongHref"] and newtab["pongHref"].startswith("moz-extension://"),
            "Cat Start Pong link resolves inside extension",
        )

        pong_link = newtab["pongHref"]
        nav = session.execute(
            NAVIGATE_JS, [pong_link, 30000, "Pong"], chrome=True, async_script=True
        )
        _check(not nav.get("timedOut"), "offline Pong page loads")
        pong = session.execute(
            """
return {
  title: document.title,
  hasCanvas: !!document.getElementById("pong-canvas"),
  hasStart: !!document.querySelector('[data-testid="overlay-button"]'),
};
"""
        )
        _check(pong["hasCanvas"] and pong["hasStart"], "Pong canvas and start control render")

        nav = session.execute(
            NAVIGATE_JS, [base + "/", 30000, "Cat Tools Probe"],
            chrome=True, async_script=True,
        )
        _check(not nav.get("timedOut"), "local test page loads")
        time.sleep(0.7)
        hidden_state = session.execute(
            r"""
const ad = document.getElementById("cat-ad");
const content = document.getElementById("cat-content");
return {
  adDisplay: getComputedStyle(ad).display,
  contentDisplay: getComputedStyle(content).display,
  stylePresent: !!document.getElementById("cat-tools-cosmetic-style"),
};
"""
        )
        print("CAT_TOOLS_HIDDEN", json.dumps(hidden_state), flush=True)
        _check(hidden_state["stylePresent"], "Cat Tools cosmetic style is mounted")
        _check(hidden_state["adDisplay"] == "none", "conservative ad selector is hidden")
        _check(hidden_state["contentDisplay"] != "none", "legitimate page content stays visible")

        ext_base = newtab["href"].split("/newtab.html")[0]
        popup_url = ext_base + "/popup.html"
        nav = session.execute(
            NAVIGATE_JS, [popup_url, 30000, None], chrome=True, async_script=True
        )
        _check(not nav.get("timedOut"), "Cat Tools extension page loads")
        stored = session.execute(
            SET_CAT_TOOLS_STATE_JS, [base, False], async_script=True
        )
        _check(
            stored.get("catToolsSiteSettings", {}).get(base, {}).get("hideAds") is False,
            "Cat Tools per-site setting saves locally",
        )
        nav = session.execute(
            NAVIGATE_JS, [base + "/", 30000, "Cat Tools Probe"],
            chrome=True, async_script=True,
        )
        _check(not nav.get("timedOut"), "test page reloads after disabling ad hiding")
        time.sleep(0.7)
        visible_state = session.execute(
            r"""
const ad = document.getElementById("cat-ad");
return {
  adDisplay: getComputedStyle(ad).display,
  stylePresent: !!document.getElementById("cat-tools-cosmetic-style"),
};
"""
        )
        print("CAT_TOOLS_DISABLED", json.dumps(visible_state), flush=True)
        _check(
            visible_state["adDisplay"] != "none" and not visible_state["stylePresent"],
            "Cat Tools can be disabled per site",
        )

        print("RUNTIME_SMOKE_OK", flush=True)
    finally:
        session.stop()
        server.shutdown()
        server.server_close()


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: runtime_smoke.py path/to/catbrowser", file=sys.stderr)
        return 2
    binary = Path(args[0]).resolve()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        print(f"not an executable file: {binary}", file=sys.stderr)
        return 2
    try:
        run(binary)
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
