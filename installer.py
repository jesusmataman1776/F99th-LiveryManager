"""Package installer: manual, per-package transactions; Windows client."""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

MAX_BYTES = 8 * 1024**3
MAX_FILES = 20000
PREVIEW_FOLDER = "F99th-Previews"

def component(s):
    if not isinstance(s,str) or not s or s in (".","..") or s.rstrip(" .") != s or re.search(r'[<>:"/\\|?*\x00-\x1f]',s) or s.split(".")[0].upper() in {"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}:
        raise ValueError("Unsafe path component: "+repr(s))
    return s

def version(v):
    if not isinstance(v,str) or not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)",v):
        raise ValueError("Invalid package version")
    return tuple(map(int,v.split(".")))

def validate_package(a,p):
    if not a["enabled"] or not a["targets_verified"]:
        raise ValueError("Aircraft not released")
    for field in ("package_id","file_id"):
        if not isinstance(p.get(field),str) or not re.fullmatch(r"[A-Za-z0-9_-]+",p[field]):
            raise ValueError("Invalid "+field)
    version(p["version"])
    if not isinstance(p.get("sha256"),str) or not re.fullmatch(r"[0-9a-fA-F]{64}",p["sha256"]):
        raise ValueError("Invalid SHA-256")
    if type(p.get("size_bytes")) is not int or not 0 < p["size_bytes"] <= MAX_BYTES:
        raise ValueError("Invalid package size")
    target=component(p["install_target"])
    if target not in a["install_targets"]:
        raise ValueError("Unapproved target")
    return target

