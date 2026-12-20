"""Development quarantine. No publication, execution, extraction or download API."""
import errno
import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import struct
import uuid
import zipfile
import zlib
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from proposal import validate_proposal

@dataclass(frozen=True)
class Limits:
    archive: int = 256 * 1024**2
    expanded: int = 1024**3
    member: int = 128 * 1024**2
    files: int = 2000
    ratio: int = 200
    central: int = 4 * 1024**2
    quota: int = 2 * 1024**3
    packages: int = 100

class Rejected(ValueError):
    pass

class Busy(RuntimeError):
    pass

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _().+&'!-]{0,119}\Z")
RESERVED = {"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}
MAGIC = {".dds": b"DDS ", ".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff",
         ".jpeg": b"\xff\xd8\xff", ".bmp": b"BM"}

def part_ok(part):
    return bool(NAME.fullmatch(part)) and not part.endswith((" ", ".")) and part.split(".")[0].rstrip().upper() not in RESERVED

def no_link(path):
    info = path.lstat()
    return not stat.S_ISLNK(info.st_mode) and not (getattr(info,"st_file_attributes",0) & 0x400)

@contextmanager
def operator_lock(path, busy_message):
    """Keep the lock filename stable. The OS releases the lock if its owner exits."""
    if (path.exists() or path.is_symlink()) and not no_link(path):
        raise ValueError("Unsafe operator lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & 0x400):
            raise ValueError("Unsafe operator lock")
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            raise Busy(busy_message) from None
        yield
    finally:
        os.close(fd)


def sync_directory(path):
    # Windows does not offer portable directory fsync via Python's os module.
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def create_staging_directory(root, prefix):
    # Inherit the provisioned parent ACL, including operator or broker read permissions.
    path = root/(prefix+uuid.uuid4().hex)
    path.mkdir(mode=0o750)
    return path


def validate_zip(path, limits):
    """Bound central directory before ZipFile parses it; stream-check each member."""
    size = path.stat().st_size
    with path.open("rb") as f:
        if size < 22 or f.read(4) != b"PK\x03\x04":
            raise Rejected("zip_format")
        f.seek(-22,2)
        sig,disk,cd_disk,on_disk,count,cd_size,cd_offset,comment = struct.unpack("<4s4H2LH",f.read(22))
        if (sig != b"PK\x05\x06" or disk or cd_disk or comment or count != on_disk
                or not 0 < count <= limits.files or cd_size > limits.central
                or cd_offset + cd_size != size-22):
            raise Rejected("zip_directory")
    entries, spelling, kinds, roots, descriptions = set(), {}, {}, set(), set()
    total = 0
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) != count:
                raise Rejected("zip_count")
            for item in infos:
                name = item.orig_filename
                directory = item.is_dir()
                parts = (name[:-1] if directory else name).split("/")
                if (name != item.filename or len(parts)>12 or len(name)>240
                        or not all(part_ok(p) for p in parts)):
                    raise Rejected("zip_path")
                key = "/".join(parts).casefold()
                if key in entries:
                    raise Rejected("zip_duplicate")
                entries.add(key)
                for i in range(1,len(parts)+1):
                    prefix = "/".join(parts[:i])
                    folded = prefix.casefold()
                    if spelling.setdefault(folded,prefix) != prefix:
                        raise Rejected("zip_case_collision")
                    kind = "dir" if i<len(parts) or directory else "file"
                    if kinds.setdefault(folded,kind) != kind:
                        raise Rejected("zip_path_conflict")
                mode = (item.external_attr >> 16) & 0o170000
                if (mode not in (0,stat.S_IFDIR if directory else stat.S_IFREG)
                        or item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED)
                        or item.header_offset < 0 or item.header_offset >= cd_offset):
                    raise Rejected("zip_entry_type")
                roots.add(parts[0])
                if directory:
                    if item.file_size:
                        raise Rejected("zip_directory_data")
                    continue
                if len(parts)<2 or not 0 < item.file_size <= limits.member:
                    raise Rejected("zip_member_size")
                total += item.file_size
                if total>limits.expanded or item.file_size>max(1,item.compress_size)*limits.ratio:
                    raise Rejected("zip_expansion")
                suffix = Path(parts[-1]).suffix.lower()
                lua = len(parts)==2 and parts[-1]=="description.lua"
                if not lua and suffix not in MAGIC:
                    raise Rejected("file_type")
                if lua and item.file_size>256*1024:
                    raise Rejected("lua_size")
                with z.open(item) as src:
                    prefix = src.read(128)
                    read = len(prefix)
                    if lua:
                        data = prefix + src.read(256*1024+1)
                        if len(data)!=item.file_size or b"\0" in data:
                            raise Rejected("lua_content")
                        try:
                            text = data.decode("utf-8-sig")
                            if not text.strip() or any(ord(c)<32 and c not in "\t\r\n" for c in text):
                                raise Rejected("lua_content")
                        except UnicodeError:
                            raise Rejected("lua_content") from None
                        descriptions.add(parts[0])
                    else:
                        if not prefix.startswith(MAGIC[suffix]):
                            raise Rejected("file_signature")
                        while block := src.read(64*1024):
                            read += len(block)
                            if read>item.file_size:
                                raise Rejected("zip_member_size")
                        if read!=item.file_size:
                            raise Rejected("zip_member_size")
            if not roots or roots != descriptions:
                raise Rejected("missing_description")
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError, zlib.error) as exc:
        if isinstance(exc, Rejected):
            raise
        raise Rejected("zip_invalid") from None
    return {"entries":count,"expanded_bytes":total,"livery_count":len(roots)}

