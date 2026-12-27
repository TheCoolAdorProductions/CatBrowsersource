#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Tests for the transactional overlay apply/rollback helper."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import apply_overlay as overlay_tool  # noqa: E402


class ApplyOverlayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.source = root / "source"
        self.overlay = root / "overlay"
        self.state = root / "state"
        (self.source / "dir").mkdir(parents=True)
        (self.overlay / "dir").mkdir(parents=True)
        (self.source / "keep.txt").write_text("untouched\n")
        (self.source / "replace.txt").write_text("original\n")
        (self.source / "run.sh").write_text("old script\n")
        os.chmod(self.source / "run.sh", 0o644)
        (self.overlay / "replace.txt").write_text("overlay\n")
        (self.overlay / "run.sh").write_text("new script\n")
        os.chmod(self.overlay / "run.sh", 0o755)
        (self.overlay / "dir" / "added.txt").write_text("added\n")
        (self.overlay / "new" / "deep").mkdir(parents=True)
        (self.overlay / "new" / "deep" / "file.txt").write_text("new\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_apply_then_rollback_restores_exact_state(self):
        active, count = overlay_tool.apply_overlay(
            self.source, self.overlay, self.state
        )
        self.assertEqual(count, 4)
        self.assertTrue(active.is_dir())
        self.assertEqual(
            (self.source / "replace.txt").read_text(), "overlay\n"
        )
        self.assertEqual((self.source / "run.sh").read_text(), "new script\n")
        self.assertTrue(os.access(self.source / "run.sh", os.X_OK))
        self.assertEqual(
            (self.source / "new" / "deep" / "file.txt").read_text(), "new\n"
        )
        manifest = json.loads((active / "manifest.json").read_text())
        by_path = {entry["path"]: entry for entry in manifest["files"]}
        self.assertTrue(by_path["replace.txt"]["existed"])
        self.assertFalse(by_path["dir/added.txt"]["existed"])
        self.assertIn("new/deep", manifest["created_dirs"])

        # Double apply is refused without touching backup state.
        with self.assertRaisesRegex(overlay_tool.OverlayError, "already applied"):
            overlay_tool.apply_overlay(self.source, self.overlay, self.state)

        restored = overlay_tool.rollback_overlay(self.source, self.state)
        self.assertEqual(restored, 4)
        self.assertEqual(
            (self.source / "replace.txt").read_text(), "original\n"
        )
        self.assertEqual((self.source / "run.sh").read_text(), "old script\n")
        self.assertFalse(os.access(self.source / "run.sh", os.X_OK))
        self.assertEqual((self.source / "keep.txt").read_text(), "untouched\n")
        self.assertFalse((self.source / "dir" / "added.txt").exists())
        self.assertFalse((self.source / "new").exists())
        self.assertIsNone(overlay_tool.status(self.state))

    def test_existing_manifest_files_are_backed_up(self):
        (self.source / "jar.mn").write_text("original jar manifest\n")
        (self.overlay / "jar.mn").write_text("overlay jar manifest\n")
        active, _ = overlay_tool.apply_overlay(
            self.source, self.overlay, self.state
        )
        manifest = json.loads((active / "manifest.json").read_text())
        entry = next(
            item for item in manifest["files"] if item["path"] == "jar.mn"
        )
        backup = active / entry["backup"]
        self.assertEqual(backup.read_text(), "original jar manifest\n")
        self.assertEqual(
            (self.source / "jar.mn").read_text(), "overlay jar manifest\n"
        )
        overlay_tool.rollback_overlay(self.source, self.state)
        self.assertEqual(
            (self.source / "jar.mn").read_text(), "original jar manifest\n"
        )

    def test_symlink_destination_is_rejected_before_changes(self):
        outside = Path(self.tmp.name) / "outside.txt"
        outside.write_text("outside\n")
        os.symlink(outside, self.source / "linked.txt")
        (self.overlay / "linked.txt").write_text("overwritten\n")
        with self.assertRaisesRegex(overlay_tool.OverlayError, "symlink"):
            overlay_tool.apply_overlay(self.source, self.overlay, self.state)
        self.assertEqual(outside.read_text(), "outside\n")
        self.assertEqual(
            (self.source / "replace.txt").read_text(), "original\n"
        )
        self.assertIsNone(overlay_tool.status(self.state))

    def test_failure_mid_apply_rolls_back_previous_files(self):
        original_atomic_copy = overlay_tool._atomic_copy
        calls = {"n": 0}

        def flaky_copy(src, dest, mode, *, verify_sha=None):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated disk failure")
            return original_atomic_copy(src, dest, mode, verify_sha=verify_sha)

        with mock.patch.object(overlay_tool, "_atomic_copy", side_effect=flaky_copy):
            with self.assertRaisesRegex(
                overlay_tool.OverlayError, "simulated disk failure"
            ):
                overlay_tool.apply_overlay(self.source, self.overlay, self.state)
        self.assertGreaterEqual(calls["n"], 2)
        self.assertEqual(
            (self.source / "replace.txt").read_text(), "original\n"
        )
        self.assertEqual((self.source / "run.sh").read_text(), "old script\n")
        self.assertEqual(
            stat.S_IMODE((self.source / "run.sh").stat().st_mode), 0o644
        )
        self.assertFalse((self.source / "new").exists())
        self.assertIsNone(overlay_tool.status(self.state))
        transactions = [p for p in self.state.iterdir() if p.name.startswith("tx-")]
        self.assertEqual(transactions, [])

    def test_rollback_refuses_wrong_source_dir(self):
        overlay_tool.apply_overlay(self.source, self.overlay, self.state)
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        with self.assertRaisesRegex(overlay_tool.OverlayError, "different source"):
            overlay_tool.rollback_overlay(other, self.state)
        self.assertIsNotNone(overlay_tool.status(self.state))


if __name__ == "__main__":
    unittest.main()
