"""Offline Qt authorization-state smoke tests with Windows-safe fixture cleanup."""
import hashlib
import io
import logging
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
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


    def gallery_catalog(self, version="1.0.0"):
        catalog = self.catalog(version)
        aircraft = catalog["aircraft"][0]
        images = {}
        previews = []
        for index, color in enumerate(("navy", "red"), 1):
            item = {"index": index}
            for kind, size in (("full", (480, 320)), ("thumb", (120, 80))):
                buf = io.BytesIO()
                Image.new("RGB", size, color).save(buf, format="JPEG")
                raw = buf.getvalue()
                images[index, kind] = raw
                item[kind] = {"sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}
            previews.append(item)
        first = aircraft["packages"][0]
        first.update(name="Jet <alpha>", creator="42", description="<b>First</b>", previews=previews)
        aircraft["packages"].append(
            dict(first, package_id="second", file_id="fixture-2", description="Second")
        )
        return catalog, images

    def wait_for_worker(self):
        end = time.monotonic() + 5
        while self.window.worker is not None and time.monotonic() < end:
            QTest.qWait(10)
        self.assertIsNone(self.window.worker)

    def test_gallery_draws_screenshots_and_installs_selected_card(self):
        w = self.ready()
        w.show()
        catalog, images = self.gallery_catalog()
        w.render(catalog)
        with patch.object(qt_app, "remote_catalog", return_value=catalog), patch.object(
            qt_app, "fetch_preview", side_effect=lambda _gate, _p, index, kind: images[index, kind]
        ) as fetch:
            w.open_gallery()
            self.wait_for_worker()
            dialog = w.gallery_dialog
            self.assertIn("hornet / Jet <alpha> / 1.0.0", dialog.details.text())
            self.assertIn("Creator Discord ID: 42", dialog.details.text())
            self.assertIn("<b>First</b>", dialog.details.text())
            self.assertEqual(dialog.details.textFormat(), Qt.PlainText)
            self.assertFalse(dialog.photo.pixmap().isNull())
            first = dialog.photo.pixmap().toImage()
            second_thumbnail = dialog.thumbnails.itemAt(1).widget()
            self.assertFalse(second_thumbnail.icon().isNull())
            second_thumbnail.click()
            self.assertNotEqual(dialog.photo.pixmap().toImage(), first)
            dialog.picker.setCurrentIndex(1)
            self.wait_for_worker()
            self.assertIn("Second", dialog.details.text())
            self.assertEqual(fetch.call_count, 8)
            with patch.object(w, "apply_updates") as apply:
                dialog.install.click()
                apply.assert_called_once_with(("hornet", "second"))
            self.assertIsNone(w.gallery_dialog)

    def test_gallery_cache_rechecks_authorization_and_catalog(self):
        w = self.ready()
        catalog, images = self.gallery_catalog()
        w.render(catalog)
        with patch.object(qt_app, "remote_catalog", return_value=catalog) as latest, patch.object(
            qt_app, "fetch_preview", side_effect=lambda _gate, _p, index, kind: images[index, kind]
        ) as fetch, patch.object(w, "task", side_effect=lambda fn, done: done(fn())):
            w.open_gallery()
            w.gallery_dialog.reject()
            w.open_gallery()
            self.assertEqual(fetch.call_count, 4)
            self.assertEqual(w.gate.check.call_count, 2)
            self.assertEqual(latest.call_count, 2)
            w.gallery_dialog.reject()
            updated, _ = self.gallery_catalog("1.1.0")
            updated["revision"] = 2
            latest.return_value = updated
            w.open_gallery()
            self.assertEqual(w.catalog["revision"], 2)
            self.assertFalse(w.gallery_cache)
            self.assertIsNone(w.gallery_dialog)
            self.assertEqual(fetch.call_count, 4)

    def test_gallery_denial_clears_open_image_and_cache(self):
        w = self.ready()
        catalog, images = self.gallery_catalog()
        w.render(catalog)
        with patch.object(qt_app, "remote_catalog", return_value=catalog), patch.object(
            qt_app, "fetch_preview", side_effect=lambda _gate, _p, index, kind: images[index, kind]
        ):
            w.open_gallery()
            self.wait_for_worker()
            self.assertTrue(w.gallery_cache)
            w.gate.check.side_effect = AuthorizationError("Role no longer assigned")
            w.gallery_dialog.picker.setCurrentIndex(1)
            self.wait_for_worker()
            self.assertIsNone(w.gallery_dialog)
            self.assertFalse(w.gallery_cache)
            self.assertFalse(w.gallery.isEnabled())

    def test_catalog_poll_updates_publication_without_installing(self):
        w = self.ready()
        w.logged_in({"discord_id": "42"})
        self.assertTrue(w.catalog_timer.isActive())
        updated, _ = self.gallery_catalog("1.1.0")
        updated["revision"] = 2
        with patch.object(qt_app, "remote_catalog", return_value=updated), patch.object(
            qt_app, "install"
        ) as install:
            w.catalog_timer.timeout.emit()
            self.wait_for_worker()
            install.assert_not_called()
        self.assertEqual(w.catalog["revision"], 2)
        self.assertTrue(w.gallery.isEnabled())
        w.reset_auth()
        self.assertFalse(w.catalog_timer.isActive())

    def test_install_all_uses_all_eligible_without_changing_selection(self):
        w = self.ready()
        catalog, _ = self.gallery_catalog()
        w.render(catalog)
        self.assertTrue(w.apply_all.isEnabled())
        self.assertFalse(w.rows["hornet"].isChecked())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), patch.object(
            qt_app, "check_dcs"
        ), patch.object(qt_app, "remote_catalog", return_value=catalog), patch.object(
            qt_app, "install", return_value="Installed fixture"
        ) as install, patch.object(w, "task", side_effect=lambda fn, done: done(fn())):
            w.apply_all.click()
        self.assertEqual([call.args[1]["package_id"] for call in install.call_args_list], ["demo", "second"])
        self.assertTrue(all(call.kwargs["exclude_previews"] for call in install.call_args_list))
        self.assertFalse(w.rows["hornet"].isChecked())


    def test_gallery_allows_selecting_release_without_screenshots(self):
        w = self.ready()
        with patch.object(qt_app, "remote_catalog", return_value=w.catalog), patch.object(
            qt_app, "fetch_preview"
        ) as fetch, patch.object(w, "task", side_effect=lambda fn, done: done(fn())):
            w.open_gallery()
            dialog = w.gallery_dialog
            self.assertEqual(dialog.photo.text(), "No screenshots published")
            self.assertTrue(dialog.install.isEnabled())
            dialog.reject()
            fetch.assert_not_called()
