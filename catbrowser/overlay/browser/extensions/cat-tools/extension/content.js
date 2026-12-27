/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

"use strict";

(() => {
  const STYLE_ID = "cat-tools-cosmetic-style";
  const SETTINGS_KEY = "catToolsSiteSettings";

  // Deliberately conservative: hide common ad containers and ad iframes, not
  // broad class-name patterns that could hide legitimate page content.
  const COSMETIC_CSS = `
    [data-ad],
    [data-ads],
    [data-ad-slot],
    [data-advertisement],
    [data-testid="ad-slot"],
    [id^="google_ads_iframe"],
    [id^="div-gpt-ad"],
    [id*="google_ads_iframe"],
    .ad-banner,
    .ads-banner,
    .advertisement,
    .advertisements,
    .ad-container,
    .ad-wrapper,
    .ad-slot,
    .adsbygoogle,
    iframe[src*="doubleclick.net"],
    iframe[src*="googlesyndication.com"],
    iframe[src*="amazon-adsystem.com"],
    [aria-label="Advertisement" i],
    [aria-label="Advertisements" i] {
      display: none !important;
    }
  `;

  function pageOrigin(url) {
    try {
      const parsed = new URL(url);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.origin;
      }
    } catch (error) {
      // Ignore malformed or non-web URLs.
    }
    return null;
  }

  const origin = pageOrigin(window.location.href);
  if (!origin || typeof browser === "undefined" || !browser.storage?.local) {
    return;
  }

  let styleElement = null;

  function mountStyle() {
    const root = document.head || document.documentElement;
    if (root) {
      root.appendChild(styleElement);
      return true;
    }
    return false;
  }

  function applyCosmeticHiding(enabled) {
    if (enabled) {
      if (!styleElement) {
        styleElement = document.createElement("style");
        styleElement.id = STYLE_ID;
        styleElement.textContent = COSMETIC_CSS;
      }
      if (!styleElement.isConnected && !mountStyle()) {
        // document_start can run before the root element exists. Retry once
        // the parser has created it.
        document.addEventListener(
          "readystatechange",
          () => {
            if (styleElement && !styleElement.isConnected) {
              mountStyle();
            }
          },
          { once: true }
        );
      }
    } else if (styleElement) {
      styleElement.remove();
      styleElement = null;
    }
  }

  // Apply with the default immediately to avoid an ad flash. A per-site
  // opt-out removes it as soon as the stored setting resolves.
  applyCosmeticHiding(true);

  browser.storage.local
    .get(SETTINGS_KEY)
    .then(result => {
      const settings = result[SETTINGS_KEY] || {};
      applyCosmeticHiding(settings[origin]?.hideAds !== false);
    })
    .catch(error => {
      console.error("Cat Tools could not read settings:", error);
    });

  browser.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local" || !changes[SETTINGS_KEY]) {
      return;
    }
    const settings = changes[SETTINGS_KEY].newValue || {};
    applyCosmeticHiding(settings[origin]?.hideAds !== false);
  });
})();
