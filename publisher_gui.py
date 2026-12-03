"""Qt Publisher for individual liveries in the public F99th Drive catalog."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from app import STATE
from publisher import prepare
from publisher_drive import catalog, connect, publish
from qt_app import Worker
from updater import logger


class Publisher(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("F99th Livery Publisher | v0.4.0")
        self.resize(950, 625)
        self.service = self.data = self.release = self.worker = None
        self.log = logger(STATE.parent.parent / "Publisher" / "publication.log")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        heading = QLabel("F99TH  /  LIVERY PUBLISHER")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        layout.addWidget(QLabel("FLIGHT OPERATIONS  •  BUILD 0.4.0"))
        layout.addSpacing(10)
        toolbar = QHBoxLayout()
        self.connect_button = self.button("Connect Google Drive", "Choose a Google Desktop OAuth client JSON file and sign in as a catalog editor.", self.connect_drive)
        self.refresh_button = self.button("Refresh catalog", "Read the current catalog and verified aircraft destinations from Drive.", self.refresh_catalog)
        toolbar.addWidget(self.connect_button)
        toolbar.addWidget(self.refresh_button)
        layout.addLayout(toolbar)

        form = QFormLayout()
        self.aircraft = QComboBox()
        self.aircraft.setToolTip("Choose the aircraft. Its catalog entry sets the Drive upload folder.")
        self.target = QComboBox()
        self.target.setToolTip("Choose a verified DCS installation folder for this aircraft.")
        self.package = QLineEdit()
        self.package.setPlaceholderText("f99th-hornet-general")
        self.package.setToolTip("Use a stable ID for this skin. Keep the same ID when updating it.")
        self.name = QLineEdit()
        self.name.setToolTip("Name that appears under the aircraft in the Manager.")
        self.version = QLineEdit("1.0.0")
        self.version.setToolTip("Use major.minor.patch. An existing package requires a newer version.")
        self.source = QLineEdit()
        self.source.setReadOnly(True)
        self.source.setToolTip("Select the individual livery folder containing description.lua.")
        self.output = QLineEdit(str(Path.home() / "Downloads" / "F99th-Livery-Releases"))
        self.output.setToolTip("Destination for the ZIP, release draft, and catalog backups.")
        self.notes = QPlainTextEdit()
        self.notes.setMaximumHeight(88)
        self.notes.setToolTip("Describe this livery or what changed in this version.")
        self.form_fields = [self.aircraft, self.target, self.package, self.name, self.version, self.source, self.output, self.notes]
        form.addRow("Aircraft", self.aircraft)
        form.addRow("DCS target", self.target)
        form.addRow("Package ID", self.package)
        form.addRow("Livery display name", self.name)
        form.addRow("Version", self.version)
        form.addRow("Livery folder", self.directory_row(self.source, "Choose individual livery folder"))
        form.addRow("Output folder", self.directory_row(self.output, "Choose release output folder"))
        form.addRow("Release notes", self.notes)
        layout.addLayout(form)

        actions = QHBoxLayout()
        self.prepare_button = self.button("Prepare livery ZIP", "Build and check one ZIP for this livery. This step writes local files.", self.prepare_release)
        self.publish_button = self.button("Upload and publish", "Upload the prepared ZIP to the selected aircraft folder. Update the live catalog only after download verification.", self.publish_release)
        self.publish_button.setObjectName("primary")
        actions.addWidget(self.prepare_button)
        actions.addWidget(self.publish_button)
        layout.addLayout(actions)

        self.status = QLabel("Connect Google Drive to load the aircraft catalog.")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch()
        self.aircraft.currentIndexChanged.connect(self.choose_aircraft)
        self.target.currentIndexChanged.connect(self.invalidate)
        for widget in (self.package, self.name, self.version, self.source, self.output, self.notes):
            widget.textChanged.connect(self.invalidate)
        self.sync()

    def button(self, label, tip, callback):
        widget = QPushButton(label)
        widget.setToolTip(tip)
        widget.clicked.connect(callback)
        return widget

    def directory_row(self, field, caption):
        row = QHBoxLayout()
        row.addWidget(field)
        row.addWidget(self.button("Browse", field.toolTip(), lambda: self.browse(field, caption)))
        return row

    def browse(self, field, caption):
        if self.worker:
            return
        path = QFileDialog.getExistingDirectory(self, caption, field.text())
        if path:
            field.setText(path)

    def invalidate(self):
        if self.release:
            self.release = None
            self.status.setText("Fields changed. Prepare a new ZIP before publishing.")
        self.sync()

    def sync(self):
        busy = self.worker is not None
        self.connect_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy and self.service is not None)
        for widget in self.form_fields:
            widget.setEnabled(not busy)
        self.prepare_button.setEnabled(not busy and self.target.count() > 0 and self.data is not None)
        self.publish_button.setEnabled(not busy and self.service is not None and self.release is not None)

    def task(self, work, done, message):
        self.status.setText(message)
        self.worker = Worker(work)
        self.worker.result.connect(done)
        self.worker.failed.connect(self.failure)
        self.worker.finished.connect(self.finished)
        self.sync()
        self.worker.start()

    def failure(self, error):
        self.status.setText(str(error))
        self.log.warning("Publisher operation failed: %s", type(error).__name__)

    def finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.sync()

    def connect_drive(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Google Desktop OAuth client JSON", "", "JSON files (*.json)")
        if not path:
            return

        def work():
            service = connect(path)
            return service, catalog(service)

        def done(result):
            self.service, data = result
            self.show_catalog(data)

        self.task(work, done, "Complete Google sign-in in your browser.")

    def refresh_catalog(self):
        self.task(lambda: catalog(self.service), self.show_catalog, "Reading the Drive catalog…")

    def show_catalog(self, data):
        previous = self.aircraft.currentData()
        self.invalidate()
        self.data = data
        self.aircraft.clear()
        for aircraft in data["aircraft"]:
            if aircraft["visible"] and aircraft["targets_verified"] and aircraft.get("drive_folder_id"):
                self.aircraft.addItem(aircraft["name"], aircraft["aircraft_id"])
        self.aircraft.setCurrentIndex(max(0, self.aircraft.findData(previous)))
        self.choose_aircraft()
        self.status.setText(f"Google Drive connected. Catalog revision {data['revision']}.")

    def choose_aircraft(self):
        ident = self.aircraft.currentData()
        self.target.clear()
        if self.data:
            for aircraft in self.data["aircraft"]:
                if aircraft["aircraft_id"] == ident:
                    self.target.addItems(aircraft["install_targets"])
                    break
        self.invalidate()

    def prepare_release(self):
        self.release = None
        ident, target = self.aircraft.currentData(), self.target.currentText()
        package = self.package.text().strip()
        name = self.name.text().strip()
        version = self.version.text().strip()
        source = self.source.text().strip()
        output = self.output.text().strip()
        notes = self.notes.toPlainText().strip()
        if not all((ident, target, package, name, version, source, output)):
            self.status.setText("Complete the aircraft, target, package ID, name, version, and folder fields.")
            self.sync()
            return
        data = self.data

        def work():
            if not (Path(source) / "description.lua").is_file():
                raise ValueError("Select one livery folder that contains description.lua.")
            Path(output).mkdir(parents=True, exist_ok=True)
            return prepare(data, ident, target, package, version, source, output, notes,
                           single_livery=True, display_name=name)

        def done(path):
            self.release = path
            self.status.setText(f"Prepared {name} {version} in {path}")

        self.task(work, done, "Preparing and validating one livery ZIP…")

    def publish_release(self):
        if QMessageBox.question(self, "Confirm catalog publication",
                                f"Publish {self.name.text().strip()} {self.version.text().strip()} "
                                f"under {self.aircraft.currentText()} in the live catalog?") != QMessageBox.Yes:
            return
        service, release, expected = self.service, self.release, self.data
        self.release = None

        def done(data):
            self.show_catalog(data)
            self.status.setText(f"Published livery in catalog revision {data['revision']}.")

        self.task(lambda: publish(service, release, expected, self.log), done,
                  "Uploading ZIP, verifying download, and updating the catalog…")

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
        else:
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet("""
    QWidget {background:#121b29;color:#e1e9f2;font-family:Segoe UI;font-size:14px;}
    QLabel#heading {font-size:28px;font-weight:bold;color:#f1f5fa;}
    QPushButton {background:#25374e;border:1px solid #405773;padding:10px;border-radius:5px;}
    QPushButton:hover {background:#354e69;}
    QPushButton:disabled {color:#758397;background:#1b2634;}
    QPushButton#primary:enabled {background:#235c91;}
    QLineEdit,QPlainTextEdit,QComboBox {background:#172334;border:1px solid #405773;padding:6px;}
    QToolTip {background:#24364a;color:#f1f5fa;border:1px solid #405773;padding:5px;}
    """)
    window = Publisher()
    window.show()
    sys.exit(app.exec())
