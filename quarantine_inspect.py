"""Offline inspection of quarantined uploads; never grants publication authority."""
import argparse
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from proposal import validate_proposal
from quarantine import Limits, Rejected, Busy, no_link, operator_lock, part_ok, validate_zip

class ScanBlocked(RuntimeError):
    pass

def safe_directory(path):
    p = Path(path)
    if not p.is_absolute() or not p.is_dir() or not all(no_link(x) for x in (p, *p.parents)):
        raise ScanBlocked("unsafe_directory")
    return p.resolve()

def safe_file(path):
    p = Path(path)
    if not p.is_absolute() or not p.is_file() or not all(no_link(x) for x in (p, *p.parents)):
        raise ScanBlocked("unsafe_file")
    return p

def overlaps(a,b):
    return a.is_relative_to(b) or b.is_relative_to(a)

class ClamAV:
    """Use the configured trusted executable and official signature directory."""
    def __init__(self, executable, database, timeout=300):
        self.executable = safe_file(executable)
        if self.executable.name.lower() not in ("clamscan.exe", "clamscan"):
            raise ScanBlocked("invalid_scanner")
        self.database = safe_directory(database)
        if not 0 < timeout <= 600:
            raise ValueError("Invalid scan timeout")
        self.timeout = timeout

    def scan(self, target, expected_files, temp_dir):
        args = [str(self.executable), "--database="+str(self.database),
                "--official-db-only=yes", "--fail-if-cvd-older-than=2",
                "--alert-exceeds-max=yes", "--scan-archive=yes",
                "--max-filesize=256M", "--max-scansize=1536M",
                "--max-files=4096", "--max-recursion=20",
                "--max-dir-recursion=20", "--follow-dir-symlinks=0",
                "--follow-file-symlinks=0", "--recursive", "--infected",
                "--tempdir="+str(temp_dir), str(target)]
        try:
            r = subprocess.run(args, shell=False, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=self.timeout,
                               cwd=str(self.executable.parent),
                               env={**os.environ, "LC_ALL":"C"})
        except (OSError, subprocess.TimeoutExpired):
            raise ScanBlocked("scanner_unavailable") from None
        if r.returncode == 1:
            raise ScanBlocked("scanner_alert")
        if r.returncode != 0 or r.stderr.strip():
            raise ScanBlocked("scanner_error")
        text = r.stdout.decode("utf-8", errors="replace")
        def count(label):
            matches = re.findall(r"(?m)^"+re.escape(label)+r":\s*(\d+)\s*$",text)
            if len(matches)!=1:
                raise ScanBlocked("scanner_summary_invalid")
            return int(matches[0])
        if (count("Known viruses")<=0 or count("Scanned files")!=expected_files
                or count("Infected files")!=0):
            raise ScanBlocked("scanner_coverage_incomplete")
        if "Total errors:" in text and count("Total errors")!=0:
            raise ScanBlocked("scanner_error")
        if re.search(r"(?im)\b(?:ERROR|WARNING|SKIPPED|FOUND)\b",text):
            raise ScanBlocked("scanner_warning")
        return {"scanned_files":expected_files}

def read_receipt(folder, upload_id, limits):
    receipt = safe_file(folder/"receipt.json")
    with receipt.open("rb") as f:
        raw=f.read(4097)
    if len(raw)>4096:
        raise ScanBlocked("receipt_invalid")
    try:
        data=json.loads(raw)
    except (ValueError, UnicodeError):
        raise ScanBlocked("receipt_invalid") from None
    if (not isinstance(data,dict) or data.get("upload_id")!=upload_id
            or data.get("status")!="quarantined_pending_scan"
            or not isinstance(data.get("discord_id"),str)
            or not re.fullmatch(r"[0-9]{1,22}",data["discord_id"])
            or not isinstance(data.get("received_at"),str)
            or type(data.get("entries")) is not int or not 1<=data["entries"]
            or type(data.get("livery_count")) is not int or not 1<=data["livery_count"]<=data["entries"]
            or type(data.get("expanded_bytes")) is not int or not 1<=data["expanded_bytes"]
            or not isinstance(data.get("sha256"),str)
            or not re.fullmatch(r"[0-9a-f]{64}",data["sha256"])
            or type(data.get("size_bytes")) is not int
            or not 0<data["size_bytes"]<=limits.archive):
        raise ScanBlocked("receipt_invalid")
    if "proposed" in data:
        try:
            validate_proposal(data["proposed"])
        except ValueError:
            raise ScanBlocked("receipt_invalid") from None
    return data

