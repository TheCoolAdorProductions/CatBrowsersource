#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Tests for the Cat Browser HTTPS manifest updater.

Run with:
    python3 -m unittest discover -s catbrowser/updater/tests -v
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import http.server
import ipaddress
import json
import os
import ssl
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1])
)
import catbrowser_update as updater  # noqa: E402


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = "CatTestServer/1"

    def log_message(self, *args):  # silence test output
        pass

    def do_GET(self):
        self.server.requests.append(self.path)
        route = self.server.routes.get(self.path)
        if route is None:
            self.send_error(404)
            return
        status, headers, body = route
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        if "Content-Length" not in headers:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class UpdaterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        root = Path(cls.tempdir.name)
        cls.cert_path = root / "cert.pem"
        key_path = root / "key.pem"
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name(
            [x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]
        )
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(
                x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
                ),
                critical=False,
            )
            .add_extension(
                x509.BasicConstraints(ca=True, path_length=None), critical=True
            )
            .sign(key, hashes.SHA256())
        )
        cls.cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ctx.load_cert_chain(cls.cert_path, key_path)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.server.routes = {}
        cls.server.requests = []
        cls.server.socket = server_ctx.wrap_socket(
            cls.server.socket, server_side=True
        )
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True
        )
        cls.thread.start()
        cls.base = f"https://127.0.0.1:{cls.server.server_address[1]}"
        cls.client_ctx = ssl.create_default_context(cafile=str(cls.cert_path))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.tempdir.cleanup()

    def setUp(self):
        self.server.routes = {}
        self.server.requests = []
        self.out = tempfile.TemporaryDirectory()
        self.out_dir = Path(self.out.name) / "downloads"
        self.state_path = Path(self.out.name) / "state.json"
        self.artifact = b"verified cat browser artifact bytes\n" * 10

    def tearDown(self):
        self.out.cleanup()

    def _manifest(self, **overrides):
        manifest = {
            "schema": 1,
            "product": "Cat Browser",
            "version": "162.0.2-1",
            "sequence": 2,
            "filename": "CatBrowser-162.0.2-1-x86_64.AppImage",
            "url": f"{self.base}/artifact.AppImage",
            "size": len(self.artifact),
            "sha256": hashlib.sha256(self.artifact).hexdigest(),
        }
        manifest.update(overrides)
        return manifest

    def _serve_update(self, manifest, *, manifest_path="/manifest.json",
                      artifact_path="/artifact.AppImage",
                      artifact_bytes=None, raw_manifest=None):
        if raw_manifest is None:
            raw_manifest = json.dumps(manifest, sort_keys=True).encode("utf-8")
        server_artifact = (
            self.artifact if artifact_bytes is None else artifact_bytes
        )
        self.server.routes[manifest_path] = (
            200,
            {"Content-Type": "application/json"},
            raw_manifest,
        )
        self.server.routes[artifact_path] = (
            200,
            {"Content-Type": "application/octet-stream"},
            server_artifact,
        )
        return self.base + manifest_path

    def _download(self, manifest_url, **kwargs):
        params = dict(
            current_version="162.0.1-1",
            current_sequence=1,
            state_file=self.state_path,
            ssl_context=self.client_ctx,
            timeout=10,
        )
        params.update(kwargs)
        return updater.download_update(
            manifest_url, self.out_dir, **params
        )

    def test_valid_update_and_state_upgrade(self):
        manifest_url = self._serve_update(self._manifest())
        result = self._download(manifest_url)
        self.assertEqual(
            result, self.out_dir / "CatBrowser-162.0.2-1-x86_64.AppImage"
        )
        self.assertEqual(result.read_bytes(), self.artifact)
        self.assertTrue(os.access(result, os.X_OK))
        self.assertEqual(
            self.server.requests, ["/manifest.json", "/artifact.AppImage"]
        )
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["version"], "162.0.2-1")
        self.assertEqual(state["sequence"], 2)

        # Same manifest must now be rejected as non-increasing,
        # even without explicit --current-version/--current-sequence.
        with self.assertRaisesRegex(updater.UpdateError, "downgrade|same"):
            self._download(
                manifest_url, current_version=None, current_sequence=None
            )

        next_artifact = b"newer artifact\n"
        self.artifact = next_artifact
        next_url = self._serve_update(
            self._manifest(
                version="162.0.3-1",
                sequence=3,
                url=f"{self.base}/artifact2.AppImage",
            ),
            artifact_path="/artifact2.AppImage",
        )
        self.server.routes["/artifact2.AppImage"] = (
            200,
            {"Content-Type": "application/octet-stream"},
            next_artifact,
        )
        result2 = self._download(
            next_url, current_version=None, current_sequence=None
        )
        self.assertEqual(result2.read_bytes(), next_artifact)
        state2 = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(state2["sequence"], 3)

    def test_rejects_non_https_schemes(self):
        with self.assertRaisesRegex(updater.UpdateError, "non-HTTPS"):
            self._download("http://127.0.0.1/manifest.json")
        self.assertEqual(self.server.requests, [])
        # A manifest advertising an HTTP payload is rejected too.
        manifest = self._manifest(url="http://127.0.0.1/artifact.AppImage")
        manifest_url = self._serve_update(manifest)
        with self.assertRaisesRegex(updater.UpdateError, "non-HTTPS"):
            self._download(manifest_url)
        self.assertEqual(list(self.out_dir.glob("*")), [])

    def test_rejects_https_redirect_to_http(self):
        self.server.routes["/redirect.json"] = (
            302,
            {"Location": f"http://127.0.0.1:{self.server.server_address[1]}/manifest.json"},
            b"",
        )
        with self.assertRaisesRegex(updater.UpdateError, "non-HTTPS"):
            self._download(self.base + "/redirect.json")

    def test_rejects_invalid_json_manifest(self):
        manifest_url = self._serve_update(
            None, raw_manifest=b"{not valid json"
        )
        with self.assertRaisesRegex(updater.UpdateError, "valid UTF-8 JSON"):
            self._download(manifest_url)

    def test_cli_refuses_non_https_before_network(self):
        self._serve_update(self._manifest())
        stderr = []
        with contextlib.redirect_stderr(
            type("S", (), {"write": lambda s, x: stderr.append(x)})()
        ):
            rc = updater.main(
                [
                    "--manifest-url",
                    "http://127.0.0.1/manifest.json",
                    "--output-dir",
                    str(self.out_dir),
                    "--current-version",
                    "162.0.1-1",
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("non-HTTPS", "".join(stderr))
        self.assertEqual(self.server.requests, [])

    def test_rejects_payload_hash_mismatch(self):
        manifest_url = self._serve_update(
            self._manifest(sha256="0" * 64)
        )
        with self.assertRaisesRegex(updater.UpdateError, "SHA-256"):
            self._download(manifest_url)
        self.assertEqual(list(self.out_dir.glob("*")), [])

    def test_rejects_payload_size_mismatch(self):
        manifest_url = self._serve_update(
            self._manifest(size=len(self.artifact) + 1)
        )
        with self.assertRaisesRegex(updater.UpdateError, "size|Content-Length"):
            self._download(manifest_url)
        self.assertEqual(list(self.out_dir.glob("*")), [])

    def test_rejects_downgrade_and_equal_versions(self):
        equal_url = self._serve_update(
            self._manifest(version="162.0.1-1", sequence=2)
        )
        with self.assertRaisesRegex(updater.UpdateError, "downgrade|same version"):
            self._download(equal_url)
        older_url = self._serve_update(
            self._manifest(version="161.0.0-1", sequence=3)
        )
        with self.assertRaisesRegex(updater.UpdateError, "downgrade|same version"):
            self._download(older_url)
        same_seq_url = self._serve_update(
            self._manifest(version="162.0.3-1", sequence=1)
        )
        with self.assertRaisesRegex(updater.UpdateError, "sequence"):
            self._download(same_seq_url)
        # Refuses with no baseline at all.
        good_url = self._serve_update(self._manifest())
        with self.assertRaisesRegex(updater.UpdateError, "without an installed"):
            updater.download_update(
                good_url,
                self.out_dir,
                state_file=self.state_path,
                ssl_context=self.client_ctx,
                timeout=10,
            )

    def test_rejects_unsafe_or_invalid_manifest_fields(self):
        cases = [
            ("filename", "filename", "../evil.AppImage"),
            ("filename", "filename", "/tmp/evil.AppImage"),
            ("product", "product", "Other Browser"),
            ("schema", "schema", 2),
            ("sequence", "sequence", 0),
            ("size", "size", -1),
            ("sha256", "sha256", "xyz"),
            ("version", "version", "bad version"),
            ("url", "url", "http://127.0.0.1/artifact.AppImage"),
        ]
        for name, field, value in cases:
            with self.subTest(name=name, value=value):
                url = self._serve_update(self._manifest(**{field: value}))
                with self.assertRaises(updater.UpdateError):
                    self._download(url)

    def test_rejects_malformed_state_file(self):
        self.state_path.write_text("{not json", encoding="utf-8")
        url = self._serve_update(self._manifest())
        with self.assertRaisesRegex(updater.UpdateError, "state"):
            self._download(url, current_version=None, current_sequence=None)


if __name__ == "__main__":
    unittest.main()
