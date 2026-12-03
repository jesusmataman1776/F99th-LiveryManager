"""Signed catalog and authenticated, checksum-bound content distribution.

Operator-only approval. No HTTP write or approval endpoint.
Provision separate restricted directories; no production configuration is implicit.
"""
import argparse
import base64
import copy
import hashlib
import json
import os
import re
import tempfile
import time
import zipfile
import shutil
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization
from proposal import validate_proposal
from quarantine import Limits, create_staging_directory, operator_lock, sync_directory, validate_zip
from gallery import gallery_from_zip, validate_previews
from quarantine_inspect import safe_directory, safe_file, overlaps, read_receipt, snapshot, inspect_upload, ClamAV
from installer import validate_package, version
from app import validate

MAX_ENVELOPE = 2*1024**2
MAX_CATALOG = 1024**2
TTL = 24*3600
DOMAIN = b"F99TH-CATALOG-V1\0"

def canonical(data):
    return json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")

def public_key(path):
    p=serialization.load_pem_public_key(safe_file(path).read_bytes())
    if not isinstance(p,Ed25519PublicKey):
        raise ValueError("Expected Ed25519 public key")
    return p

def private_key(path):
    path = safe_file(path)
    info = path.stat()
    if info.st_nlink != 1 or (os.name != "nt" and info.st_mode & 0o077):
        raise ValueError("Private signing key must be restricted to the operator")
    with path.open("rb") as key_file:
        raw = key_file.read(8193)
    if len(raw) > 8192:
        raise ValueError("Private signing key exceeds limit")
    p=serialization.load_pem_private_key(raw,password=None)
    if not isinstance(p,Ed25519PrivateKey):
        raise ValueError("Expected Ed25519 private key")
    return p

def validate_catalog(catalog):
    validate(catalog)
    if type(catalog.get("revision")) is not int or catalog["revision"]<0:
        raise ValueError("Invalid catalog revision")
    ids=set()
    for a in catalog["aircraft"]:
        package_ids = set()
        for p in a["packages"]:
            validate_package(a,p)
            fid=p["file_id"]
            if not re.fullmatch(r"[0-9a-f]{32}",fid) or fid in ids:
                raise ValueError("Invalid or duplicate secure package ID")
            ids.add(fid)
            if p["package_id"] in package_ids:
                raise ValueError("Duplicate package ID for aircraft")
            package_ids.add(p["package_id"])
            if "creator" in p and (not isinstance(p["creator"], str)
                                   or not re.fullmatch(r"[0-9]{1,22}", p["creator"])):
                raise ValueError("Invalid catalog creator")
            if "approval_sha256" in p and (not isinstance(p["approval_sha256"], str)
                                           or not re.fullmatch(r"[0-9a-f]{64}", p["approval_sha256"])):
                raise ValueError("Invalid approval evidence checksum")
            validate_previews(p.get("previews",[]))
    return catalog

def sign_catalog(catalog,key,now=None):
    validate_catalog(catalog)
    now=int(time.time() if now is None else now)
    payload={"schema":1,"issued_at":now,"expires_at":now+TTL,"catalog":catalog}
    raw=canonical(payload)
    if len(raw)>MAX_CATALOG:
        raise ValueError("Catalog too large")
    return {"payload":base64.b64encode(raw).decode("ascii"),
            "signature":base64.b64encode(key.sign(DOMAIN+raw)).decode("ascii")}

def verify_catalog(envelope,key,now=None,min_revision=0,allow_expired=False):
    now=int(time.time() if now is None else now)
    if not isinstance(envelope,dict) or set(envelope)!={"payload","signature"}:
        raise ValueError("Invalid envelope")
    if len(canonical(envelope))>MAX_ENVELOPE:
        raise ValueError("Envelope too large")
    raw=base64.b64decode(envelope["payload"],validate=True)
    sig=base64.b64decode(envelope["signature"],validate=True)
    if len(raw)>MAX_CATALOG or len(sig)!=64:
        raise ValueError("Invalid signed payload")
    key.verify(sig,DOMAIN+raw)
    payload=json.loads(raw)
    if canonical(payload)!=raw or type(payload.get("schema")) is not int or payload["schema"]!=1:
        raise ValueError("Invalid signed payload")
    issued,expires=payload["issued_at"],payload["expires_at"]
    if type(issued) is not int or type(expires) is not int or issued>now or (now>=expires and not allow_expired) or not 0<expires-issued<=TTL:
        raise ValueError("Expired or future catalog")
    catalog=validate_catalog(payload["catalog"])
    if catalog["revision"]<min_revision:
        raise ValueError("Catalog rollback")
    return catalog

