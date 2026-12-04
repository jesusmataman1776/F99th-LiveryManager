"""Package installer: manual, per-package transactions; Windows client."""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from contextlib import contextmanager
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
    url="https://drive.usercontent.google.com/download?"+urlencode({"export":"download","confirm":"t","id":p["file_id"]})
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

def extract(archive,stage,livery_folder=None):
    seen=set()
    roots={}
    total=0
    with zipfile.ZipFile(archive) as z:
        entries=z.infolist()
        if len(entries)>MAX_FILES: raise ValueError("Too many ZIP entries")
        flat = any(entry.filename == "description.lua" for entry in entries)
        if flat:
            directory = component(livery_folder)
        for item in entries:
            name=item.filename
            parts=name.rstrip("/").split("/")
            if flat:
                parts.insert(0, directory)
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



def plain_path(path, directory=False):
    if (path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())
            or not (path.is_dir() if directory else path.is_file())):
        raise ValueError("Unsafe transaction path: " + str(path))
    return path


@contextmanager
def transaction_guard(meta):
    guard = meta / "transaction.guard"
    if guard.exists() or guard.is_symlink():
        plain_path(guard)
    with guard.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another installation or recovery is active") from exc
        # The OS releases this guard on close, including after process termination.
        yield


def sync_directory(directory):
    if os.name != "nt":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_evidence(path, data):
    with path.open("xb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    sync_directory(path.parent)


def move_directory(source, destination):
    if destination.exists() or destination.is_symlink():
        raise ValueError("Transaction destination already exists: " + str(destination))
    source.rename(destination)
    sync_directory(source.parent)
    sync_directory(destination.parent)


def identify_directory(path):
    info = plain_path(path, directory=True).stat()
    if not info.st_ino:
        raise ValueError("Filesystem cannot identify transaction directories")
    return [info.st_dev, info.st_ino]


def digest_record(path):
    if not path.exists() and not path.is_symlink():
        return None
    return hashlib.sha256(plain_path(path).read_bytes()).hexdigest()


def matching_directory(path, identity):
    return (path.exists() or path.is_symlink()) and identify_directory(path) == identity


def paths_by_name(directory):
    entries = {}
    for entry in directory.iterdir():
        name = entry.name.casefold()
        if name in entries:
            raise ValueError("Case collision: " + str(directory))
        entries[name] = entry
    return entries


def check_transaction_items(entries):
    if not isinstance(entries, dict):
        raise ValueError("Invalid recovery journal")
    for name, item in entries.items():
        component(name)
        if (not isinstance(item, list) or len(item) != 2
                or any(type(value) is not int or value < 0 for value in item)):
            raise ValueError("Invalid recovery journal")
    if len({name.casefold() for name in entries}) != len(entries):
        raise ValueError("Case collision in recovery journal")


def recover_transaction(profile, lock):
    journal = plain_path(lock / "transaction.json")
    evidence = json.loads(journal.read_text(encoding="utf-8"))
    if evidence.get("schema") != 1 or not re.fullmatch(r"transaction-[a-z0-9_]+", evidence["work"]):
        raise ValueError("Invalid recovery journal")
    meta = lock.parent
    work = plain_path(meta / evidence["work"], directory=True)
    stage = plain_path(work / "stage", directory=True)
    backup = plain_path(work / "backup", directory=True)
    liveries = plain_path(profile / "Liveries", directory=True)
    dest = plain_path(liveries / component(evidence["target"]), directory=True)
    before, after = evidence["before"], evidence["after"]
    check_transaction_items(before)
    check_transaction_items(after)
    live = paths_by_name(dest)
    staged = paths_by_name(stage)
    backups = paths_by_name(backup)
    record_digest = digest_record(meta / "installed.json")
    staged_digest = digest_record(work / "installed.json")
    committed = staged_digest is None and record_digest == evidence["record_after"]
    if not committed and (record_digest != evidence["record_before"] or staged_digest != evidence["record_after"]):
        raise RuntimeError("Install records changed; preserve transaction for manual review")

    # Validate the complete plan before moving anything. Moving an interrupted placement
    # back to its original staging path makes the rollback itself restartable.
    return_to_stage = []
    restore_backups = []
    for name, identity in after.items():
        local = live.get(name.casefold())
        cached = staged.get(name.casefold())
        if local and matching_directory(local, identity) and not cached:
            if not committed:
                return_to_stage.append((local, stage / name))
                del live[name.casefold()]
        elif committed or not cached or not matching_directory(cached, identity):
            raise RuntimeError("Staged livery changed; preserve transaction for manual review")
    for name, identity in before.items():
        local = live.get(name.casefold())
        saved = backups.get(name.casefold())
        if saved and matching_directory(saved, identity):
            if not committed and not local:
                restore_backups.append((saved, dest / name))
            elif not committed:
                raise RuntimeError("Live livery changed; preserve transaction for manual review")
        elif committed or saved or not local or not matching_directory(local, identity):
            raise RuntimeError("Backup livery changed; preserve transaction for manual review")
    before_names = {name.casefold() for name in before}
    if not committed and any(name.casefold() in live and name.casefold() not in before_names for name in after):
        raise RuntimeError("Live livery changed; preserve transaction for manual review")

    check_dcs()
    for source, destination in return_to_stage + restore_backups:
        move_directory(source, destination)
    move_directory(lock, work / "resolved")
    state = "Confirmed committed install" if committed else "Restored previous install"
    return state + "; retained evidence: " + str(work)


def recover(profile, *, confirm=False):
    """Explicit offline recovery. Preserve changed or unrecognized transaction state."""
    if not confirm:
        raise ValueError("Recovery requires explicit confirmation")
    profile = plain_path(Path(profile), directory=True)
    check_dcs()
    meta = plain_path(profile / ".f99th-livery-manager", directory=True)
    with transaction_guard(meta):
        lock = plain_path(meta / "install.lock", directory=True)
        return recover_transaction(profile, lock)


def install(a,p,profile,fetch=download,*,exclude_previews=False,single_livery=False):
    target=validate_package(a,p)
    profile=Path(profile)
    if not profile.is_dir(): raise ValueError("Select existing DCS Saved Games profile")
    check_dcs()
    for path in (profile,profile/"Liveries",profile/"Liveries"/target,profile/".f99th-livery-manager"):
        safe_dir(path)
    dest=profile/"Liveries"/target
    meta=profile/".f99th-livery-manager"
    with transaction_guard(meta):
        return install_transaction(a, p, profile, fetch, dest, meta, target, exclude_previews, single_livery)


def install_transaction(a, p, profile, fetch, dest, meta, target, exclude_previews, single_livery):
    lock=meta/"install.lock"
    try: lock.mkdir()
    except FileExistsError: raise RuntimeError("Another installation is active or recovery is required")
    sync_directory(meta)
    journal = lock / "transaction.json"
    try:
        record=meta/"installed.json"
        prior_digest = digest_record(record)
        db=json.loads(record.read_text(encoding="utf-8")) if prior_digest is not None else {}
        key=a["aircraft_id"]+"/"+p["package_id"]
        old=db.get(key)
        if old:
            if old["target"]!=target: raise ValueError("Target change requires manual migration")
            if version(p["version"])<version(old["version"]): raise ValueError("Downgrade blocked")
            if p["version"]==old["version"]:
                if old["sha256"]!=p["sha256"].lower(): raise ValueError("Changed package requires new version")
                if single_livery and len(old["folders"]) != 1:
                    raise ValueError("Legacy aircraft bundle requires migration to separate livery ZIPs")
                if all((dest/component(n)/"description.lua").is_file() for n in old["folders"]): return "Already current"
        work=Path(tempfile.mkdtemp(prefix="transaction-",dir=meta))
        stage=work/"stage"; stage.mkdir()
        backup=work/"backup"; backup.mkdir()
        try:
            archive=work/"package.zip"
            fetch(p,archive)
            # Recheck even when an alternate download provider is used.
            h=hashlib.sha256()
            with archive.open("rb") as f:
                for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
            if archive.stat().st_size!=p["size_bytes"] or h.hexdigest()!=p["sha256"].lower(): raise ValueError("Package verification failed")
            names=extract(archive,stage,p.get("livery_folder",p["package_id"]))
            if single_livery and len(names) != 1:
                raise ValueError("Expected one livery directory per ZIP")
            if exclude_previews or "previews" in p:
                remove_previews(stage)
                if any(not (stage / name / "description.lua").is_file() for name in names):
                    raise ValueError("Reserved preview folder cannot be a livery")
            owned={component(n).casefold():n for n in old["folders"]} if old else {}
            existing=paths_by_name(dest)
            for n in names:
                for other_key,other in db.items():
                    if other_key!=key and other["target"].casefold()==target.casefold() and n.casefold() in {x.casefold() for x in other["folders"]}: raise ValueError("Other package owns "+n)
                if n.casefold() in existing and n.casefold() not in owned: raise ValueError("Personal/unmanaged livery collision: "+n)
            original = [existing[name] for name in owned if name in existing]
            before = {path.name: identify_directory(path) for path in original}
            after = {name: identify_directory(stage / name) for name in names}
            db[key]={"version":p["version"],"sha256":p["sha256"].lower(),"target":target,"folders":names}
            temp=work/"installed.json"
            contents = json.dumps(db, indent=2).encode("utf-8")
            write_evidence(temp, contents)
            sync_directory(meta)
            evidence = {"schema": 1, "work": work.name, "target": target,
                        "before": before, "after": after, "record_before": prior_digest,
                        "record_after": hashlib.sha256(contents).hexdigest()}
            write_evidence(journal, json.dumps(evidence).encode("utf-8"))
            check_dcs()
            for source in original:
                move_directory(source, backup / source.name)
            for name in names:
                move_directory(stage / name, dest / name)
            os.replace(temp,record)
            sync_directory(meta)
            sync_directory(work)
        except Exception:
            if journal.exists():
                try:
                    recover_transaction(profile, lock)
                except Exception as exc:
                    raise RuntimeError("Rollback failed; preserve transaction for manual recovery: " + str(work)) from exc
            else:
                shutil.rmtree(work, ignore_errors=True)
            raise
        # Keep backup for administrator recovery; remove download and empty staging.
        move_directory(lock, work / "completed")
        archive.unlink(missing_ok=True)
        shutil.rmtree(stage,ignore_errors=True)
        return "Installed "+p["version"]+"; backup: "+str(backup)
    finally:
        if lock.exists() and not journal.exists():
            lock.rmdir()
            sync_directory(meta)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Recover an interrupted Manager installation")
    cli.add_argument("profile", help="Path to an offline DCS Saved Games profile")
    cli.add_argument("--confirm", required=True, action="store_true", help="Confirm offline recovery")
    args = cli.parse_args()
    print(recover(args.profile, confirm=args.confirm))
