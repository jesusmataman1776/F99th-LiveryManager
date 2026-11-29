"""Authenticated Drive operations for the administrator Publisher."""
import io
import json
import tempfile
from pathlib import Path
from app import MANIFEST_ID, parse, LIMIT
from publisher import digest, finalize
from installer import download

def connect(client_file):
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    flow=InstalledAppFlow.from_client_secrets_file(
        client_file,["https://www.googleapis.com/auth/drive"])
    credentials=flow.run_local_server(port=0)
    return build("drive","v3",credentials=credentials,cache_discovery=False)

def catalog(service):
    raw=service.files().get_media(fileId=MANIFEST_ID).execute()
    return parse(raw)

def publish(service,release,expected,log):
    """Single-publisher procedure; keep old ZIPs and never overwrite them."""
    from googleapiclient.http import MediaFileUpload, MediaIoBaseUpload
    release=Path(release)
    draft=json.loads((release/"release-draft.json").read_text(encoding="utf-8"))
    p=draft["package"]
    archive=release/f"{p['package_id']}-{p['version']}.zip"
    if archive.stat().st_size!=p["size_bytes"] or digest(archive)!=p["sha256"]:
        raise ValueError("Prepared archive changed")
    current=catalog(service)
    if current!=expected or current["revision"]!=draft["base_revision"]:
        raise ValueError("Live catalog changed; prepare a new release")
    a=next(a for a in current["aircraft"] if a["aircraft_id"]==draft["aircraft_id"])
    if a["drive_folder_id"]!=draft["drive_folder_id"]:
        raise ValueError("Drive destination changed")
    # Validate candidate before upload.
    finalize(current,draft,"pending_upload")
    folder=service.files().get(fileId=a["drive_folder_id"],fields="id,mimeType,capabilities(canAddChildren)").execute()
    if folder["mimeType"]!="application/vnd.google-apps.folder" or not folder["capabilities"]["canAddChildren"]:
        raise PermissionError("No write access to aircraft folder")
    uploaded=service.files().create(
        body={"name":archive.name,"parents":[folder["id"]]},
        media_body=MediaFileUpload(str(archive),mimetype="application/zip",resumable=True),
        fields="id,size,sha256Checksum").execute()
    file_id=uploaded["id"]
    log.info("Uploaded package %s as %s",archive.name,file_id)
    if int(uploaded.get("size",-1))!=p["size_bytes"] or uploaded.get("sha256Checksum","").lower()!=p["sha256"]:
        raise ValueError("Drive size or checksum mismatch; unpublished ZIP retained: "+file_id)
    candidate=finalize(current,draft,file_id)
    raw=(json.dumps(candidate,indent=2)+"\n").encode("utf-8")
    if len(raw)>LIMIT: raise ValueError("Candidate exceeds client manifest limit")
    parse(raw)
    # Use the same unauthenticated download path as the deployed manager.
    with tempfile.TemporaryDirectory() as t:
        download(dict(p,file_id=file_id),Path(t)/"verify.zip")
    (release/"previous-manifest.json").write_text(json.dumps(current,indent=2),encoding="utf-8")
    (release/"candidate-manifest.json").write_bytes(raw)
    if catalog(service)!=current:
        raise ValueError("Catalog changed during upload; ZIP retained, manifest not published")
    service.files().update(fileId=MANIFEST_ID,media_body=MediaIoBaseUpload(io.BytesIO(raw),mimetype="application/json"),fields="id,version").execute()
    if catalog(service)!=candidate:
        raise RuntimeError("Manifest write attempted; readback differs. Inspect live manifest before retry.")
    log.info("Published manifest revision %s package %s",candidate["revision"],file_id)
    return candidate
