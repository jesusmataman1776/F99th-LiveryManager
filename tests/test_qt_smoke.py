"""Offline Qt authorization-state smoke tests with Windows-safe fixture cleanup."""
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
import qt_app
from discord_gate import Gate, LoginPending, AuthorizationError


class QtSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Keep the real file logger isolated from other application instances.
        self.log = logging.getLogger("f99th.qt.smoke")
        def cleanup_log():
            for handler in self.log.handlers[:]:
                self.log.removeHandler(handler)
                handler.close()
        self.addCleanup(cleanup_log)

        def isolated_logger(path):
            handler = logging.FileHandler(path, encoding="utf-8")
            self.log.addHandler(handler)
            return self.log

        state = Path(self.temp.name) / "preferences.json"
        with patch.object(qt_app, "STATE", state), patch.object(
            qt_app, "logger", side_effect=isolated_logger
        ):
            self.window = qt_app.Manager()
        self.addCleanup(self.window.close)

    def pending_gate(self):
        gate = Gate("https://auth-test.invalid")
        gate.flow = "f" * 43
        gate.proof = "p" * 43
        self.window.gate = gate
        self.window.sync()
        return gate

    def test_initial_controls_locked(self):
        w = self.window
        self.assertFalse(w.apply.isEnabled())
        self.assertFalse(w.complete.isEnabled())
        self.assertFalse(w.refresh.isEnabled())
        self.assertFalse(w.table.isEnabled())

    def test_pending_login_can_retry(self):
        w = self.window
        gate = self.pending_gate()
        w.failure(LoginPending("Complete browser login"))
        w.sync()
        self.assertTrue(w.complete.isEnabled())
        self.assertTrue(gate.flow)
        self.assertFalse(w.apply.isEnabled())

    def test_failure_clears_authorization_and_catalog(self):
        w = self.window
        gate = self.pending_gate()
        gate.token = "s" * 64
        w.logged_in({"discord_id": "42"})
        w.sync()
        self.assertTrue(w.refresh.isEnabled())
        w.failure(AuthorizationError("Denied"))
        w.sync()
        self.assertFalse(w.refresh.isEnabled())
        self.assertFalse(w.complete.isEnabled())
        self.assertFalse(w.apply.isEnabled())
        self.assertIsNone(gate.token)
        self.assertIsNone(gate.flow)
        self.assertIsNone(w.catalog)

    def test_signout_clears_pending_flow(self):
        w = self.window
        gate = self.pending_gate()
        w.signout()
        self.assertIsNone(w.gate)
        self.assertIsNone(gate.flow)
        self.assertFalse(w.complete.isEnabled())
