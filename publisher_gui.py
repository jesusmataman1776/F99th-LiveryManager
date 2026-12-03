"""Desktop administrator console for controlled release publication."""
import json
import os
import queue
import threading
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from publisher import prepare
from secure_client import remote_catalog
from discord_gate import Gate
from publisher_upload import submit
from updater import logger

class PublisherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("F99th Livery Publisher | v0.4.0-dev")
        self.geometry("850x700")
        self.minsize(700,550)
        self.previews=()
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
        for row,label,var in [(1,"Aircraft",self.aircraft),(2,"DCS target",self.target),(3,"Package ID",self.package),(4,"New version",self.ver),(5,"Source folder",self.source),(6,"Output folder",self.output),(7,"Release notes",self.notes)]:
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
        self.preview_status=tk.StringVar(value="Select primary screenshot first, then up to four more.")
        ttk.Label(body,textvariable=self.preview_status,wraplength=540).grid(row=8,column=0,columnspan=2,sticky="w")
        button(8,"Select screenshots",self.choose_previews)
        self.prepare_btn=button(12,"Prepare individual livery",self.prepare_release,1)
        self.login_btn=button(9,"Discord sign-in",self.begin_discord,0)
        self.finish_btn=button(9,"Complete sign-in",self.finish_discord,2)
        self.publish_btn=button(9,"Submit to quarantine",self.submit_release,1)
        self.logout_btn=button(11,"Discord sign-out",self.logout_discord,2)
        self.status=tk.StringVar(value="Sign in with Discord and load the signed catalog.")
        ttk.Label(body,textvariable=self.status,wraplength=760).grid(row=10,column=0,columnspan=3,sticky="w",pady=15)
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
    def choose_previews(self):
        paths=filedialog.askopenfilenames(title="Select primary then additional screenshots",filetypes=[("PNG or JPEG","*.png *.jpg *.jpeg")])
        if not paths: return
        if len(paths)>5:
            messagebox.showerror("Too many screenshots","Select one to five images.")
            return
        self.previews=tuple(paths)
        self.release=None
        self.preview_status.set(f"{len(paths)} selected | Primary: {Path(paths[0]).name}")
        self.sync_auth()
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
        if not self.previews:
            messagebox.showerror("Screenshot required","Select at least one screenshot.")
            return
        if not all(v.get().strip() for v in (self.aircraft,self.target,self.package,self.ver,self.source,self.output)):
            messagebox.showerror("Missing fields","Complete aircraft, target, package, version and directory fields.")
            return
        args=(self.data,self.aircraft.get().split(" | ")[0],self.target.get(),self.package.get(),self.ver.get(),self.source.get(),self.output.get(),self.notes.get())
        self.release=None
        self.status.set("Preparing and checking archive...")
        previews=self.previews
        self.run_task(lambda:prepare(*args,preview_paths=previews),self.prepared)
    def prepared(self,path):
        self.release=path
        self.status.set("Prepared: "+str(path)+" | review release-draft.json before submission.")
        self.log.info("Prepared %s",path)
    def sync_auth(self):
        token = bool(self.gate and self.gate.token)
        flow = bool(self.gate and self.gate.flow)
        for button,enabled in ((self.login_btn,not token),(self.finish_btn,flow and not token),
                                 (self.catalog_btn,token),(self.prepare_btn,token and self.data is not None and bool(self.previews)),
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
            self.run_task(self.gate.finish,lambda _:self.status.set("Discord verified; uploader allowlist checked by server on submission."))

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
        release=self.release
        gate=self.gate
        if not messagebox.askyesno("Quarantine only","Submit prepared ZIP for inspection? This does not publish a livery."):
            return
        def work():
            draft=json.loads((release/"release-draft.json").read_text(encoding="utf-8"))
            package=draft["package"]
            from publisher import digest
            archive=release/f"{package['package_id']}-{package['version']}.zip"
            if archive.stat().st_size!=package["size_bytes"] or digest(archive)!=package["sha256"]:
                raise ValueError("Prepared archive changed; prepare again")
            proposed={"aircraft_id":draft["aircraft_id"],"package_id":package["package_id"],
                      "version":package["version"],"install_target":package["install_target"],
                      "name":package["package_id"],"description":package.get("release_notes") or package["package_id"]}
            return submit(gate,archive,proposed=proposed)
        self.run_task(work,self.quarantined)

    def quarantined(self,receipt):
        self.release=None
        self.status.set("Quarantined; pending scan. Receipt "+receipt["upload_id"])
        self.log.info("Quarantined upload %s",receipt["upload_id"])
        messagebox.showinfo("Quarantine receipt","Package accepted for inspection only. No publication occurred.")

if __name__=="__main__":
    PublisherApp().mainloop()
