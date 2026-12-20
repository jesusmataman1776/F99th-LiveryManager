"""Qt migration baseline: manual installation, fail-closed membership check."""
import os
import sys
import json
import webbrowser
from pathlib import Path
from PySide6.QtCore import QSize, QThread, QTimer, Signal, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QTableWidget,QTableWidgetItem,QHeaderView,QCheckBox,QFileDialog,QMessageBox,QDialog,QComboBox,QScrollArea)
from app import STATE
from secure_client import remote_catalog, fetch_package, fetch_preview
from installer import install, check_dcs
from updater import plan, logger
from discord_gate import Gate, LoginPending

ACTIONABLE = frozenset(("New", "Update", "Repair"))
CATALOG_REFRESH_MS = 5 * 60 * 1000

def eligible_jobs(catalog, profile, selected):
    return [job for job in plan(catalog, profile, selected) if job[2] in ACTIONABLE]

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

    def loading(self, aircraft, package):
        self.picker.setEnabled(False)
        self.install.setEnabled(False)
        self.package_choice = None
        self.details.setText(
            f"{aircraft['name']} / {package.get('name', package['package_id'])} / {package['version']}\n"
            f"Creator Discord ID: {package.get('creator', 'Unknown')}\n{package.get('description', '')}"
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
        self.setWindowTitle("F99th Livery Manager | v0.4.0-dev")
        self.resize(1020,650)
        self.gate=None
        self.catalog=None
        self.profile=None
        self.saved=set()
        self.rows={}
        self.eligible=set()
        self.gallery_dialog=None
        self.gallery_cache={}
        self.gallery_cache_file_id=None
        self.worker=None
        self.state=STATE.with_name("preferences-qt-dev.json")
        self.log=logger(STATE.parent/"qt-development.log")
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
        root.addWidget(QLabel("FLIGHT OPERATIONS  •  DEVELOPMENT BUILD 0.4.0"))
        bar=QHBoxLayout()
        self.login=QPushButton("Sign in with Discord")
        self.login.clicked.connect(self.begin_login)
        self.complete=QPushButton("Complete sign-in")
        self.complete.clicked.connect(self.finish_login)
        self.refresh=QPushButton("Refresh catalog")
        self.refresh.clicked.connect(lambda: self.refresh_catalog())
        self.logout=QPushButton("Sign out all sessions")
        self.logout.clicked.connect(self.signout)
        for w in (self.login,self.complete,self.refresh,self.logout): bar.addWidget(w)
        root.addLayout(bar)
        self.status=QLabel("LOCKED — Discord verification required")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.table=QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(["SELECT","AIRCRAFT","INSTALLED / AVAILABLE","STATUS"])
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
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
        self.controls=[self.login,self.complete,self.refresh,self.logout,self.choose,self.save,self.gallery,self.apply,self.apply_all]
        self.authorized=False
        self.catalog_timer=QTimer(self)
        self.catalog_timer.setInterval(CATALOG_REFRESH_MS)
        self.catalog_timer.timeout.connect(self.poll_catalog)
        self.sync()
    def sync(self):
        busy=self.worker is not None
        for w in self.controls: w.setEnabled(not busy)
        self.complete.setEnabled(not busy and self.gate is not None and bool(self.gate.flow) and not self.authorized)
        self.login.setEnabled(not busy and not self.authorized)
        self.refresh.setEnabled(not busy and self.authorized)
        selected = any(key in self.eligible and box.isChecked() for key,box in self.rows.items())
        can_install = not busy and self.authorized and self.catalog is not None and bool(self.profile)
        self.apply.setEnabled(can_install and selected)
        self.apply_all.setEnabled(can_install and bool(self.eligible))
        self.table.setEnabled(not busy and self.authorized)
        self.gallery.setEnabled(not busy and self.authorized and bool(self.catalog)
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
    def failure(self,exc):
        if isinstance(exc, LoginPending):
            self.status.setText(str(exc))
            return
        self.authorized=False
        self.catalog=None
        self.clear_gallery()
        self.catalog_timer.stop()
        self.table.setRowCount(0)
        self.rows={}
        self.eligible=set()
        if self.gate: self.gate.clear()
        self.status.setText("LOCKED — operation failed: "+str(exc))
        self.log.warning("Operation failed; authorization reset")
    def begin_login(self):
        self.reset_auth()
        try:
            self.gate=Gate(os.environ.get("F99TH_AUTH_URL",""))
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self.task(self.gate.start,self.open_browser)
    def open_browser(self,url):
        webbrowser.open(url)
        self.status.setText("Complete Discord login in browser, then select Complete sign-in.")
    def finish_login(self):
        if self.gate: self.task(self.gate.finish,self.logged_in)
    def logged_in(self,identity):
        self.authorized=True
        self.catalog_timer.start()
        self.status.setText("Discord member verified — refresh catalog")
    def reset_auth(self):
        if self.gate: self.gate.clear()
        self.gate=None
        self.authorized=False
        self.catalog=None
        self.clear_gallery()
        self.catalog_timer.stop()
        self.rows={}
        self.eligible=set()
        self.table.setRowCount(0)
        self.status.setText("LOCKED — Discord verification required")
        self.sync()
    def signout(self):
        if self.worker is not None: return
        gate = self.gate
        # Lock controls immediately; retain the token only in the logout worker.
        self.gate=None
        self.reset_auth()
        if gate and gate.token:
            def revoke():
                try:
                    gate.logout()
                    return "Signed out; server session revoked"
                except Exception:
                    return "Signed out locally; server revocation not confirmed"
            self.task(revoke,self.status.setText)
        elif gate:
            gate.clear()
    def selections(self):
        self.saved.update(k for k,v in self.rows.items() if v.isChecked())
        self.saved.difference_update(k for k,v in self.rows.items() if not v.isChecked())
        return set(self.saved)
    def poll_catalog(self):
        modal = QApplication.activeModalWidget()
        if modal is None or modal is self.gallery_dialog:
            self.refresh_catalog(only_changes=True)

    def refresh_catalog(self, *, only_changes=False):
        if not self.authorized or not self.gate or self.worker is not None: return
        self.selections()
        def work():
            self.gate.check()
            return remote_catalog(self.gate)
        self.task(work, lambda data: self.catalog_refreshed(data, only_changes=only_changes))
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
        aircraft=[a for a in data["aircraft"] if a["visible"]]
        self.table.setRowCount(len(aircraft))
        for i,a in enumerate(aircraft):
            key=a["aircraft_id"]
            check=QCheckBox()
            check.setChecked(key in self.saved)
            self.rows[key]=check
            check.stateChanged.connect(self.sync)
            self.table.setCellWidget(i,0,check)
            self.table.setItem(i,1,QTableWidgetItem(a["name"]))
            versions="—"
            status="Not released"
            if a["enabled"] and a["targets_verified"] and a["packages"]:
                status="Available"
                if self.profile:
                    try:
                        entries=plan(data,self.profile,{key})
                        if any(job[2] in ACTIONABLE for job in entries):
                            self.eligible.add(key)
                        versions="; ".join(f"{old or '—'} → {p['version']}" for _,p,_,old in entries)
                        status="; ".join(s for _,_,s,_ in entries)
                    except Exception: status="Configuration error"
            self.table.setItem(i,2,QTableWidgetItem(versions))
            self.table.setItem(i,3,QTableWidgetItem(status))
        self.status.setText(f"AUTHORIZED  |  Manifest revision {data['revision']}")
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
        self.gallery_cache.clear()
        self.gallery_cache_file_id = None
        if self.gallery_dialog:
            self.gallery_dialog.reject()

    def open_gallery(self):
        if not self.authorized or not self.gate or not self.catalog or self.worker is not None:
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
        if self.worker is not None or not self.authorized or self.gallery_dialog is not dialog:
            return
        dialog.loading(aircraft, package)
        gate = self.gate
        catalog = self.catalog
        cached = self.gallery_cache if self.gallery_cache_file_id == package["file_id"] else {}

        def work():
            gate.check()
            current = remote_catalog(gate)
            if current != catalog:
                return current, None
            images = {}
            for item in package.get("previews", []):
                for kind in ("thumb", "full"):
                    entry = item[kind]
                    digest = entry["sha256"]
                    content = images.get(digest, cached.get(digest))
                    if content is None or len(content) != entry["size_bytes"]:
                        content = fetch_preview(gate, package, item["index"], kind)
                    images[digest] = content
            return current, images

        def done(result):
            current, images = result
            if images is None:
                self.catalog_refreshed(current)
                self.status.setText("Catalog changed — reopen the gallery to see current releases.")
            elif self.gallery_dialog is dialog:
                self.gallery_cache = images
                self.gallery_cache_file_id = package["file_id"]
                dialog.show_previews(aircraft, package, images, bool(self.profile))

        self.task(work, done)

    def install_gallery_selection(self, dialog):
        if self.worker is None and dialog.package_choice is not None:
            choice = dialog.package_choice
            dialog.accept()
            self.apply_updates(choice)

    def apply_updates(self,package_choice=None,*,install_all=False):
        if not self.authorized or not self.gate or not self.catalog or not self.profile or self.worker is not None: return
        self.selections()
        selected={key for key,box in self.rows.items() if box.isChecked() and key in self.eligible}
        if package_choice is not None: selected={package_choice[0]}
        elif install_all: selected=set(self.eligible)
        profile=self.profile
        if not selected: return
        if not (Path(profile)/"Config").is_dir():
            self.status.setText("Invalid DCS profile; select a valid profile.")
            return
        try:
            confirmed=eligible_jobs(self.catalog,profile,selected)
            if package_choice is not None:
                confirmed=[j for j in confirmed if (j[0]["aircraft_id"],j[1]["package_id"])==package_choice]
            signature=job_signature(confirmed)
        except (ValueError, OSError, KeyError, TypeError):
            self.status.setText("Installation plan invalid; refresh catalog and check profile.")
            return
        if not confirmed:
            self.render(self.catalog)
            return
        summary="\n".join(f"{a['name']} / {p['package_id']} {p['version']} ({status})" for a,p,status,_ in confirmed)
        if QMessageBox.question(self,"Confirm installation",
            f"Install {len(confirmed)} package(s) into {profile}?\n\n"+summary)!=QMessageBox.Yes: return
        def work():
            self.gate.check()
            check_dcs()
            data=remote_catalog(self.gate)
            jobs=eligible_jobs(data,profile,selected)
            if package_choice is not None:
                jobs=[j for j in jobs if (j[0]["aircraft_id"],j[1]["package_id"])==package_choice]
            if job_signature(jobs)!=signature:
                raise RuntimeError("Installation plan changed; sign in, refresh catalog and confirm again.")
            results=[]
            for a,p,status,_ in jobs:
                self.gate.check()
                results.append(install(a,p,profile,fetch=lambda pkg,dest: fetch_package(self.gate,pkg,dest),
                                       exclude_previews=True))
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
    QTableWidget {background:#172334;gridline-color:#304257;selection-background-color:#29445f;}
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
