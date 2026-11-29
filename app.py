"""F99th Livery Manager — catalog preview, v0.3.0-dev."""
from installer import install, check_dcs
from updater import plan, logger
import json
import re
import os
from pathlib import Path
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from urllib.request import urlopen
from urllib.parse import urlencode

MANIFEST_ID = "1nWGLV7hOm9fNQEy5tfZLSk4Dq-iFpAiw"
URL = "https://drive.google.com/uc?" + urlencode({"export":"download","id":MANIFEST_ID})
LIMIT = 1024 * 1024
STATE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "F99th" / "LiveryManager" / "preferences.json"

def validate(data):
    if not isinstance(data, dict) or type(data.get("manifest_version")) is not int or data["manifest_version"] != 1:
        raise ValueError("Unsupported manifest format")
    if not isinstance(data.get("aircraft"), list):
        raise ValueError("Missing aircraft catalog")
    seen = set()
    for a in data["aircraft"]:
        if not isinstance(a, dict):
            raise ValueError("Invalid aircraft entry")
        ident = a.get("aircraft_id")
        if not isinstance(ident, str) or not re.fullmatch(r"[a-z0-9_-]+", ident) or ident in seen:
            raise ValueError("Invalid or duplicate aircraft ID")
        seen.add(ident)
        if not isinstance(a.get("name"), str) or not isinstance(a.get("packages"), list):
            raise ValueError("Invalid aircraft fields")
        if any(type(a.get(k)) is not bool for k in ("visible","enabled","targets_verified")):
            raise ValueError("Invalid aircraft flags")
        if not isinstance(a.get("install_targets"), list) or any(not isinstance(t,str) for t in a["install_targets"]):
            raise ValueError("Invalid target list")
    return data

def parse(raw):
    if len(raw) > LIMIT:
        raise ValueError("Manifest exceeds size limit")
    return validate(json.loads(raw))

