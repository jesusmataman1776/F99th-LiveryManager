"""Authenticated HTTPS distribution client. No unsigned fallback."""
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
import requests
from discord_gate import AuthorizationError
from secure_store import MAX_ENVELOPE, public_key, verify_catalog, canonical

def response(gate,path,accept):
    if not gate.token:
        raise AuthorizationError("Discord sign-in required")
    r=requests.get(gate.base+path,headers={"Authorization":"Bearer "+gate.token,"Accept":accept,
                                         "Accept-Encoding":"identity"},
                   allow_redirects=False,timeout=(15,60),stream=True)
    try:
        if r.status_code in (401,403):
            gate.clear()
            raise AuthorizationError("Distribution authorization denied")
        u=urlsplit(r.url)
        if r.status_code!=200 or u.scheme!="https" or u.netloc!=gate.origin or r.headers.get("Content-Encoding","identity").lower()!="identity":
            raise AuthorizationError("Unexpected distribution response")
        return r
    except Exception:
        r.close()
        raise

def read_bounded(r,limit):
    data=bytearray()
    for block in r.iter_content(chunk_size=64*1024):
        data.extend(block)
        if len(data)>limit:
            raise ValueError("Response exceeds configured limit")
    return bytes(data)

def remote_catalog(gate):
    configured=os.environ.get("F99TH_CATALOG_PUBLIC_KEY")
    if not configured:
        raise AuthorizationError("Configure a trusted catalog public key")
    key=public_key(Path(configured))
    with response(gate,"/catalog","application/json") as r:
        envelope=json.loads(read_bounded(r,MAX_ENVELOPE))
    revision=getattr(gate,"catalog_revision",0)
    catalog=verify_catalog(envelope,key,min_revision=revision)
    fingerprint=hashlib.sha256(canonical(catalog)).hexdigest()
    if getattr(gate,"catalog_fingerprint",None) and revision==catalog["revision"] and gate.catalog_fingerprint!=fingerprint:
        raise ValueError("Catalog revision reused")
    gate.catalog_revision=catalog["revision"]
    gate.catalog_fingerprint=fingerprint
    return catalog

def fetch_preview(gate,p,index,kind):
    fid=p["file_id"]
    if not re.fullmatch(r"[0-9a-f]{32}",fid) or type(index) is not int or kind not in ("full","thumb"):
        raise ValueError("Invalid preview request")
    entry=next(v[kind] for v in p["previews"] if v["index"]==index)
    with response(gate,f"/previews/{fid}/{index}/{kind}","image/jpeg") as r:
        raw=read_bounded(r,entry["size_bytes"])
    if len(raw)!=entry["size_bytes"] or hashlib.sha256(raw).hexdigest()!=entry["sha256"]:
        raise ValueError("Preview differs from signed catalog")
    return raw

def fetch_package(gate,p,dest):
    fid=p["file_id"]
    if not re.fullmatch(r"[0-9a-f]{32}",fid):
        raise ValueError("Invalid secure package ID")
    total=0
    h=hashlib.sha256()
    with response(gate,"/packages/"+fid,"application/zip") as r, Path(dest).open("xb") as f:
        for block in r.iter_content(chunk_size=64*1024):
            total+=len(block)
            if total>p["size_bytes"]:
                raise ValueError("Download exceeds signed size")
            h.update(block)
            f.write(block)
    if total!=p["size_bytes"] or h.hexdigest()!=p["sha256"].lower():
        raise ValueError("Download differs from signed catalog")
