"""Offline Qt authorization-state smoke tests with Windows-safe fixture cleanup."""
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox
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

    def catalog(self, version="1.0.0"):
        def aircraft(key, enabled):
            return {"aircraft_id": key, "name": key, "visible": True,
                    "enabled": enabled, "targets_verified": enabled,
                    "install_targets": ["FA-18C_hornet"],
                    "packages": [{"package_id": "demo", "file_id": "fixture",
                                  "version": version, "sha256": "a"*64,
                                  "size_bytes": 100, "install_target": "FA-18C_hornet"}] if enabled else []}
        return {"revision": 1, "aircraft": [aircraft("hornet", True), aircraft("unreleased", False)]}

    def ready(self):
        w = self.window
        profile = Path(self.temp.name) / "DCS"
        (profile / "Config").mkdir(parents=True)
        w.profile = str(profile)
        w.gate = Mock()
        w.authorized = True
        w.render(self.catalog())
        return w

    def test_install_requires_actionable_selection(self):
        w = self.ready()
        self.assertFalse(w.apply.isEnabled())
        w.rows["unreleased"].setChecked(True)
        self.assertFalse(w.apply.isEnabled())
        w.rows["hornet"].setChecked(True)
        self.assertTrue(w.apply.isEnabled())
        w.rows["hornet"].setChecked(False)
        self.assertFalse(w.apply.isEnabled())

    def test_refresh_retains_selection(self):
        w = self.ready()
        w.rows["hornet"].setChecked(True)
        with patch.object(qt_app, "remote_catalog", return_value=self.catalog()), patch.object(
            w, "task", side_effect=lambda fn,done: done(fn())
        ):
            w.refresh_catalog()
        self.assertTrue(w.rows["hornet"].isChecked())
        self.assertTrue(w.apply.isEnabled())
        w.gate.check.assert_called_once()

    def test_changed_plan_is_not_installed(self):
        w = self.ready()
        w.rows["hornet"].setChecked(True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), patch.object(
            qt_app, "check_dcs"
        ), patch.object(qt_app, "remote_catalog", return_value=self.catalog("1.1.0")), patch.object(
            qt_app, "install"
        ) as install, patch.object(w, "task", side_effect=lambda fn,done: fn()):
            with self.assertRaisesRegex(RuntimeError, "plan changed"):
                w.apply_updates()
        install.assert_not_called()

    def test_confirmed_plan_rechecks_authorization(self):
        w = self.ready()
        w.rows["hornet"].setChecked(True)
        w.rows["unreleased"].setChecked(True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), patch.object(
            qt_app, "check_dcs"
        ) as guard, patch.object(qt_app, "remote_catalog", return_value=self.catalog()), patch.object(
            qt_app, "install", return_value="Installed fixture"
        ) as install, patch.object(w, "task", side_effect=lambda fn,done: done(fn())):
            w.apply_updates()
        guard.assert_called_once()
        install.assert_called_once()
        self.assertEqual(install.call_args.args[0]["aircraft_id"], "hornet")
        self.assertEqual(w.gate.check.call_count, 2)

    def test_cancel_does_not_start_installation(self):
        w = self.ready()
        w.rows["hornet"].setChecked(True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No), patch.object(w, "task") as task:
            w.apply_updates()
        task.assert_not_called()

    def test_locked_refresh_does_not_start_network_operation(self):
        w = self.window
        with patch.object(w, "task") as task:
            w.refresh_catalog()
        task.assert_not_called()

    def test_gallery_direct_install_only_selected_package(self):
        w=self.ready()
        data=self.catalog()
        a=data["aircraft"][0]
        a["packages"].append(dict(a["packages"][0],package_id="second"))
        w.render(data)
        with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes),patch.object(
            qt_app,"check_dcs"
        ),patch.object(qt_app,"remote_catalog",return_value=data),patch.object(
            qt_app,"install",return_value="Installed fixture"
        ) as install,patch.object(w,"task",side_effect=lambda fn,done:done(fn())):
            w.apply_updates(("hornet","second"))
        install.assert_called_once()
        self.assertEqual(install.call_args.args[1]["package_id"],"second")