def bounded_json(path):
    with safe_file(path).open("rb") as f:
        raw=f.read(MAX_ENVELOPE+1)
    if len(raw)>MAX_ENVELOPE:
        raise ValueError("Record too large")
    return json.loads(raw)

class Store:
    def __init__(self,root):
        self.root=safe_directory(root)
        if overlaps(self.root,Path(__file__).resolve().parent):
            raise ValueError("Store must be outside source tree")
        self.packages=safe_directory(self.root/"packages")
        self.catalog=self.root/"catalog.signed.json"

    def lock(self):
        return operator_lock(self.root/".moderation.lock", "moderation_busy")

    def envelope(self,key):
        envelope=bounded_json(self.catalog)
        verify_catalog(envelope,key)
        return envelope

    def write_catalog(self,catalog,key):
        raw=canonical(sign_catalog(catalog,key))
        fd,tmp=tempfile.mkstemp(prefix=".catalog-",dir=self.root)
        try:
            with os.fdopen(fd,"wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp,self.catalog)
            sync_directory(self.root)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def initialize(self,template,key):
        # Operator-provided aircraft targets only; never import unsigned legacy package IDs.
        catalog=copy.deepcopy(template)
        catalog["revision"]=0
        for a in catalog["aircraft"]:
            a["packages"]=[]
            a["enabled"]=False
        with self.lock():
            if self.catalog.exists():
                raise ValueError("Catalog already initialized")
            self.write_catalog(catalog,key)

    def renew(self,key):
        with self.lock():
            catalog=verify_catalog(bounded_json(self.catalog),key.public_key(),allow_expired=True)
            self.write_catalog(catalog,key)

    def rejection_path(self,upload_id):
        if not isinstance(upload_id,str) or not re.fullmatch(r"[0-9a-f]{32}",upload_id):
            raise ValueError("Invalid upload ID")
        return self.root/("rejected-"+upload_id+".json")

    def queue(self,quarantine):
        q=safe_directory(quarantine)
        if overlaps(self.root,q): raise ValueError("Storage must be separate")
        items=[]
        for folder in sorted(q.iterdir()):
            if not re.fullmatch(r"[0-9a-f]{32}",folder.name): continue
            try:
                receipt=read_receipt(safe_directory(folder),folder.name,Limits())
                if self.rejection_path(folder.name).exists():
                    status="rejected"
                elif (self.packages/folder.name).exists():
                    status="stored_review_catalog"
                else:
                    status="pending_moderation"
                items.append({**receipt,"moderation_status":status})
            except Exception:
                items.append({"upload_id":folder.name,"moderation_status":"invalid_receipt"})
        return items

    def reject(self,quarantine,upload_id,moderator,reason):
        if not isinstance(moderator,str) or not re.fullmatch(r"[0-9]{1,22}",moderator) or not isinstance(reason,str) or not reason.strip() or len(reason)>500:
            raise ValueError("Invalid rejection decision")
        q=safe_directory(quarantine)
        if overlaps(self.root,q): raise ValueError("Storage must be separate")
        path=self.rejection_path(upload_id)
        with self.lock():
            if (self.packages/upload_id).exists(): raise ValueError("Upload already stored")
            receipt=read_receipt(safe_directory(q/upload_id),upload_id,Limits())
            if path.exists():
                raise ValueError("Upload already rejected")
            decision = {"upload_id": upload_id, "sha256": receipt["sha256"], "moderator": moderator,
                        "reason": reason, "status": "rejected", "decided_at": int(time.time())}
            with tempfile.TemporaryDirectory(prefix=".decision-", dir=self.root) as temp:
                staged = Path(temp)/"decision.json"
                with staged.open("xb") as output:
                    output.write(canonical(decision))
                    output.flush()
                    os.fsync(output.fileno())
                staged.replace(path)
                sync_directory(self.root)

    def approve(self,quarantine,workspace,upload_id,scanner,key,metadata,moderator):
        if not re.fullmatch(r"[0-9a-f]{32}",upload_id) or not re.fullmatch(r"[0-9]{1,22}",moderator):
            raise ValueError("Invalid upload or moderator ID")
        q=safe_directory(quarantine)
        w=safe_directory(workspace)
        if overlaps(self.root,q) or overlaps(self.root,w) or overlaps(q,w):
            raise ValueError("Storage must be separate")
        validate_proposal(metadata)
        with self.lock():
            catalog=verify_catalog(bounded_json(self.catalog),key.public_key())
            folder=safe_directory(q/upload_id)
            receipt=read_receipt(folder,upload_id,Limits())
            if self.rejection_path(upload_id).exists(): raise ValueError("Upload rejected")
            if receipt.get("proposed") is not None and receipt["proposed"]!=metadata:
                raise ValueError("Approval metadata differs from submitted proposal")
            # Individual-livery distribution only.
            if receipt.get("livery_count")!=1:
                raise ValueError("Approve one livery per package")
            a=next((a for a in catalog["aircraft"] if a["aircraft_id"]==metadata["aircraft_id"]),None)
            if a is None or not a["visible"]:
                raise ValueError("Unknown or hidden aircraft")
            p={k:metadata[k] for k in ("package_id","version","install_target","name","description")}
            p.update(file_id=upload_id,sha256=receipt["sha256"],size_bytes=receipt["size_bytes"],
                     creator=receipt["discord_id"])
            validate_package(dict(a,enabled=True),p)
            old=[x for x in a["packages"] if x["package_id"]==p["package_id"]]
            if old and (len(old)!=1 or version(p["version"])<=version(old[0]["version"]) or p["install_target"]!=old[0]["install_target"]):
                raise ValueError("Version or target conflict")
            final = self.packages/upload_id
            next_revision = catalog["revision"] + 1
            if final.exists():
                # Only an interrupted operation for the next unpublished revision can be retried.
                previous = bounded_json(safe_directory(final)/"approval.json")
                if (not isinstance(previous, dict)
                        or previous.get("catalog_revision") != next_revision
                        or previous.get("receipt") != receipt
                        or previous.get("metadata") != metadata
                        or previous.get("moderator") != moderator):
                    raise ValueError("Immutable upload already stored; review signed catalog and evidence")
            if ((not final.exists() and len(list(self.packages.iterdir())) >= 2000)
                    or shutil.disk_usage(self.packages).free < receipt["size_bytes"] + 128*1024**2):
                raise ValueError("Approved storage capacity")
            report = inspect_upload(q, w, upload_id, scanner)
            if (report.get("status") != "scan_passed_pending_moderation"
                    or report.get("publication_authorized") is not False
                    or report.get("sha256") != receipt["sha256"]
                    or report.get("upload_id") != upload_id
                    or report.get("archive_files_scanned") != 1
                    or type(report.get("files_scanned")) is not int
                    or not 1 <= report["files_scanned"] <= receipt["entries"]
                    or any(report.get(field) != receipt[field]
                           for field in ("entries", "expanded_bytes", "livery_count"))):
                raise ValueError("Scan evidence mismatch")
            tmp = create_staging_directory(self.packages, ".approval-")
            try:
                staged = tmp/"record"
                staged.mkdir(mode=0o750)
                archive = staged/"package.zip"
                snapshot(folder/"package.zip", archive, receipt, Limits())
                with archive.open("r+b") as package_file:
                    os.fsync(package_file.fileno())
                details = validate_zip(archive, Limits())
                if any(receipt[field] != value for field, value in details.items()):
                    raise ValueError("Receipt details changed")
                with zipfile.ZipFile(archive) as z:
                    root = z.infolist()[0].filename.split("/")[0]
                    p["previews"] = gallery_from_zip(z, root, staged)
                for preview in staged.glob("*.jpg"):
                    with preview.open("r+b") as image:
                        os.fsync(image.fileno())
                evidence = {
                    "schema": 1, "decision": "approved", "catalog_revision": next_revision,
                    "receipt": receipt, "scan": report, "moderator": moderator,
                    "approved_at": int(time.time()), "metadata": metadata, "previews": p["previews"],
                }
                evidence_raw = canonical(evidence)
                p["approval_sha256"] = hashlib.sha256(evidence_raw).hexdigest()
                with (staged/"approval.json").open("xb") as output:
                    output.write(evidence_raw)
                    output.flush()
                    os.fsync(output.fileno())
                sync_directory(staged)
                if final.exists():
                    # The previous attempt is unreachable from the catalog and held in the
                    # temporary directory until the replacement is ready.
                    final.rename(tmp/"interrupted")
                staged.rename(final)
                sync_directory(self.packages)
            finally:
                shutil.rmtree(tmp)
            a["packages"]=[x for x in a["packages"] if x["package_id"]!=p["package_id"]]+[p]
            a["enabled"]=True
            catalog["revision"] = next_revision
            self.write_catalog(catalog,key)
            return p

    def preview(self,upload_id,index,kind,key):
        if not re.fullmatch(r"[0-9a-f]{32}",upload_id) or type(index) is not int or not 1<=index<=5 or kind not in ("full","thumb"):
            raise FileNotFoundError()
        catalog=verify_catalog(self.envelope(key),key)
        entry=next((p for a in catalog["aircraft"] if a["visible"] for p in a["packages"] if p["file_id"]==upload_id),None)
        if entry is None: raise FileNotFoundError()
        image=next((p[kind] for p in entry.get("previews",[]) if p["index"]==index),None)
        if image is None: raise FileNotFoundError()
        with safe_file(self.packages/upload_id/f"{index:02d}-{kind}.jpg").open("rb") as f:
            raw=f.read(image["size_bytes"]+1)
        if len(raw)!=image["size_bytes"] or hashlib.sha256(raw).hexdigest()!=image["sha256"]:
            raise ValueError("Stored preview changed")
        return raw

    def open_package(self,upload_id,key):
        if not re.fullmatch(r"[0-9a-f]{32}",upload_id):
            raise FileNotFoundError()
        catalog=verify_catalog(self.envelope(key),key)
        entry=next((p for a in catalog["aircraft"] if a["visible"] for p in a["packages"] if p["file_id"]==upload_id),None)
        if entry is None:
            raise FileNotFoundError()
        path=safe_file(self.packages/upload_id/"package.zip")
        f=path.open("rb")
        try:
            h=hashlib.sha256()
            total=0
            while block:=f.read(64*1024):
                total+=len(block)
                if total>entry["size_bytes"]:
                    raise ValueError("Stored package changed")
                h.update(block)
            if total!=entry["size_bytes"] or h.hexdigest()!=entry["sha256"]:
                raise ValueError("Stored package changed")
            f.seek(0)
            return f,entry
        except Exception:
            f.close()
            raise

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--store",required=True)
    cli.add_argument("--key")
    sub=cli.add_subparsers(dest="action",required=True)
    init=sub.add_parser("initialize")
    init.add_argument("--template",required=True)
    sub.add_parser("renew")
    queue=sub.add_parser("queue")
    queue.add_argument("--quarantine",required=True)
    reject=sub.add_parser("reject")
    for n in ("quarantine","upload-id","moderator","reason"): reject.add_argument("--"+n,required=True)
    approve=sub.add_parser("approve")
    for n in ("quarantine","workspace","upload-id","clamscan","database","metadata","moderator"):
        approve.add_argument("--"+n,required=True)
    a=cli.parse_args()
    store=Store(a.store)
    if a.action=="queue":
        print(json.dumps(store.queue(a.quarantine),indent=2))
        return 0
    if a.action=="reject":
        store.reject(a.quarantine,a.upload_id,a.moderator,a.reason)
        return 0
    if not a.key: cli.error("--key is required for initialize, renew and approve")
    key_path = safe_file(a.key).resolve()
    private_only = [store.root, Path(__file__).resolve().parent]
    if a.action == "approve":
        private_only.extend((safe_directory(a.quarantine), safe_directory(a.workspace)))
    if any(key_path.is_relative_to(root) for root in private_only):
        cli.error("--key must be outside source, approved, quarantine and inspection directories")
    key=private_key(key_path)
    if a.action=="renew":
        store.renew(key)
    elif a.action=="initialize":
        store.initialize(bounded_json(a.template),key)
    else:
        print(json.dumps(store.approve(a.quarantine,a.workspace,a.upload_id,
              ClamAV(a.clamscan,a.database),key,bounded_json(a.metadata),a.moderator)))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
