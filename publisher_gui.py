"""Desktop administrator console for controlled release publication."""
import json
import os
import queue
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from publisher import prepare
from publisher_drive import connect, catalog, publish
from updater import logger

class PublisherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("F99th Livery Publisher | v0.2.0-dev")
        self.geometry("850x620")
        self.minsize(700,550)
        self.service=None
        self.data=None
        self.release=None
        self.busy=False
        self.events=queue.Queue()
        self.log=logger(Path(os.environ.get("LOCALAPPDATA",str(Path.home())))/"F99th"/"Publisher"/"publication.log")
        ttk.Label(self,text="F99TH LIVERY PUBLISHER",font=("Segoe UI",21,"bold")).pack(pady=15)
        ttk.Label(self,text="Administrator release preparation and publication").pack()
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
        button(0,"Connect Google Drive",self.connect_drive)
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
        self.prepare_btn=button(8,"Prepare ZIP",self.prepare_release,1)
        self.publish_btn=button(9,"Publish prepared release",self.publish_release,1)
        self.status=tk.StringVar(value="Connect using a Google Desktop OAuth client JSON.")
        ttk.Label(body,textvariable=self.status,wraplength=760).grid(row=10,column=0,columnspan=3,sticky="w",pady=15)
        self.publish_btn.state(["disabled"])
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
            self.publish_btn.state(["!disabled"] if self.release else ["disabled"])
        except queue.Empty: pass
        self.after(100,self.poll)
    def connect_drive(self):
        path=filedialog.askopenfilename(title="Select Desktop OAuth client JSON",filetypes=[("JSON","*.json")])
        if not path: return
        self.release=None
        self.status.set("Authenticate in the browser...")
        def work():
            service=connect(path)
            return service,catalog(service)
        self.run_task(work,self.connected)
    def connected(self,value):
        self.service,self.data=value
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
        if not self.data: return
        if not all(v.get().strip() for v in (self.aircraft,self.target,self.package,self.ver,self.source,self.output)):
            messagebox.showerror("Missing fields","Complete aircraft, target, package, version and directory fields.")
            return
        args=(self.data,self.aircraft.get().split(" | ")[0],self.target.get(),self.package.get(),self.ver.get(),self.source.get(),self.output.get(),self.notes.get())
        self.release=None
        self.status.set("Preparing and checking archive...")
        self.run_task(lambda:prepare(*args),self.prepared)
    def prepared(self,path):
        self.release=path
        self.status.set("Prepared: "+str(path)+" | review release-draft.json before publishing.")
        self.log.info("Prepared %s",path)
    def publish_release(self):
        if not self.release or not self.service: return
        draft=json.loads((self.release/"release-draft.json").read_text(encoding="utf-8"))
        p=draft["package"]
        if not messagebox.askyesno("Publish live release",f"Publish {draft['aircraft_id']} / {p['package_id']} version {p['version']} to the LIVE repository? Selected members may install it automatically. Confirm no other publisher is active."): return
        service,release,data=self.service,self.release,self.data
        self.release=None
        self.status.set("Uploading and verifying package before manifest publication...")
        self.run_task(lambda:publish(service,release,data,self.log),self.published)
    def published(self,data):
        self.data=data
        self.auth.set("Connected | manifest revision "+str(data["revision"]))
        self.status.set("Publication verified. Live catalog updated.")
        messagebox.showinfo("Publication complete","Manifest revision "+str(data["revision"])+" verified.")

if __name__=="__main__":
    PublisherApp().mainloop()
