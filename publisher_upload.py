"""Submit a prepared ZIP to the development quarantine, never publish it."""
import hashlib
import base64
import json
from pathlib import Path
import re
import requests
from discord_gate import Gate, AuthorizationError

MAX_UPLOAD = 256 * 1024**2

def submit(gate: Gate, archive, proposed=None):
    if not gate.token:
        raise AuthorizationError("Discord sign-in required")
    path = Path(archive)
    if path.suffix.lower() != ".zip" or not path.is_file():
        raise ValueError("Select a ZIP package")
    # Use the same open file for hashing and transmission; the server verifies both.
    with path.open("rb") as f:
        digest = hashlib.sha256()
        length = 0
        while block := f.read(64*1024):
            length += len(block)
            if length > MAX_UPLOAD:
                raise ValueError("Package exceeds development limit")
            digest.update(block)
        if not length:
            raise ValueError("Empty package")
        expected = digest.hexdigest()
        f.seek(0)
        extra={}
        if proposed is not None:
            raw=json.dumps(proposed,ensure_ascii=True,separators=(",",":")).encode("ascii")
            if len(raw)>1800: raise ValueError("Release proposal exceeds limit")
            extra["X-F99th-Proposal"]=base64.b64encode(raw).decode("ascii")
        try:
            with requests.post(gate.base+"/uploads",data=f,headers={
                "Authorization":"Bearer "+gate.token,
                "Content-Type":"application/zip",
                "Content-Length":str(length),
                "X-Content-SHA256":expected,
                "Accept":"application/json",**extra},allow_redirects=False,timeout=(15,300),stream=True) as r:
                if r.status_code in (401,403):
                    gate.clear()
                    raise AuthorizationError("Upload authorization denied")
                if r.status_code != 202:
                    raise RuntimeError("Quarantine submission rejected (HTTP %d)" % r.status_code)
                raw = r.raw.read(65537,decode_content=True)
                if len(raw)>65536:
                    raise ValueError("Invalid quarantine receipt")
                receipt = json.loads(raw)
                if (not isinstance(receipt,dict) or receipt.get("status")!="quarantined_pending_scan"
                        or receipt.get("sha256")!=expected or receipt.get("size_bytes")!=length
                        or not isinstance(receipt.get("upload_id"),str)
                        or not re.fullmatch(r"[0-9a-f]{32}",receipt["upload_id"])):
                    raise ValueError("Invalid quarantine receipt")
                if proposed is not None and receipt.get("proposed")!=proposed: raise ValueError("Proposal receipt mismatch")
                return receipt
        except requests.RequestException:
            raise RuntimeError("Quarantine submission outcome unconfirmed; do not retry blindly") from None