class Quarantine:
    def __init__(self, root, limits=Limits()):
        root = Path(root)
        if not root.is_absolute() or not root.is_dir() or not all(no_link(p) for p in (root,*root.parents)):
            raise ValueError("Quarantine requires a pre-provisioned absolute non-linked directory")
        root = root.resolve()
        source = Path(__file__).resolve().parent
        if root.is_relative_to(source) or source.is_relative_to(root):
            raise ValueError("Quarantine must be outside the source directory")
        self.root, self.limits = root, limits
        self.identity = root.stat()

    def check_root(self):
        if (not all(no_link(p) for p in (self.root, *self.root.parents))
                or not os.path.samestat(self.identity, self.root.stat())):
            raise Busy("quarantine_storage_invalid")

    @contextmanager
    def stage(self, stream, length, expected, *, single_livery=False):
        if not 0 < length <= self.limits.archive:
            raise Rejected("upload_size")
        self.check_root()
        with operator_lock(self.root / ".upload.lock", "upload_busy"):
            with self._stage(stream, length, expected, single_livery) as commit:
                yield commit

    @contextmanager
    def _stage(self, stream, length, expected, single_livery):
        folder = identity = None
        try:
            used = count = 0
            for item in self.root.iterdir():
                if item.name == ".upload.lock":
                    continue
                if not no_link(item) or not item.is_dir():
                    raise Busy("quarantine_storage_invalid")
                count += 1
                if count >= self.limits.packages:
                    raise Busy("quarantine_capacity")
                for f in item.iterdir():
                    info = f.lstat()
                    if not no_link(f) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise Busy("quarantine_storage_invalid")
                    used += info.st_size
            if (count >= self.limits.packages or used+length+4096>self.limits.quota
                    or shutil.disk_usage(self.root).free < length+4096+64*1024**2):
                raise Busy("quarantine_capacity")
            folder = create_staging_directory(self.root, ".incoming-")
            identity = folder.stat()
            archive = folder/"package.zip"
            digest = hashlib.sha256()
            size = 0
            with archive.open("xb") as out:
                while size<length:
                    block = stream.read(min(64*1024,length-size))
                    if not block:
                        raise Rejected("upload_truncated")
                    size += len(block)
                    if size>length or size>self.limits.archive:
                        raise Rejected("upload_size")
                    digest.update(block)
                    out.write(block)
                out.flush()
                os.fsync(out.fileno())
            actual = digest.hexdigest()
            if not hmac.compare_digest(actual,expected):
                raise Rejected("checksum_mismatch")
            details = validate_zip(archive,self.limits)
            if single_livery and details["livery_count"] != 1:
                raise Rejected("one_livery_required")

            def commit(discord_id, proposed=None, *, guard=nullcontext):
                nonlocal folder
                if folder is None:
                    raise Rejected("already_committed")
                if not isinstance(discord_id, str) or not re.fullmatch(r"[0-9]{1,22}", discord_id):
                    raise Rejected("invalid_uploader")
                if proposed is not None:
                    validate_proposal(proposed)
                self.check_root()
                if not no_link(folder) or not os.path.samestat(identity, folder.stat()):
                    raise Busy("quarantine_storage_invalid")
                info = archive.lstat()
                if (not no_link(archive) or not stat.S_ISREG(info.st_mode)
                        or info.st_nlink != 1 or info.st_size != size):
                    raise Rejected("staged_archive_changed")
                with archive.open("rb") as src:
                    if not hmac.compare_digest(hashlib.file_digest(src, "sha256").hexdigest(), actual):
                        raise Rejected("staged_archive_changed")
                upload_id = uuid.uuid4().hex
                meta = {"upload_id":upload_id,"discord_id":discord_id,"sha256":actual,
                        "size_bytes":size,"status":"quarantined_pending_scan",
                        "received_at":datetime.now(timezone.utc).isoformat(),**details}
                if proposed is not None:
                    meta["proposed"]=proposed
                with (folder/"receipt.json").open("x",encoding="utf-8") as f:
                    json.dump(meta,f,sort_keys=True,ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                sync_directory(folder)
                with guard():
                    folder.rename(self.root/upload_id)
                    folder = None
                sync_directory(self.root)
                return meta
            yield commit
        finally:
            if identity is not None and folder is not None and folder.exists():
                self.check_root()
                if no_link(folder) and os.path.samestat(identity, folder.stat()):
                    shutil.rmtree(folder)
