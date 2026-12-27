/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

"use strict";

(() => {
  const NOTES_KEY = "catToolsNotes";
  const SETTINGS_KEY = "catToolsSiteSettings";
  const NOTE_LIMIT = 4000;

  const siteLabelEl = document.getElementById("site-label");
  const unsupportedEl = document.getElementById("unsupported");
  const toolsEl = document.getElementById("tools");
  const noteEl = document.getElementById("site-note");
  const countEl = document.getElementById("note-count");
  const saveButton = document.getElementById("save-note");
  const hideAdsEl = document.getElementById("hide-ads");
  const statusEl = document.getElementById("status");

  let currentOrigin = null;
  let statusTimer = 0;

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

  function setStatus(message, tone = "ok") {
    window.clearTimeout(statusTimer);
    statusEl.textContent = message;
    if (tone === "ok") {
      delete statusEl.dataset.tone;
    } else {
      statusEl.dataset.tone = tone;
    }
    if (tone === "ok" && message) {
      statusTimer = window.setTimeout(() => {
        statusEl.textContent = "";
        delete statusEl.dataset.tone;
      }, 2600);
    }
  }

  function updateCount() {
    countEl.textContent = `${noteEl.value.length} / ${NOTE_LIMIT}`;
  }

  async function activeTab() {
    const tabs = await browser.tabs.query({ active: true, currentWindow: true });
    return tabs[0] || null;
  }

  async function init() {
    const tab = await activeTab();
    currentOrigin = pageOrigin(tab?.url || "");
    updateCount();

    if (!currentOrigin) {
      siteLabelEl.textContent = tab?.url ? "This page is not a website" : "No active website";
      unsupportedEl.hidden = false;
      toolsEl.hidden = true;
      return;
    }

    siteLabelEl.textContent = currentOrigin;
    toolsEl.hidden = false;
    unsupportedEl.hidden = true;

    const stored = await browser.storage.local.get([NOTES_KEY, SETTINGS_KEY]);
    const notes = stored[NOTES_KEY] || {};
    const settings = stored[SETTINGS_KEY] || {};

    noteEl.value = typeof notes[currentOrigin] === "string" ? notes[currentOrigin] : "";
    hideAdsEl.checked = settings[currentOrigin]?.hideAds !== false;
    updateCount();
  }

  async function saveNote() {
    if (!currentOrigin) {
      return;
    }
    saveButton.disabled = true;
    try {
      const stored = await browser.storage.local.get(NOTES_KEY);
      const notes = { ...(stored[NOTES_KEY] || {}) };
      const text = noteEl.value;
      if (text.trim() === "") {
        delete notes[currentOrigin];
        setStatus("Note cleared for this site.");
      } else {
        notes[currentOrigin] = text;
        setStatus("Note saved on this device.");
      }
      await browser.storage.local.set({ [NOTES_KEY]: notes });
    } catch (error) {
      console.error("Cat Tools could not save the note:", error);
      setStatus("Couldn’t save the note. Please try again.", "error");
    } finally {
      saveButton.disabled = false;
    }
  }

  async function saveAdSetting() {
    if (!currentOrigin) {
      return;
    }
    const enabled = hideAdsEl.checked;
    try {
      const stored = await browser.storage.local.get(SETTINGS_KEY);
      const settings = { ...(stored[SETTINGS_KEY] || {}) };
      settings[currentOrigin] = { ...(settings[currentOrigin] || {}), hideAds: enabled };
      await browser.storage.local.set({ [SETTINGS_KEY]: settings });
      setStatus(enabled ? "Ad hiding on for this site." : "Ad hiding off for this site.");
    } catch (error) {
      console.error("Cat Tools could not save ad hiding setting:", error);
      hideAdsEl.checked = !enabled;
      setStatus("Couldn’t update ad hiding. Please try again.", "error");
    }
  }

  noteEl.addEventListener("input", () => {
    updateCount();
    if (statusEl.textContent) {
      setStatus("", "info");
    }
  });

  saveButton.addEventListener("click", saveNote);
  hideAdsEl.addEventListener("change", saveAdSetting);

  noteEl.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      saveNote();
    }
  });

  init().catch(error => {
    console.error("Cat Tools popup failed to initialize:", error);
    siteLabelEl.textContent = "Cat Tools unavailable";
    unsupportedEl.hidden = false;
    toolsEl.hidden = true;
  });
})();