def check_dcs():
    if os.name == "nt":
        result=subprocess.run(["tasklist","/FO","CSV","/NH"],capture_output=True,text=True,check=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if re.search(r'"DCS(?:_server)?\.exe"',result.stdout,re.I):
            raise RuntimeError("Close DCS before installation")

def download(p,dest):
    url="https://drive.google.com/uc?"+urlencode({"export":"download","id":p["file_id"]})
    h=hashlib.sha256()
    total=0
    with urlopen(url,timeout=60) as r, open(dest,"xb") as f:
        while True:
            b=r.read(1024*1024)
            if not b: break
            total+=len(b)
            if total>p["size_bytes"]: raise ValueError("Download exceeds declared size")
            h.update(b)
            f.write(b)
    if total!=p["size_bytes"] or h.hexdigest()!=p["sha256"].lower():
        raise ValueError("Download size or SHA-256 mismatch")

def extract(archive,stage):
    seen=set()
    roots={}
    total=0
    with zipfile.ZipFile(archive) as z:
        entries=z.infolist()
        if len(entries)>MAX_FILES: raise ValueError("Too many ZIP entries")
        for item in entries:
            name=item.filename
            parts=name.rstrip("/").split("/")
            for part in parts: component(part)
            mode=(item.external_attr>>16)&0o170000
            if mode not in (0,stat.S_IFREG,stat.S_IFDIR):
                raise ValueError("ZIP contains special file")
            if not item.is_dir() and len(parts)<2:
                raise ValueError("ZIP must contain livery folders at root")
            key="/".join(parts).casefold()
            if key in seen: raise ValueError("Duplicate ZIP path")
            seen.add(key)
            root=parts[0]
            if root.casefold() in roots and roots[root.casefold()]!=root: raise ValueError("Case collision")
            roots[root.casefold()]=root
            total+=item.file_size
            if total>MAX_BYTES: raise ValueError("Expanded archive too large")
            path=stage.joinpath(*parts)
            if item.is_dir(): path.mkdir(parents=True,exist_ok=True)
            else:
                path.parent.mkdir(parents=True,exist_ok=True)
                with z.open(item) as src, path.open("xb") as dst: shutil.copyfileobj(src,dst)
    if not roots: raise ValueError("Empty package")
    for root in roots.values():
        if not (stage/root/"description.lua").is_file(): raise ValueError("Missing description.lua: "+root)
    return list(roots.values())

def safe_dir(path):
    if path.is_symlink() or (hasattr(path,"is_junction") and path.is_junction()):
        raise ValueError("Linked directory not permitted: "+str(path))
    if path.exists() and not path.is_dir(): raise ValueError("Not a directory: "+str(path))
    path.mkdir(exist_ok=True)

def remove_previews(stage):
    reserved = PREVIEW_FOLDER.casefold()
    for root, dirs, files in os.walk(stage):
        for name in dirs[:]:
            if name.casefold() == reserved:
                shutil.rmtree(Path(root) / name)
                dirs.remove(name)
        if any(name.casefold() == reserved for name in files):
            raise ValueError("Invalid preview directory")


def install(a,p,profile,fetch=download,*,exclude_previews=False):
    target=validate_package(a,p)
    profile=Path(profile)
    if not profile.is_dir(): raise ValueError("Select existing DCS Saved Games profile")
    check_dcs()
    for path in (profile,profile/"Liveries",profile/"Liveries"/target,profile/".f99th-livery-manager"):
        safe_dir(path)
    dest=profile/"Liveries"/target
    meta=profile/".f99th-livery-manager"
    lock=meta/"install.lock"
    try: lock.mkdir()
    except FileExistsError: raise RuntimeError("Another installation is active or recovery is required")
    preserve_lock=False
    try:
        record=meta/"installed.json"
        db=json.loads(record.read_text(encoding="utf-8")) if record.exists() else {}
        key=a["aircraft_id"]+"/"+p["package_id"]
        old=db.get(key)
        if old:
            if old["target"]!=target: raise ValueError("Target change requires manual migration")
            if version(p["version"])<version(old["version"]): raise ValueError("Downgrade blocked")
            if p["version"]==old["version"]:
                if old["sha256"]!=p["sha256"].lower(): raise ValueError("Changed package requires new version")
                if all((dest/component(n)/"description.lua").is_file() for n in old["folders"]): return "Already current"
        work=Path(tempfile.mkdtemp(prefix="transaction-",dir=meta))
        stage=work/"stage"; stage.mkdir()
        backup=work/"backup"; backup.mkdir()
        moved=[]; placed=[]
        try:
            archive=work/"package.zip"
            fetch(p,archive)
            # Recheck even when an alternate download provider is used.
            h=hashlib.sha256()
            with archive.open("rb") as f:
                for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
            if archive.stat().st_size!=p["size_bytes"] or h.hexdigest()!=p["sha256"].lower(): raise ValueError("Package verification failed")
            names=extract(archive,stage)
            if exclude_previews or "previews" in p:
                remove_previews(stage)
                if any(not (stage / name / "description.lua").is_file() for name in names):
                    raise ValueError("Reserved preview folder cannot be a livery")
            owned={component(n).casefold():n for n in old["folders"]} if old else {}
            existing={x.name.casefold():x for x in dest.iterdir()}
            for n in names:
                for other_key,other in db.items():
                    if other_key!=key and other["target"].casefold()==target.casefold() and n.casefold() in {x.casefold() for x in other["folders"]}: raise ValueError("Other package owns "+n)
                if n.casefold() in existing and n.casefold() not in owned: raise ValueError("Personal/unmanaged livery collision: "+n)
            check_dcs()
            for n in owned:
                if n in existing:
                    src=existing[n]
                    if src.is_symlink() or (hasattr(src,"is_junction") and src.is_junction()) or not src.is_dir(): raise ValueError("Unsafe managed directory")
                    dst=backup/src.name
                    src.rename(dst); moved.append((src,dst))
            for n in names:
                dst=dest/n
                (stage/n).rename(dst); placed.append(dst)
            db[key]={"version":p["version"],"sha256":p["sha256"].lower(),"target":target,"folders":names}
            temp=work/"installed.json"
            temp.write_text(json.dumps(db,indent=2),encoding="utf-8")
            os.replace(temp,record)
        except Exception:
            try:
                for dst in reversed(placed): shutil.rmtree(dst)
                for src,bak in reversed(moved): bak.rename(src)
            except Exception:
                preserve_lock=True
                raise RuntimeError("Rollback failed; preserve transaction for manual recovery: "+str(work))
            shutil.rmtree(work,ignore_errors=True)
            raise
        # Keep backup for administrator recovery; remove download and empty staging.
        archive.unlink(missing_ok=True)
        shutil.rmtree(stage,ignore_errors=True)
        return "Installed "+p["version"]+"; backup: "+str(backup)
    finally:
        if not preserve_lock: lock.rmdir()
