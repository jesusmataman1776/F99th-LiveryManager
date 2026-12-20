"""Fail-closed HTTPS client for the trusted F99th authorization service."""
import hashlib
import json
import re
import secrets
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

POLICY = "f99th-role-upload-v3"
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,256}")

class AuthorizationError(RuntimeError):
    pass

class LoginPending(AuthorizationError):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AuthorizationError("Unexpected authorization redirect")

class Gate:
    def __init__(self, base):
        u = urlsplit(base)
        if (u.scheme != "https" or not u.hostname or u.username or u.password
                or u.query or u.fragment or u.path not in ("", "/")):
            raise AuthorizationError("Configure a trusted HTTPS authorization service")
        self.base = base.rstrip("/")
        self.origin = urlsplit(self.base).netloc
        self.clear()

    def clear(self):
        self.token = self.flow = self.proof = None

    def request(self, path, payload):
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        try:
            with build_opener(NoRedirect()).open(
                Request(self.base + path, data=json.dumps(payload).encode(), headers=headers),
                timeout=15
            ) as r:
                u = urlsplit(r.geturl())
                if u.scheme != "https" or u.netloc != self.origin:
                    raise AuthorizationError("Unexpected authorization host")
                raw = r.read(65537)
            if len(raw) > 65536:
                raise AuthorizationError("Invalid authorization response")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise AuthorizationError("Invalid authorization response")
            return result
        except HTTPError as exc:
            if path == "/auth/finish" and exc.code == 409:
                raise LoginPending("Complete Discord login in the browser and try again.") from None
            if path == "/auth/check" and payload.get("permission") == "upload":
                if exc.code == 403:
                    raise AuthorizationError("Upload denied. Check squadron membership and your Skin Makers or mission builder role.") from None
                if exc.code == 503:
                    raise AuthorizationError("Upload quarantine unavailable.") from None
            raise AuthorizationError("Authorization request rejected") from None
        except AuthorizationError:
            raise
        except (OSError, ValueError):
            raise AuthorizationError("Authorization service unavailable or invalid") from None

    def start(self):
        self.clear()
        try:
            self.proof = secrets.token_urlsafe(32)
            r = self.request("/auth/start", {"challenge": hashlib.sha256(self.proof.encode()).hexdigest()})
            flow, url = r.get("flow_id"), r.get("authorize_url")
            if not isinstance(flow, str) or not TOKEN.fullmatch(flow) or not isinstance(url, str):
                raise AuthorizationError("Invalid login response")
            u = urlsplit(url)
            if (u.scheme != "https" or u.netloc != self.origin or u.username or u.password
                    or u.path != "/auth/browser" or u.fragment or u.query != "flow=" + flow):
                raise AuthorizationError("Unexpected login URL")
            self.flow = flow
            return url
        except Exception:
            self.clear()
            raise

    def finish(self, permission="member"):
        if not self.flow or not self.proof:
            raise AuthorizationError("Start Discord sign-in first")
        try:
            r = self.request("/auth/finish", {"flow_id": self.flow, "proof": self.proof})
            token = r.get("session_token")
            if not isinstance(token, str) or not TOKEN.fullmatch(token):
                raise AuthorizationError("Invalid login response")
            self.flow = self.proof = None
            self.token = token
            return self.check(permission)
        except LoginPending:
            raise
        except Exception:
            self.clear()
            raise

    def logout(self):
        try:
            if self.token:
                result = self.request("/auth/logout", {})
                if result.get("revoked") is not True:
                    raise AuthorizationError("Server revocation not confirmed")
            return True
        finally:
            self.clear()

    def check(self, permission="member"):
        try:
            if not self.token:
                raise AuthorizationError("Discord sign-in required")
            r = self.request("/auth/check", {"permission": permission})
            if (r.get("policy") != POLICY or r.get("authorized") is not True
                    or not isinstance(r.get("discord_id"), str) or not r["discord_id"].isdigit()):
                raise AuthorizationError("F99th authorization denied")
            return r
        except Exception:
            self.clear()
            raise