def snapshot(source, dest, receipt, limits):
    digest=hashlib.sha256()
    size=0
    with safe_file(source).open("rb") as inp, dest.open("xb") as out:
        while block:=inp.read(64*1024):
            size+=len(block)
            if size>receipt["size_bytes"] or size>limits.archive:
                raise ScanBlocked("archive_size_mismatch")
            digest.update(block)
            out.write(block)
    if size!=receipt["size_bytes"] or not hmac.compare_digest(digest.hexdigest(),receipt["sha256"]):
        raise ScanBlocked("archive_checksum_mismatch")

def extract_bounded(archive, dest, limits, details):
    """Only use a validated private snapshot and a new empty directory."""
    total=files=0
    with zipfile.ZipFile(archive) as z:
        infos=z.infolist()
        if len(infos)!=details["entries"] or len(infos)>limits.files:
            raise ScanBlocked("entry_count_mismatch")
        for item in infos:
            parts=(item.filename[:-1] if item.is_dir() else item.filename).split("/")
            if len(parts)>12 or not all(part_ok(p) for p in parts):
                raise ScanBlocked("unsafe_extraction_path")
            target=dest.joinpath(*parts)
            if item.is_dir():
                target.mkdir(parents=True,exist_ok=True)
                continue
            target.parent.mkdir(parents=True,exist_ok=True)
            if not all(no_link(p) for p in (target.parent,*target.parent.parents)):
                raise ScanBlocked("unsafe_extraction_path")
            size=0
            with z.open(item) as inp, target.open("xb") as out:
                while block:=inp.read(64*1024):
                    size+=len(block)
                    total+=len(block)
                    if size>item.file_size or size>limits.member or total>limits.expanded:
                        raise ScanBlocked("extraction_limit")
                    out.write(block)
            if size!=item.file_size:
                raise ScanBlocked("extraction_size_mismatch")
            files+=1
    if not files or total!=details["expanded_bytes"]:
        raise ScanBlocked("extraction_coverage_mismatch")
    return files

def inspect_upload(quarantine, workspace, upload_id, scanner, limits=Limits()):
    """Returns scan evidence only; the original quarantine receipt stays unchanged."""
    root=safe_directory(quarantine)
    work=safe_directory(workspace)
    source = Path(__file__).resolve().parent
    if overlaps(root,work) or overlaps(work,source) or overlaps(root,source):
        raise ScanBlocked("workspace_not_isolated")
    if not isinstance(upload_id,str) or not re.fullmatch(r"[0-9a-f]{32}",upload_id):
        raise ScanBlocked("invalid_upload_id")
    folder=safe_directory(root/upload_id)
    receipt=read_receipt(folder,upload_id,limits)
    with operator_lock(work/".inspection.lock", "inspection_busy"):
        if shutil.disk_usage(work).free < receipt["size_bytes"]+limits.expanded+256*1024**2:
            raise ScanBlocked("inspection_capacity")
        with tempfile.TemporaryDirectory(prefix="inspect-",dir=work) as tmp:
            base=Path(tmp)
            archive=base/"package.zip"
            dest=base/"extracted"
            scan_tmp=base/"scanner-temp"
            dest.mkdir()
            scan_tmp.mkdir()
            snapshot(folder/"package.zip",archive,receipt,limits)
            details=validate_zip(archive,limits)
            if any(receipt[field] != value for field, value in details.items()):
                raise ScanBlocked("receipt_details_mismatch")
            scanner.scan(archive,1,scan_tmp)
            files=extract_bounded(archive,dest,limits,details)
            scanner.scan(dest,files,scan_tmp)
        return {"upload_id":upload_id,"sha256":receipt["sha256"],
                "status":"scan_passed_pending_moderation","publication_authorized":False,
                "files_scanned":files,"archive_files_scanned":1,**details,
                "inspected_at":datetime.now(timezone.utc).isoformat()}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--quarantine",required=True)
    p.add_argument("--workspace",required=True)
    p.add_argument("--upload-id",required=True)
    p.add_argument("--clamscan",required=True)
    p.add_argument("--database",required=True)
    a=p.parse_args()
    try:
        scanner=ClamAV(a.clamscan,a.database)
        report=inspect_upload(a.quarantine,a.workspace,a.upload_id,scanner)
    except (ScanBlocked,Rejected,Busy) as exc:
        report={"status":"inspection_blocked","reason":str(exc),"publication_authorized":False}
    except Exception:
        report={"status":"inspection_blocked","reason":"inspection_error","publication_authorized":False}
    print(json.dumps(report,sort_keys=True))
    return 0 if report["status"]=="scan_passed_pending_moderation" else 1

if __name__=="__main__":
    raise SystemExit(main())
