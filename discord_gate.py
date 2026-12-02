"""Client for a trusted HTTPS authorization service. No Discord secrets on desktop."""
import json
import re
import secrets
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AuthorizationError("Unexpected authorization redirect")

class AuthorizationError(RuntimeError):
    pass

class Gate:
    def __init__(self, base):
        u=urlsplit(base)
        if u.scheme!="https" or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise AuthorizationError("Configure a trusted HTTPS authorization service")
        self.base=base.rstrip("/")
        self.token=None
    def request(self,path,payload=None):
        headers={"Accept":"application/json"}
        if self.token: headers["Authorization"]="Bearer "+self.token
        data=None if payload is None else json.dumps(payload).encode()
        if data is not None: headers["Content-Type"]="application/json"
        with build_opener(NoRedirect()).open(Request(self.base+path,data=data,headers=headers),timeout=15) as r:
            if urlsplit(r.geturl()).netloc!=urlsplit(self.base).netloc:
                raise AuthorizationError("Unexpected authorization host")
            raw=r.read(65537)
        if len(raw)>65536: raise AuthorizationError("Invalid authorization response")
        result=json.loads(raw)
        if not isinstance(result,dict): raise AuthorizationError("Invalid authorization response")
        return result
    def start(self):
        self.token=None
        self.proof=secrets.token_urlsafe(32)
        import hashlib
        r=self.request("/auth/start",{"challenge":hashlib.sha256(self.proof.encode()).hexdigest()})
        self.flow=r["flow_id"]
        url=r["authorize_url"]
        u=urlsplit(url)
        if u.scheme!="https" or u.netloc!=urlsplit(self.base).netloc:
            raise AuthorizationError("Unexpected login URL")
        return url
    def finish(self):
        r=self.request("/auth/finish",{"flow_id":self.flow,"proof":self.proof})
        token=r.get("session_token")
        if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}",token):
            raise AuthorizationError("Login not completed")
        self.token=token
        try: return self.check()
        except Exception:
            self.token=None
            raise
    def check(self,permission="member"):
        if not self.token: raise AuthorizationError("Discord sign-in required")
        r=self.request("/auth/check",{"permission":permission})
        if r.get("policy") != "f99th-skin-maker-or-mission-builder-v1" or r.get("authorized") is not True or not isinstance(r.get("discord_id"),str) or not r["discord_id"].isdigit():
            self.token=None
            raise AuthorizationError("F99th authorization denied")
        return r
