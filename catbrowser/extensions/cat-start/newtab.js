/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

"use strict";

(() => {
  const timeEl = document.getElementById("clock-time");
  const secondsEl = document.getElementById("clock-seconds");
  const dateEl = document.getElementById("clock-date");
  const form = document.getElementById("search-form");
  const input = document.getElementById("search-input");
  const searchButton = document.getElementById("search-button");
  const statusEl = document.getElementById("search-status");

  const timeFormat = new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  const secondsFormat = new Intl.DateTimeFormat(undefined, {
    second: "2-digit",
  });
  const dateFormat = new Intl.DateTimeFormat(undefined, {
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
  });

  function updateClock() {
    const now = new Date();
    timeEl.textContent = timeFormat.format(now);
    secondsEl.textContent = secondsFormat.format(now);
    dateEl.textContent = dateFormat.format(now);
    dateEl.dateTime = now.toISOString();
  }

  updateClock();
  // Poll a few times per second so the displayed minute changes promptly.
  window.setInterval(updateClock, 250);

  async function runSearch(text) {
    if (!globalThis.browser || !browser.search || !browser.search.query) {
      throw new Error("The search API is unavailable in this build.");
    }
    await browser.search.query({
      text,
      disposition: "CURRENT_TAB",
    });
  }

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) {
      statusEl.textContent = "Type something to search for.";
      input.focus();
      return;
    }

    statusEl.textContent = "";
    searchButton.disabled = true;
    try {
      await runSearch(text);
    } catch (error) {
      console.error("Cat Start search failed:", error);
      statusEl.textContent =
        "Search couldn’t run. Check the default search engine and try again.";
    } finally {
      searchButton.disabled = false;
    }
  });

  input.addEventListener("input", () => {
    if (statusEl.textContent) {
      statusEl.textContent = "";
    }
  });

  // Give keyboard users immediate access to search, matching common new-tab
  // behaviour without trapping focus.
  input.focus({ preventScroll: true });
})();
