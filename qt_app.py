"""Qt Manager for the public Drive catalog, with one ZIP per livery."""
import sys
import json
from pathlib import Path
from PySide6.QtCore import QSize, QThread, QTimer, Signal, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QTreeWidget,QTreeWidgetItem,QHeaderView,QFileDialog,QMessageBox,QDialog,QComboBox,QScrollArea)
from app import STATE, remote_catalog
from installer import install, check_dcs
from updater import plan, logger

ACTIONABLE = frozenset(("New", "Update", "Repair"))
CATALOG_REFRESH_MS = 5 * 60 * 1000

def eligible_jobs(catalog, profile, selected):
    return [job for job in plan(catalog, profile, selected) if job[2] in ACTIONABLE]

def package_key(aircraft, package):
    return f"{aircraft['aircraft_id']}/{package['package_id']}"


def job_signature(jobs):
    return sorted((a["aircraft_id"], p["package_id"], p["version"],
                   p["sha256"].lower(), p["file_id"], p["size_bytes"],
                   p["install_target"], status, old or "")
                  for a,p,status,old in jobs)

class Worker(QThread):
    result=Signal(object)
    failed=Signal(object)
    def __init__(self,fn):
        super().__init__()
        self.fn=fn
    def run(self):
        try: self.result.emit(self.fn())
        except Exception as exc: self.failed.emit(exc)

