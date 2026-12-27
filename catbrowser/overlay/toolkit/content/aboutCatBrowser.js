/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

"use strict";

document.addEventListener("DOMContentLoaded", () => {
  const version = document.getElementById("version");
  if (!version) {
    return;
  }
  const info = Services.appinfo;
  version.setAttribute(
    "data-l10n-args",
    JSON.stringify({ version: `${info.version} (${info.appBuildID})` })
  );
  document.l10n.translateElements([version]);
});