def remote_catalog():
    with urlopen(URL, timeout=20) as response:
        return parse(response.read(LIMIT + 1))

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("F99th Livery Manager | v0.3.0-dev")
        self.geometry("680x510")
        self.minsize(520,400)
        self.selected = {}
        self.catalog = None
        self.remote = False
        self.saved = set()
        self.profile = None
        self.auto = tk.BooleanVar(value=False)
        self.busy = False
        self.log = logger(STATE.parent / "maintenance.log")
        try:
            prefs = json.loads(STATE.read_text(encoding="utf-8"))
            self.saved = set(prefs.get("selected", []))
            self.profile = prefs.get("profile")
            self.auto.set(prefs.get("auto") is True)
        except (OSError, ValueError, TypeError):
            pass
        ttk.Label(self,text="F99TH LIVERY MANAGER",font=("Segoe UI",20,"bold")).pack(pady=(16,4))
        ttk.Label(self,text="Update manager — development build").pack()
        bar = ttk.Frame(self)
        bar.pack(fill="x",padx=20,pady=12)
        self.refresh = ttk.Button(bar,text="Refresh Google Drive",command=self.load_remote)
        self.refresh.pack(side="left")
        self.local = ttk.Button(bar,text="Open local manifest",command=self.load_local)
        self.local.pack(side="left",padx=8)
        ttk.Button(bar,text="Save selections",command=self.save).pack(side="right")
        self.status = tk.StringVar(value="Load the catalog to begin.")
        ttk.Label(self,textvariable=self.status,wraplength=630).pack(fill="x",padx=20)
        self.rows = ttk.Frame(self)
        self.rows.pack(fill="both",expand=True,padx=20,pady=10)
        self.install_button = ttk.Button(self,text="Install / update selected",command=self.install_selected,state="disabled")
        self.install_button.pack(pady=8)
        opts = ttk.Frame(self)
        opts.pack(fill="x",padx=20)
        ttk.Button(opts,text="Select DCS profile",command=self.select_profile).pack(side="left")
        ttk.Checkbutton(opts,text="Automatic updates (opt-in)",variable=self.auto,command=self.toggle_auto).pack(side="right")
        self.profile_label = tk.StringVar(value=self.profile or "No DCS profile selected")
        ttk.Label(self,textvariable=self.profile_label,wraplength=630).pack()
        self.load_remote()
        self.after(3600000,self.periodic)

    def render(self,data,source):
        self.catalog = data
        self.remote = source == "Google Drive"
        self.install_button.configure(state="normal" if self.remote else "disabled")
        self.saved.update(k for k,v in self.selected.items() if v.get())
        self.saved.difference_update(k for k,v in self.selected.items() if not v.get())
        for w in self.rows.winfo_children(): w.destroy()
        self.selected.clear()
        for a in data["aircraft"]:
            if not a["visible"]: continue
            ident = a["aircraft_id"]
            v = tk.BooleanVar(value=ident in self.saved)
            self.selected[ident] = v
            row = ttk.Frame(self.rows)
            row.pack(fill="x",pady=4)
            ttk.Checkbutton(row,text=a["name"],variable=v).pack(side="left")
            available = a["enabled"] and a["targets_verified"] and bool(a["packages"])
            label = "Available" if available else "Not released"
            if available and self.profile:
                try:
                    entries = plan(data,self.profile,{ident})
                    label = "; ".join(f"{old or '-'} → {p['version']} ({status})" for _,p,status,old in entries)
                except Exception as exc: label = "Invalid package configuration"
            ttk.Label(row,text=label).pack(side="right")
        self.status.set(f"{source} | Manifest revision {data.get('revision','?')}")

    def load_remote(self):
        if self.busy: return
        self.busy = True
        self.remote = False
        self.install_button.configure(state="disabled")
        self.refresh.state(["disabled"])
        self.local.state(["disabled"])
        self.status.set("Reading Google Drive manifest...")
        def worker():
            try:
                data = remote_catalog()
                self.after(0,lambda: self.finish(data,None))
            except Exception as exc:
                msg = str(exc)
                self.after(0,lambda: self.finish(None,msg))
        threading.Thread(target=worker,daemon=True).start()

    def finish(self,data,error):
        self.busy = False
        self.refresh.state(["!disabled"])
        self.local.state(["!disabled"])
        if error:
            self.log.warning("Manifest refresh failed: %s",error)
            self.status.set("Remote catalog unavailable: "+error+". Open a local manifest to test.")
        else:
            self.render(data,"Google Drive")
            self.log.info("Remote manifest revision %s",data.get("revision"))
            if self.auto.get(): self.install_selected(automatic=True)

    def load_local(self):
        path = filedialog.askopenfilename(filetypes=[("JSON manifest","*.json")])
        if not path: return
        try:
            with open(path,"rb") as f: data = parse(f.read(LIMIT+1))
            self.render(data,"Local preview")
        except Exception as exc:
            messagebox.showerror("Invalid manifest",str(exc))

    def periodic(self):
        if not self.busy: self.load_remote()
        self.after(3600000,self.periodic)

    def select_profile(self):
        if self.busy: return
        profile = filedialog.askdirectory(title="Select active DCS Saved Games profile",initialdir=str(Path.home()/"Saved Games"))
        if not profile: return
        if not (Path(profile)/"Config").is_dir():
            messagebox.showerror("Invalid profile","Select a DCS Saved Games profile containing Config.")
            return
        self.profile = profile
        self.profile_label.set(profile)
        self.auto.set(False)
        self.save(notify=False)
        if self.catalog: self.render(self.catalog,"Google Drive" if self.remote else "Local preview")

    def toggle_auto(self):
        if self.busy or (self.auto.get() and (not self.profile or not messagebox.askyesno("Automatic updates","Allow unattended updates to selected aircraft while this application is running?"))):
            self.auto.set(False)
        self.save(notify=False)

    def install_selected(self,automatic=False):
        if self.busy or not self.remote or not self.catalog: return
        if not self.profile:
            if automatic: return
            self.select_profile()
            if not self.profile: return
        profile = self.profile
        if not (Path(profile)/"Config").is_dir():
            self.status.set("DCS profile unavailable.")
            return
        try:
            check_dcs()
            selections = {k for k,v in self.selected.items() if v.get()}
            entries = plan(self.catalog,profile,selections)
            jobs = [(a,p) for a,p,status,_ in entries if status in ("New","Update","Repair")]
            for a,p,status,_ in entries:
                self.log.info("%s/%s: %s",a["aircraft_id"],p["package_id"],status)
        except Exception as exc:
            self.log.warning("Update deferred: %s",exc)
            self.status.set("Update deferred: "+str(exc))
            return
        if not jobs:
            self.status.set("No eligible updates for selected aircraft.")
            return
        if not automatic and not messagebox.askyesno("Confirm",f"Install {len(jobs)} package(s) into {profile}/Liveries?"): return
        self.busy = True
        self.install_button.configure(state="disabled")
        self.refresh.state(["disabled"])
        self.local.state(["disabled"])
        self.protocol("WM_DELETE_WINDOW",lambda: messagebox.showinfo("Installation","Wait for installation to finish."))
        self.status.set("Installing selected packages...")
        def worker():
            results=[]
            for a,p in jobs:
                try: results.append(a["name"]+": "+install(a,p,profile))
                except Exception as exc: results.append(a["name"]+": FAILED — "+str(exc))
            for result in results: self.log.info("%s",result)
            self.after(0,lambda: self.install_finished(results,automatic))
        threading.Thread(target=worker,daemon=True).start()

    def install_finished(self,results,automatic=False):
        self.busy = False
        self.refresh.state(["!disabled"])
        self.local.state(["!disabled"])
        self.install_button.configure(state="normal" if self.remote else "disabled")
        self.protocol("WM_DELETE_WINDOW",self.destroy)
        self.status.set("Installation sequence finished. Review results.")
        if self.catalog: self.render(self.catalog,"Google Drive")
        self.status.set("Installation finished. See maintenance.log for details.")
        if not automatic: messagebox.showinfo("Package results","\n".join(results))

    def save(self,notify=True):
        self.saved.update(k for k,v in self.selected.items() if v.get())
        self.saved.difference_update(k for k,v in self.selected.items() if not v.get())
        try:
            STATE.parent.mkdir(parents=True,exist_ok=True)
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"selected":sorted(self.saved),"profile":self.profile,"auto":self.auto.get()},indent=2),encoding="utf-8")
            tmp.replace(STATE)
            if notify: messagebox.showinfo("Preferences","Aircraft selections saved.")
        except OSError as exc:
            messagebox.showerror("Save failed",str(exc))

if __name__ == "__main__":
    App().mainloop()