class GalleryDialog(QDialog):
    def __init__(self, parent, entries):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setModal(True)
        self.setWindowTitle("F99th livery gallery")
        self.resize(850, 650)
        layout = QVBoxLayout(self)
        self.picker = QComboBox()
        for aircraft, package in entries:
            self.picker.addItem(
                f"{aircraft['name']} / {package.get('name', package['package_id'])} "
                f"({aircraft['aircraft_id']}/{package['package_id']})"
            )
        layout.addWidget(QLabel("Released liveries"))
        layout.addWidget(self.picker)
        self.details = QLabel()
        self.details.setTextFormat(Qt.PlainText)
        self.details.setWordWrap(True)
        layout.addWidget(self.details)
        self.photo = QLabel()
        self.photo.setAlignment(Qt.AlignCenter)
        scroll = QScrollArea()
        scroll.setWidget(self.photo)
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll, 1)
        self.thumbnails = QHBoxLayout()
        layout.addLayout(self.thumbnails)
        self.install = QPushButton("Install / update this livery")
        layout.addWidget(self.install)
        self.package_choice = None
        self.picker.setToolTip("Choose an individual livery package.")
        self.install.setToolTip("Review and install the selected livery ZIP.")

    def loading(self, aircraft, package):
        self.picker.setEnabled(False)
        self.install.setEnabled(False)
        self.package_choice = None
        self.details.setText(
            f"{aircraft['name']} / {package.get('name', package['package_id'])} / {package['version']}\n"
            f"Creator ID: {package.get('creator', 'Unknown')}\n{package.get('description', '')}"
        )
        self.photo.setText("Loading screenshots…")
        while self.thumbnails.count():
            button = self.thumbnails.takeAt(0).widget()
            button.hide()
            button.deleteLater()

    def show_previews(self, aircraft, package, images, install_available):
        def enlarge(item):
            pic = QPixmap()
            if pic.loadFromData(images[item["full"]["sha256"]], "JPEG"):
                self.photo.setPixmap(pic.scaled(760, 460, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            else:
                self.photo.setText("Screenshot unavailable")

        for item in package.get("previews", []):
            button = QPushButton(f"Screenshot {item['index']}")
            pic = QPixmap()
            if pic.loadFromData(images[item["thumb"]["sha256"]], "JPEG"):
                button.setIcon(QIcon(pic))
                button.setIconSize(QSize(120, 68))
            button.clicked.connect(lambda checked=False, item=item: enlarge(item))
            self.thumbnails.addWidget(button)
        if package.get("previews"):
            enlarge(package["previews"][0])
        else:
            self.photo.setText("No screenshots published")
        self.package_choice = (aircraft["aircraft_id"], package["package_id"])
        self.install.setEnabled(install_available)


class Manager(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("F99th Livery Manager | v0.4.0")
        self.resize(1020,650)
        self.catalog=None
        self.profile=None
        self.saved=set()
        self.rows={}
        self.eligible=set()
        self.gallery_dialog=None
        self.worker=None
        self.state=STATE.with_name("preferences-qt-no-discord.json")
        self.log=logger(STATE.parent/"qt-no-discord.log")
        try:
            prefs=json.loads(self.state.read_text())
            self.saved=set(prefs.get("selected",[]))
            self.profile=prefs.get("profile")
        except (OSError,ValueError,TypeError): pass
        root=QVBoxLayout(self)
        root.setContentsMargins(28,24,28,24)
        title=QLabel("F99TH  /  LIVERY MANAGER")
        title.setObjectName("heading")
        root.addWidget(title)
        root.addWidget(QLabel("FLIGHT OPERATIONS  •  BUILD 0.4.0"))
        bar=QHBoxLayout()
        self.refresh=QPushButton("Refresh catalog")
        self.refresh.clicked.connect(lambda: self.refresh_catalog())
        bar.addWidget(self.refresh)
        root.addLayout(bar)
        self.status=QLabel("Refresh catalog to view available liveries.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.table=QTreeWidget()
        self.table.setHeaderLabels(["AIRCRAFT / LIVERY","INSTALL","INSTALLED / AVAILABLE","STATUS"])
        self.table.header().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.header().setSectionResizeMode(1,QHeaderView.ResizeToContents)
        self.table.header().setSectionResizeMode(2,QHeaderView.ResizeToContents)
        self.table.header().setSectionResizeMode(3,QHeaderView.ResizeToContents)
        self.table.itemChanged.connect(self.sync)
        root.addWidget(self.table)
        self.profile_label=QLabel(self.profile or "No DCS profile selected")
        root.addWidget(self.profile_label)
        footer=QHBoxLayout()
        self.choose=QPushButton("Select DCS profile")
        self.choose.clicked.connect(self.choose_profile)
        self.save=QPushButton("Save selections")
        self.save.clicked.connect(self.save_preferences)
        self.apply=QPushButton("Install / update selected")
        self.apply.clicked.connect(lambda:self.apply_updates())
        self.apply.setObjectName("primary")
        self.apply_all=QPushButton("Install / update all")
        self.apply_all.clicked.connect(lambda:self.apply_updates(install_all=True))
        self.gallery=QPushButton("Livery gallery")
        self.gallery.clicked.connect(self.open_gallery)
        for w in (self.choose,self.save,self.gallery,self.apply,self.apply_all): footer.addWidget(w)
        root.addLayout(footer)
        self.controls=[self.refresh,self.choose,self.save,self.gallery,self.apply,self.apply_all]
        self.catalog_timer=QTimer(self)
        self.catalog_timer.setInterval(CATALOG_REFRESH_MS)
        self.catalog_timer.timeout.connect(self.poll_catalog)
        self.refresh.setToolTip("Load the current F99th catalog from Google Drive.")
        self.choose.setToolTip("Select your DCS Saved Games profile.")
        self.save.setToolTip("Remember the profile and individual livery selections.")
        self.gallery.setToolTip("Browse released liveries and select one ZIP to install.")
        self.apply.setToolTip("Review only the checked liveries that need installation, an update, or repair.")
        self.apply_all.setToolTip("Review all available livery installs, updates, and repairs.")
        self.catalog_timer.start()
        self.sync()
    def sync(self):
        busy=self.worker is not None
        for w in self.controls: w.setEnabled(not busy)
        selected = any(key in self.eligible and box.checkState(1) == Qt.Checked for key,box in self.rows.items())
        can_install = not busy and self.catalog is not None and bool(self.profile)
        self.apply.setEnabled(can_install and selected)
        self.apply_all.setEnabled(can_install and bool(self.eligible))
        self.table.setEnabled(not busy)
        self.gallery.setEnabled(not busy and bool(self.catalog)
            and bool(self.gallery_entries()))
        if self.gallery_dialog:
            self.gallery_dialog.picker.setEnabled(not busy)
    def task(self,fn,done):
        if self.worker is not None: return
        self.worker=Worker(fn)
        self.worker.result.connect(done)
        self.worker.failed.connect(self.failure)
        self.worker.finished.connect(self.finished)
        self.sync()
        self.worker.start()
    def finished(self):
        w=self.worker
        self.worker=None
        if w: w.deleteLater()
        self.sync()
    def failure(self, exc):
        self.clear_gallery()
        self.status.setText("Operation failed: " + str(exc))
        self.log.warning("Operation failed: %s", exc)

    def selections(self):
        self.saved.update(k for k,v in self.rows.items() if v.checkState(1) == Qt.Checked)
        self.saved.difference_update(k for k,v in self.rows.items() if v.checkState(1) != Qt.Checked)
        return set(self.saved)
    def poll_catalog(self):
        modal = QApplication.activeModalWidget()
        if modal is None or modal is self.gallery_dialog:
            self.refresh_catalog(only_changes=True)

    def refresh_catalog(self, *, only_changes=False):
        if self.worker is not None: return
        self.selections()
        self.task(remote_catalog, lambda data: self.catalog_refreshed(data, only_changes=only_changes))
    def catalog_refreshed(self, data, *, only_changes=False):
        if not only_changes or data != self.catalog:
            self.selections()
            self.render(data)
    def render(self,data):
        if data != self.catalog:
            self.clear_gallery()
        self.catalog=data
        self.rows={}
        self.eligible=set()
        expanded = {
            self.table.topLevelItem(i).data(0, Qt.UserRole): self.table.topLevelItem(i).isExpanded()
            for i in range(self.table.topLevelItemCount())
        }
        previous = self.table.blockSignals(True)
        try:
            self.table.clear()
            for aircraft in (a for a in data["aircraft"] if a["visible"]):
                ident = aircraft["aircraft_id"]
                parent = QTreeWidgetItem(self.table, [aircraft["name"]])
                parent.setData(0, Qt.UserRole, ident)
                parent.setToolTip(0, "Expand or collapse this aircraft's liveries.")
                packages = aircraft["packages"]
                if not (aircraft["enabled"] and aircraft["targets_verified"] and packages):
                    parent.setText(3, "Not released")
                    continue
                entries = {}
                plan_error = False
                if self.profile:
                    try:
                        entries = {package_key(a, p): (status, old)
                                   for a, p, status, old in plan(data, self.profile, {ident})}
                    except (OSError, ValueError, KeyError, TypeError):
                        plan_error = True
                inherit_selection = ident in self.saved
                for package in packages:
                    key = package_key(aircraft, package)
                    status, old = entries.get(key, ("Configuration error" if plan_error else "Available", None))
                    name = package.get("name") or package["package_id"]
                    row = QTreeWidgetItem(parent, [name, "", f"{old or '—'} → {package['version']}", status])
                    row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
                    row.setCheckState(1, Qt.Checked if key in self.saved or inherit_selection else Qt.Unchecked)
                    row.setToolTip(0, package.get("description") or package.get("release_notes") or name)
                    row.setToolTip(1, f"Select only {name} for Install / update selected.")
                    self.rows[key] = row
                    if status in ACTIONABLE:
                        self.eligible.add(key)
                if inherit_selection:
                    self.saved.discard(ident)
                    self.saved.update(package_key(aircraft, package) for package in packages)
                parent.setExpanded(expanded.get(ident, True))
        finally:
            self.table.blockSignals(previous)
        self.status.setText(f"Catalog  |  Manifest revision {data['revision']}")
        self.sync()
    def choose_profile(self):
        p=QFileDialog.getExistingDirectory(self,"Select DCS Saved Games profile",str(Path.home()/"Saved Games"))
        if not p: return
        path=Path(p)
        if path.name.lower()=="liveries": path=path.parent
        if not (path/"Config").is_dir():
            QMessageBox.warning(self,"Invalid profile","Select a DCS profile containing Config.")
            return
        self.profile=str(path)
        self.profile_label.setText(self.profile)
        if self.catalog:
            self.selections()
            self.render(self.catalog)
        self.sync()
    def save_preferences(self):
        self.state.parent.mkdir(parents=True,exist_ok=True)
        self.state.write_text(json.dumps({"profile":self.profile,"selected":sorted(self.selections())},indent=2))
        self.status.setText("Preferences saved")
    def gallery_entries(self):
        return [(a, p) for a in self.catalog["aircraft"]
                if a["visible"] and a["enabled"] and a["targets_verified"]
                for p in a["packages"]]

    def clear_gallery(self):
        if self.gallery_dialog:
            self.gallery_dialog.reject()

    def open_gallery(self):
        if not self.catalog or self.worker is not None:
            return
        if self.gallery_dialog:
            return
        entries = self.gallery_entries()
        if not entries:
            return
        dialog = GalleryDialog(self, entries)
        self.gallery_dialog = dialog
        dialog.finished.connect(lambda _: setattr(self, "gallery_dialog", None))
        def select(index):
            if index >= 0:
                self.load_gallery_selection(dialog, *entries[index])

        dialog.picker.currentIndexChanged.connect(select)
        dialog.install.clicked.connect(lambda: self.install_gallery_selection(dialog))
        dialog.show()
        self.load_gallery_selection(dialog, *entries[0])

    def load_gallery_selection(self, dialog, aircraft, package):
        if self.worker is not None or self.gallery_dialog is not dialog:
            return
        dialog.loading(aircraft, package)
        public_package = {**package, "previews": []}
        key = aircraft["aircraft_id"], package["package_id"]
        can_install = bool(self.profile) and any(
            (a["aircraft_id"], p["package_id"]) == key
            for a, p, _, _ in eligible_jobs(self.catalog, self.profile, {key[0]})
        )
        dialog.show_previews(aircraft, public_package, {}, can_install)
        dialog.photo.setText("Screenshots are unavailable in this catalog.")
        dialog.picker.setEnabled(True)

    def install_gallery_selection(self, dialog):
        if self.worker is None and dialog.package_choice is not None:
            choice = dialog.package_choice
            dialog.accept()
            self.apply_updates(choice)

    def apply_updates(self,package_choice=None,*,install_all=False):
        if not self.catalog or not self.profile or self.worker is not None: return
        self.selections()
        selected={key for key,box in self.rows.items() if box.checkState(1) == Qt.Checked and key in self.eligible}
        if package_choice is not None: selected={"/".join(package_choice)}
        elif install_all: selected=set(self.eligible)
        profile=self.profile
        if not selected: return
        aircraft_ids = {key.split("/", 1)[0] for key in selected}
        def selected_jobs(catalog):
            return [job for job in eligible_jobs(catalog, profile, aircraft_ids)
                    if package_key(job[0], job[1]) in selected]

        if not (Path(profile)/"Config").is_dir():
            self.status.setText("Invalid DCS profile; select a valid profile.")
            return
        try:
            confirmed=selected_jobs(self.catalog)
            signature=job_signature(confirmed)
        except (ValueError, OSError, KeyError, TypeError):
            self.status.setText("Installation plan invalid; refresh catalog and check profile.")
            return
        if not confirmed:
            self.render(self.catalog)
            return
        summary="\n".join(f"{a['name']} / {p.get('name') or p['package_id']} {p['version']} ({status})" for a,p,status,_ in confirmed)
        if QMessageBox.question(self,"Confirm installation",
            f"Install {len(confirmed)} package(s) into {profile}?\n\n"+summary)!=QMessageBox.Yes: return
        def work():

            check_dcs()
            data=remote_catalog()
            jobs=selected_jobs(data)
            if job_signature(jobs)!=signature:
                raise RuntimeError("Installation plan changed; refresh catalog and confirm again.")
            results=[]
            for a,p,status,_ in jobs:

                results.append(install(a, p, profile, exclude_previews=True, single_livery=True))
            return data,results
        self.task(work,self.installed)
    def installed(self,result):
        data,results=result
        self.render(data)
        for r in results: self.log.info("%s",r)
        self.status.setText("Installation sequence complete" if results else "No eligible updates")
    def closeEvent(self,event):
        if self.worker is not None: event.ignore()
        else: event.accept()

if __name__=="__main__":
    app=QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet("""
    QWidget {background:#121b29;color:#e1e9f2;font-family:Segoe UI;font-size:14px;}
    QLabel#heading {font-size:28px;font-weight:bold;color:#f1f5fa;}
    QPushButton {background:#25374e;border:1px solid #405773;padding:10px;border-radius:5px;}
    QPushButton:hover {background:#354e69;}
    QPushButton:disabled {color:#758397;background:#1b2634;}
    QPushButton#primary:enabled {background:#235c91;}
    QTreeWidget {background:#172334;gridline-color:#304257;selection-background-color:#29445f;}
    QToolTip {background:#24364a;color:#f1f5fa;border:1px solid #405773;padding:5px;}
    QHeaderView::section {background:#24364a;color:#c4d3e5;padding:9px;border:0;}
    """)
    window=Manager()
    window.show()
    if "--smoke-test" in sys.argv[1:]:
        app.processEvents()
        ready = window.isVisible() and window.windowTitle() == "F99th Livery Manager | v0.4.0-dev"
        window.close()
        sys.exit(0 if ready else 1)
    sys.exit(app.exec())
