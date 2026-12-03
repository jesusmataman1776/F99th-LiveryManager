"""Exercise persistent Manager trust with temporary state and signing keys."""
import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from discord_gate import Gate
from secure_client import record_catalog, remote_catalog
from secure_store import sign_catalog
from test_secure_distribution import template


class CatalogTrustTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.public_path = self.root / "public.pem"
        self.key = Ed25519PrivateKey.generate()
        self.provision_key(self.key)
        environment = patch.dict(os.environ, {
            "LOCALAPPDATA": str(self.root),
            "F99TH_CATALOG_PUBLIC_KEY": str(self.public_path),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def provision_key(self, key):
        self.public_path.write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))

    @staticmethod
    def gate(origin="https://catalog-test.invalid"):
        gate = Gate(origin)
        gate.token = "t" * 64
        return gate

    def refresh(self, revision, *, gate=None, name="Hornet", key=None, now=1000):
        catalog = template()
        catalog["revision"] = revision
        catalog["aircraft"][0]["name"] = name
        envelope = sign_catalog(catalog, key or self.key, now=now)

        class CatalogResponse:
            def iter_content(self, chunk_size):
                yield json.dumps(envelope).encode()

        @contextmanager
        def mocked_response(*args):
            yield CatalogResponse()

        with patch("secure_client.response", mocked_response), patch("secure_store.time.time", return_value=now):
            return remote_catalog(gate or self.gate())

    def test_accepts_renewal_and_rejects_rollback_and_conflict_after_new_login(self):
        self.assertEqual(self.refresh(2)["revision"], 2)
        self.assertEqual(self.refresh(2, now=1000 + 86400)["revision"], 2)
        with self.assertRaisesRegex(ValueError, "rollback"):
            self.refresh(1, gate=self.gate("https://CATALOG-test.invalid:443"))
        with self.assertRaisesRegex(ValueError, "revision reused"):
            self.refresh(2, name="Changed catalog")
        self.assertEqual(self.refresh(3)["revision"], 3)

    def test_key_replacement_preserves_origin_checkpoint(self):
        self.refresh(5)
        replacement = Ed25519PrivateKey.generate()
        with self.assertRaises(InvalidSignature):
            self.refresh(10, key=replacement)
        self.provision_key(replacement)
        with self.assertRaisesRegex(ValueError, "rollback"):
            self.refresh(4, key=replacement)
        self.assertEqual(self.refresh(5, key=replacement)["revision"], 5)
        self.assertEqual(self.refresh(1, key=replacement, gate=self.gate("https://second-test.invalid"))["revision"], 1)

    def test_state_failure_blocks_catalog(self):
        self.refresh(5)
        checkpoint = self.root / "F99th" / "LiveryManager" / "catalog-trust.sqlite3"
        checkpoint.write_bytes(b"invalid local state")
        with self.assertRaises(sqlite3.DatabaseError):
            self.refresh(6)
        self.assertEqual(checkpoint.read_bytes(), b"invalid local state")

    def test_concurrent_updates_keep_the_highest_revision(self):
        ready = Barrier(2)

        def write(revision, fingerprint):
            ready.wait(timeout=10)
            try:
                record_catalog("test.invalid:443", revision, fingerprint)
            except ValueError as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=2) as executor:
            old = executor.submit(write, 1, "a" * 64)
            new = executor.submit(write, 2, "b" * 64)
            self.assertIsNone(new.result())
            self.assertIn(old.result(), (None, "Catalog rollback"))
        with self.assertRaisesRegex(ValueError, "rollback"):
            record_catalog("test.invalid:443", 1, "a" * 64)
        record_catalog("test.invalid:443", 2, "b" * 64)
