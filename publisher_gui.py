"""Desktop administrator console for controlled release publication."""
import json
import os
import queue
import sys
import threading
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from publisher import prepare
from proposal import validate_proposal
from secure_client import remote_catalog
from discord_gate import Gate
from publisher_upload import submit
from updater import logger

class PublisherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("F99th Livery Publisher | v0.4.0-dev")
        self.geometry("850x760")
        self.minsize(700,690)
        self.primary = None
        self.additional = ()
        self.data=None
        self.release=None
        self.gate=None
        self.busy=False
        self.events=queue.Queue()
        self.log=logger(Path(os.environ.get("LOCALAPPDATA",str(Path.home())))/"F99th"/"Publisher"/"quarantine-development.log")
        ttk.Label(self,text="F99TH LIVERY PUBLISHER",font=("Segoe UI",21,"bold")).pack(pady=15)
        ttk.Label(self,text="Development quarantine submission only").pack()
        body=ttk.Frame(self,padding=20)
        body.pack(fill="both",expand=True)
        body.columnconfigure(1,weight=1)
        self.controls=[]
        def button(row,text,command,col=2):
            w=ttk.Button(body,text=text,command=command)
            w.grid(row=row,column=col,padx=5,pady=5,sticky="ew")
            self.controls.append(w)
            return w
        self.auth=tk.StringVar(value="Not connected")
        ttk.Label(body,textvariable=self.auth).grid(row=0,column=0,columnspan=2,sticky="w")
        self.catalog_btn=button(0,"Load signed catalog",self.load_catalog)
        self.aircraft=tk.StringVar()
        self.target=tk.StringVar()
        self.package=tk.StringVar()
        self.ver=tk.StringVar(value="1.0.0")
        self.source=tk.StringVar()
        self.output=tk.StringVar()
        self.notes=tk.StringVar()
        self.display_name = tk.StringVar()
        for row,label,var in [(1,"Aircraft",self.aircraft),(2,"DCS target",self.target),(3,"Package ID",self.package),(4,"New version",self.ver),(5,"Source folder",self.source),(6,"Output folder",self.output),(7,"Description",self.notes),(8,"Livery display name",self.display_name)]:
            ttk.Label(body,text=label).grid(row=row,column=0,sticky="w",pady=5)
            if row in (1,2):
                w=ttk.Combobox(body,textvariable=var,state="readonly")
                if row==1:
                    self.airbox=w
                    w.bind("<<ComboboxSelected>>",self.choose_aircraft)
                else: self.targetbox=w
            else: w=ttk.Entry(body,textvariable=var)
            w.grid(row=row,column=1,sticky="ew",pady=5)
            self.controls.append(w)
        button(5,"Browse",lambda:self.browse(self.source))
        button(6,"Browse",lambda:self.browse(self.output))
        self.preview_status = tk.StringVar(value="No primary screenshot selected")
        ttk.Label(body,textvariable=self.preview_status,wraplength=540).grid(row=9,column=0,columnspan=2,sticky="w")
        button(9,"Choose primary",self.choose_primary)
        self.additional_status = tk.StringVar(value="0 additional screenshots")
        ttk.Label(body,textvariable=self.additional_status).grid(row=10,column=0,sticky="w")
        button(10,"Clear additional",self.clear_additional,1)
        button(10,"Choose up to four additional",self.choose_additional)
        self.prepare_btn=button(12,"Prepare individual livery",self.prepare_release,1)
        self.login_btn=button(11,"Discord sign-in",self.begin_discord,0)
        self.finish_btn=button(11,"Complete sign-in",self.finish_discord,2)
        self.publish_btn=button(13,"Submit to quarantine",self.submit_release,1)
        self.logout_btn=button(13,"Sign out all sessions",self.logout_discord,2)
        self.status=tk.StringVar(value="Sign in with Discord and load the signed catalog.")
        ttk.Label(body,textvariable=self.status,wraplength=760).grid(row=14,column=0,columnspan=3,sticky="w",pady=15)
        for field in (self.aircraft, self.target, self.package, self.ver, self.source,
                      self.output, self.notes, self.display_name):
            field.trace_add("write", self.invalidate_release)
        self.sync_auth()
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.after(100,self.poll)
    def browse(self,var):
        path=filedialog.askdirectory(mustexist=True)
        if path: var.set(path)
    def close(self):
        if not self.busy: self.destroy()
    def run_task(self,fn,done):
        if self.busy: return
        self.busy=True
        for w in self.controls: w.state(["disabled"])
        def work():
            try: self.events.put((done,fn(),None))
            except Exception as e: self.events.put((done,None,str(e)))
        threading.Thread(target=work,daemon=True).start()
    def poll(self):
        try:
            done,value,error=self.events.get_nowait()
            self.busy=False
            for w in self.controls: w.state(["!disabled"])
            if error:
                self.log.error("%s",error)
                self.status.set(error)
                messagebox.showerror("Operation failed",error)
            else: done(value)
            self.sync_auth()
        except queue.Empty: pass
        self.after(100,self.poll)
    def invalidate_release(self, *_):
        if self.release is not None:
            self.release = None
            self.status.set("Release details changed. Prepare the package again before submitting.")
        self.sync_auth()

    def choose_primary(self):
        path = filedialog.askopenfilename(title="Primary DCS screenshot",filetypes=[("PNG or JPEG","*.png *.jpg *.jpeg")])
        if path:
            self.set_screenshots(path, self.additional)

    def choose_additional(self):
        paths = filedialog.askopenfilenames(title="Additional DCS screenshots",filetypes=[("PNG or JPEG","*.png *.jpg *.jpeg")])
        if paths:
            self.set_screenshots(self.primary, tuple(paths))

    def clear_additional(self):
        self.set_screenshots(self.primary, ())

    def set_screenshots(self, primary, additional):
        if len(additional) > 4:
            messagebox.showerror("Too many screenshots", "Select up to four additional images.")
            return
        paths = [Path(path).resolve() for path in (primary, *additional) if path]
        if len(set(paths)) != len(paths):
            messagebox.showerror("Duplicate screenshots", "Choose a different image for each slot.")
            return
        self.primary, self.additional = primary, additional
        self.preview_status.set(Path(primary).name if primary else "No primary screenshot selected")
        self.additional_status.set(f"{len(additional)} additional screenshots")
        self.invalidate_release()

    def load_catalog(self):
        if not self.gate or not self.gate.token: return
        self.release=None
        self.status.set("Loading signed catalog...")
        self.run_task(lambda:remote_catalog(self.gate),self.connected)
    def connected(self,value):
        self.data=value
        self.auth.set("Connected | manifest revision "+str(self.data["revision"]))
        self.airbox["values"]=[a["aircraft_id"]+" | "+a["name"] for a in self.data["aircraft"]]
        self.aircraft.set("")
        self.target.set("")
        self.status.set("Select aircraft and verified installation target.")
    def choose_aircraft(self,event=None):
        if not self.data: return
        ident=self.aircraft.get().split(" | ")[0]
        a=next(a for a in self.data["aircraft"] if a["aircraft_id"]==ident)
        targets=a["install_targets"] if a["targets_verified"] else []
        self.targetbox["values"]=targets
        self.target.set(targets[0] if targets else "")
        self.package.set(a["packages"][0]["package_id"] if len(a["packages"])==1 else "")
        self.status.set("Choose a newer package version." if targets else "Target is not verified; publication blocked.")
    def prepare_release(self):
        if not self.data or not self.gate or not self.gate.token: return
        if not self.primary:
            messagebox.showerror("Screenshot required","Select a primary DCS screenshot.")
            return
        if not all(v.get().strip() for v in (self.aircraft,self.target,self.package,self.ver,self.source,self.output)):
            messagebox.showerror("Missing fields","Complete aircraft, target, package, version and directory fields.")
            return
        proposal = {
            "aircraft_id": self.aircraft.get().split(" | ")[0],
            "package_id": self.package.get().strip(),
            "version": self.ver.get().strip(),
            "install_target": self.target.get(),
            "name": self.display_name.get().strip(),
            "description": self.notes.get().strip(),
        }
        source, output = self.source.get(), self.output.get()
        self.release=None
        self.status.set("Preparing and checking archive...")
        previews = (self.primary, *self.additional)
        def work():
            validate_proposal(proposal)
            path = prepare(self.data, proposal["aircraft_id"], proposal["install_target"],
                           proposal["package_id"], proposal["version"], source, output,
                           proposal["description"], preview_paths=previews)
            draft = json.loads((path / "release-draft.json").read_text(encoding="utf-8"))
            return path, proposal, draft["package"]
        self.run_task(work,self.prepared)
    def prepared(self,result):
        self.release = result
        path, proposal, _ = result
        self.status.set(f"Prepared {proposal['name']} {proposal['version']} at {path}")
        self.log.info("Prepared %s",path)
    def sync_auth(self):
        token = bool(self.gate and self.gate.token)
        flow = bool(self.gate and self.gate.flow)
        for button,enabled in ((self.login_btn,not token),(self.finish_btn,flow and not token),
                                 (self.catalog_btn,token),(self.prepare_btn,token and self.data is not None and bool(self.primary)),
                               (self.publish_btn,token and self.release is not None),
                               (self.logout_btn,token or flow)):
            button.state(["!disabled"] if enabled and not self.busy else ["disabled"])

    def begin_discord(self):
        try:
            self.gate=Gate(os.environ.get("F99TH_AUTH_URL",""))
        except Exception:
            self.status.set("Configure the trusted HTTPS development authentication service.")
            return
        self.run_task(self.gate.start,self.open_login)

    def open_login(self,url):
        webbrowser.open(url)
        self.status.set("Complete Discord login in the browser, then select Complete sign-in.")

    def finish_discord(self):
        if self.gate:
            gate = self.gate
            self.run_task(lambda: gate.finish("upload"),
                          lambda _: self.status.set("Upload access verified. Submissions require moderation."))

    def logout_discord(self):
        gate=self.gate
        self.gate=None
        self.data=None
        self.release=None
        self.sync_auth()
        if gate:
            def revoke():
                try:
                    gate.logout()
                    return "Signed out"
                except Exception:
                    return "Signed out locally; server revocation unconfirmed"
            self.run_task(revoke,self.status.set)

    def submit_release(self):
        if not self.release or not self.gate or not self.gate.token:
            return
        release, proposal, package = self.release
        gate=self.gate
        if not messagebox.askyesno("Quarantine submission",
                                   f"Send {proposal['name']} {proposal['version']} for inspection?"):
            return
        def work():
            archive = release / f"{proposal['package_id']}-{proposal['version']}.zip"
            return submit(gate, archive, proposed=proposal,
                          expected_sha256=package["sha256"], expected_size=package["size_bytes"])
        self.run_task(work,self.quarantined)

    def quarantined(self,receipt):
        self.release=None
        self.status.set("Quarantined; pending scan. Receipt "+receipt["upload_id"])
        self.log.info("Quarantined upload %s",receipt["upload_id"])
        messagebox.showinfo("Quarantine receipt","Package accepted for inspection only. No publication occurred.")

if __name__=="__main__":
    window = PublisherApp()
    if sys.argv[1:] == ["--smoke-test"]:
        window.update()
        ready = window.winfo_viewable() and window.title() == "F99th Livery Publisher | v0.4.0-dev"
        window.destroy()
        sys.exit(0 if ready else 1)
    window.mainloop()
