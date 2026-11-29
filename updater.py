"""Version planning and persistent maintenance logging."""
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from installer import validate_package, version, component

def logger(path):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    log=logging.getLogger("f99th")
    if not log.handlers:
        h=RotatingFileHandler(path,maxBytes=1024*1024,backupCount=3,encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
    return log

def plan(catalog,profile,selected):
    record=Path(profile)/".f99th-livery-manager"/"installed.json"
    db=json.loads(record.read_text(encoding="utf-8")) if record.exists() else {}
    if not isinstance(db,dict): raise ValueError("Invalid installation database")
    result=[]
    seen=set()
    for a in catalog["aircraft"]:
        if not a["visible"] or not a["enabled"] or not a["targets_verified"]: continue
        for p in a["packages"]:
            target=validate_package(a,p)
            key=a["aircraft_id"]+"/"+p["package_id"]
            if key in seen: raise ValueError("Duplicate package ID: "+key)
            seen.add(key)
            if a["aircraft_id"] not in selected: continue
            old=db.get(key)
            if not old: status="New"
            elif old["target"]!=target: status="Blocked: target changed"
            elif version(p["version"])<version(old["version"]): status="Blocked: downgrade"
            elif version(p["version"])>version(old["version"]): status="Update"
            elif old["sha256"]!=p["sha256"].lower(): status="Blocked: version reused"
            elif not all((Path(profile)/"Liveries"/target/component(n)/"description.lua").is_file() for n in old["folders"]): status="Repair"
            else: status="Current"
            result.append((a,p,status,old["version"] if old else None))
    return result
