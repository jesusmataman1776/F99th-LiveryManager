"""Qt migration baseline: manual installation, fail-closed membership check."""
import os
import sys
import json
import webbrowser
from pathlib import Path
from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QTableWidget,QTableWidgetItem,QHeaderView,QCheckBox,QFileDialog,QMessageBox)
from app import remote_catalog, STATE
from installer import install, check_dcs
from updater import plan, logger
from discord_gate import Gate, LoginPending

ACTIONABLE = frozenset(("New", "Update", "Repair"))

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
        self.refresh.clicked.connect(self.refresh_catalog)
        self.logout=QPushButton("Sign out")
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
        self.apply.clicked.connect(self.apply_updates)
        self.apply.setObjectName("primary")
        for w in (self.choose,self.save,self.apply): footer.addWidget(w)
        root.addLayout(footer)
        self.controls=[self.login,self.complete,self.refresh,self.logout,self.choose,self.save,self.apply]
        self.authorized=False
        self.sync()
    def sync(self):
        busy=self.worker is not None
        for w in self.controls: w.setEnabled(not busy)
        self.complete.setEnabled(not busy and self.gate is not None and bool(self.gate.flow) and not self.authorized)
        self.login.setEnabled(not busy and not self.authorized)
        self.refresh.setEnabled(not busy and self.authorized)
        selected = any(key in self.eligible and box.isChecked() for key,box in self.rows.items())
        self.apply.setEnabled(not busy and self.authorized and self.catalog is not None and bool(self.profile) and selected)
        self.table.setEnabled(not busy and self.authorized)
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
        self.table.setRowCount(0)
        self.rows={}
        self.eligible=set()
        if self.gate: self.gate.clear()
        self.status.setText("LOCKED — operation failed: "+str(exc))
        self.log.warning("Operation failed; authorization reset")
    def begin_login(self):
        self.reset_auth()
        try:
            self.gate=Gate(os.environ.get("F99TH_AUTH_URL", "https://f99th3.tailaa6e95.ts.net:8443"))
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
        self.status.setText("Discord member verified — refresh catalog")
    def reset_auth(self):
        if self.gate: self.gate.clear()
        self.gate=None
        self.authorized=False
        self.catalog=None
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
    def refresh_catalog(self):
        if not self.authorized or not self.gate or self.worker is not None: return
        self.selections()
        def work():
            self.gate.check()
            return remote_catalog()
        self.task(work,self.render)
    def render(self,data):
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
    def apply_updates(self):
        if not self.authorized or not self.gate or not self.catalog or not self.profile or self.worker is not None: return
        self.selections()
        selected={key for key,box in self.rows.items() if box.isChecked() and key in self.eligible}
        profile=self.profile
        if not selected: return
        if not (Path(profile)/"Config").is_dir():
            self.status.setText("Invalid DCS profile; select a valid profile.")
            return
        try:
            confirmed=eligible_jobs(self.catalog,profile,selected)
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
            data=remote_catalog()
            jobs=eligible_jobs(data,profile,selected)
            if job_signature(jobs)!=signature:
                raise RuntimeError("Installation plan changed; sign in, refresh catalog and confirm again.")
            results=[]
            for a,p,status,_ in jobs:
                self.gate.check()
                results.append(install(a,p,profile))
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
    sys.exit(app.exec())
