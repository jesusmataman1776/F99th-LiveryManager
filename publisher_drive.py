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
        client_file,["https://www.googleapis.com/auth/drive.readonly"])
    credentials=flow.run_local_server(port=0)
    return build("drive","v3",credentials=credentials,cache_discovery=False)

def catalog(service):
    raw=service.files().get_media(fileId=MANIFEST_ID).execute()
    return parse(raw)

def publish(service,release,expected,log):
    """Direct publication is disabled in this development branch."""
    raise PermissionError("Direct Drive publication disabled; submit to quarantine for review")
