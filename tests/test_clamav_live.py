"""Opt-in development check. Use only the trusted local ClamAV installation."""
import hashlib
import os
import subprocess
import unittest
from unittest.mock import patch

import test_secure_distribution as distribution
from quarantine_inspect import ClamAV, ScanBlocked, inspect_upload


@unittest.skipUnless(os.getenv("F99TH_TEST_CLAMSCAN") or os.getenv("F99TH_TEST_DATABASE"),
                     "live ClamAV qualification requires explicit paths")
class LiveClamAV(unittest.TestCase):
    def test_publication_gate(self):
        fixture = distribution.StoreTests("test_scan_failure_cannot_approve")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        exe = os.environ["F99TH_TEST_CLAMSCAN"]
        db = os.environ["F99TH_TEST_DATABASE"]
        initial = fixture.catalog()

        def blocked(reason):
            with self.assertRaisesRegex(ScanBlocked, "^" + reason + "$"):
                fixture.approve()
            self.assertEqual(fixture.catalog(), initial)
            self.assertEqual(list(fixture.store.packages.iterdir()), [])

        empty = fixture.base / "empty"
        empty.mkdir()
        fixture.scan = ClamAV(exe, empty)
        blocked("scanner_error")
        fixture.scan = ClamAV(exe, db, timeout=0.001)
        blocked("scanner_unavailable")

        fixture.scan = ClamAV(exe, db)
        report = inspect_upload(fixture.q, fixture.w, fixture.uid, fixture.scan)
        self.assertEqual(report["files_scanned"], 2)
        self.assertFalse(report["publication_authorized"])
        self.assertEqual(fixture.catalog(), initial)

        # Only this synthetic ZIP matches. Never modify the installed database.
        test_db = fixture.base / "fixture.hsb"
        digest = hashlib.sha256(fixture.data).hexdigest()
        test_db.write_text(f"{digest}:{len(fixture.data)}:F99th.TestFixture\n", encoding="ascii", newline="\n")
        run = subprocess.run

        def detect(args, **kwargs):
            args = list(args)
            self.assertEqual(args[1], "--database=" + str(fixture.scan.database))
            # Use a standalone fixture database, which has no CVD timestamp.
            args[1] = "--database=" + str(test_db)
            args.remove("--official-db-only=yes")
            args.remove("--fail-if-cvd-older-than=2")
            result = run(args, **kwargs)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"F99th.TestFixture", result.stdout)
            return result

        with patch("quarantine_inspect.subprocess.run", side_effect=detect):
            blocked("scanner_alert")

        # Restore the unmodified scanner for the same ZIP and ephemeral store.
        fixture.approve()
        self.assertEqual(fixture.catalog()["revision"], 1)
        self.assertEqual(len(list(fixture.store.packages.iterdir())), 1)
