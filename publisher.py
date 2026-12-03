"""Administrator package preparation. Does not write to Google Drive."""
import copy
import hashlib
import json
import re
import tempfile
import zipfile
from pathlib import Path
from installer import component, version, extract, MAX_BYTES, MAX_FILES
from app import parse, LIMIT
from gallery import FOLDER, creator_previews
from quarantine import validate_zip, Limits

def linked(p):
    return p.is_symlink() or (hasattr(p,"is_junction") and p.is_junction())

def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""): h.update(b)
    return h.hexdigest()

def prepare(catalog, aircraft_id, target, package_id, revision, source, output, notes, preview_paths=None, *, single_livery=False, display_name=None):
    if not re.fullmatch(r"[A-Za-z0-9_-]+",package_id): raise ValueError("Invalid package ID")
    version(revision)
    component(target)
    a=next((a for a in catalog["aircraft"] if a["aircraft_id"]==aircraft_id),None)
    if a is None: raise ValueError("Unknown aircraft")
    if not a["targets_verified"] or target not in a["install_targets"]:
        raise ValueError("Target must be verified in catalog first")
    matches=[p for p in a["packages"] if p["package_id"]==package_id]
    if len(matches)>1: raise ValueError("Duplicate package ID")
    if matches:
        old=matches[0]
        if old["install_target"]!=target: raise ValueError("Target migration is not supported")
        if version(revision)<=version(old["version"]): raise ValueError("Choose a newer version")
    source=Path(source).absolute()
    output=Path(output).absolute()
    if not source.is_dir() or linked(source): raise ValueError("Select an existing livery directory")
    if not output.is_dir() or linked(output): raise ValueError("Select an existing output directory")
    if output.resolve().is_relative_to(source.resolve()): raise ValueError("Output must be outside source")
    if (single_livery or preview_paths is not None) and not (source/"description.lua").is_file():
        raise ValueError("Select one livery folder containing description.lua")
    previews=creator_previews(preview_paths) if preview_paths is not None else []
    roots=[source] if (source/"description.lua").is_file() else sorted(source.iterdir())
    if not roots: raise ValueError("No livery folders")
    names=set(); entries=[]; total=0
    for root in roots:
        component(root.name)
        if not root.is_dir() or linked(root) or not (root/"description.lua").is_file():
            raise ValueError("Expected livery folder containing description.lua: "+root.name)
        if root.name.casefold() in names: raise ValueError("Duplicate livery name")
        names.add(root.name.casefold())
        for p in root.rglob("*"):
            if linked(p): raise ValueError("Linked files or directories not allowed")
            rel=Path(root.name)/p.relative_to(root)
            if preview_paths is not None and len(rel.parts)>1 and rel.parts[1].casefold()==FOLDER.casefold():
                raise ValueError("Reserved preview folder already exists")
            for part in rel.parts: component(part)
            if p.is_dir(): continue
            if not p.is_file(): raise ValueError("Special file")
            total+=p.stat().st_size
            if total>MAX_BYTES or len(entries)>=MAX_FILES: raise ValueError("Package limit exceeded")
            entries.append((p,rel.as_posix()))
    release=output/f"{aircraft_id}-{package_id}-{revision}"
    release.mkdir()
    try:
        archive=release/f"{package_id}-{revision}.zip"
        with zipfile.ZipFile(archive,"x",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for p,rel in entries: z.write(p,rel)
            for index,image in enumerate(previews,1):
                z.writestr(roots[0].name+"/"+FOLDER+f"/{index:02d}.jpg",image,compress_type=zipfile.ZIP_STORED)
        if archive.stat().st_size>MAX_BYTES: raise ValueError("Compressed package too large")
        with tempfile.TemporaryDirectory() as tmp: extract(archive,Path(tmp))
        if preview_paths is not None:
            if archive.stat().st_size>Limits().archive: raise ValueError("Archive exceeds quarantine limit")
            validate_zip(archive,Limits())
        metadata={"aircraft_id":aircraft_id,"drive_folder_id":a.get("drive_folder_id",""),
                  "base_revision":catalog["revision"],"package":{"package_id":package_id,
                  "version":revision,"file_id":"","sha256":digest(archive),
                  "size_bytes":archive.stat().st_size,"install_target":target,"release_notes":notes}}
        if display_name:
            metadata["package"]["name"] = display_name
        (release/"release-draft.json").write_text(json.dumps(metadata,indent=2),encoding="utf-8")
        return release
    except Exception:
        import shutil
        shutil.rmtree(release)
        raise

def finalize(catalog,draft,file_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]+",file_id): raise ValueError("Invalid Google Drive file ID")
    if catalog["revision"]!=draft["base_revision"]: raise ValueError("Catalog changed; prepare again from latest manifest")
    result=copy.deepcopy(catalog)
    a=next(a for a in result["aircraft"] if a["aircraft_id"]==draft["aircraft_id"])
    p=dict(draft["package"],file_id=file_id)
    if not a["targets_verified"] or p["install_target"] not in a["install_targets"]: raise ValueError("Unverified target")
    from installer import validate_package
    validate_package(dict(a,enabled=True),p)
    old=[x for x in a["packages"] if x["package_id"]==p["package_id"]]
    if old and (len(old)!=1 or version(p["version"])<=version(old[0]["version"]) or p["install_target"]!=old[0]["install_target"]): raise ValueError("Invalid upgrade")
    a["packages"]=[x for x in a["packages"] if x["package_id"]!=p["package_id"]]+[p]
    a["enabled"]=True
    result["revision"]+=1
    return result

def main():
    import argparse
    cli=argparse.ArgumentParser(description="F99th Livery Publisher — offline preparation")
    sub=cli.add_subparsers(dest="action",required=True)
    p=sub.add_parser("prepare")
    for field in ("manifest","aircraft","target","package","version","source","output"): p.add_argument("--"+field,required=True)
    p.add_argument("--notes",default="")
    f=sub.add_parser("finalize")
    for field in ("manifest","draft","file-id","output"): f.add_argument("--"+field,required=True)
    args=cli.parse_args()
    with open(args.manifest,"rb") as file: catalog=parse(file.read(LIMIT+1))
    if args.action=="prepare":
        print(prepare(catalog,args.aircraft,args.target,args.package,args.version,args.source,args.output,args.notes))
    else:
        draft=json.loads(Path(args.draft).read_text(encoding="utf-8"))
        result=finalize(catalog,draft,args.file_id)
        with open(args.output,"x",encoding="utf-8") as f: json.dump(result,f,indent=2)
        print("Candidate manifest generated. Review before publishing.")

if __name__=="__main__": main()
