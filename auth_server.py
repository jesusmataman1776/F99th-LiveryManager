"""Single-process development OAuth broker; deploy behind trusted HTTPS."""
import hashlib
import hmac
import os
import re
import secrets
import time
import threading
from urllib.parse import urlencode, urlsplit
import requests
from flask import Flask, request, jsonify, redirect, abort
from auth_policy import GUILD_ID, POLICY, member_allowed

API = "https://discord.com/api/v10"
FLOW_TTL = 300
SESSION_TTL = 3600

def create_app():
    client = os.environ["DISCORD_CLIENT_ID"]
    secret = os.environ["DISCORD_CLIENT_SECRET"]
    base = os.environ["F99TH_AUTH_URL"].rstrip("/")
    u = urlsplit(base)
    if not client.isdigit() or not secret or u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment or u.path:
        raise ValueError("Invalid OAuth server configuration")
    callback = base + "/auth/callback"
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 4096
    flows, states, sessions = {}, {}, {}
    lock = threading.RLock()
    def now(): return time.monotonic()
    def purge():
        for mapping in (flows, states, sessions):
            for key, value in list(mapping.items()):
                if value["expires"] <= now(): mapping.pop(key, None)
    def body():
        value = request.get_json(silent=True)
        if not isinstance(value, dict): abort(400)
        return value
    def discord_get(path, token):
        r = requests.get(API + path, headers={"Authorization":"Bearer "+token}, timeout=10, allow_redirects=False)
        r.raise_for_status()
        if r.status_code != 200: raise ValueError("Unexpected Discord response")
        return r.json()
    def verify(token, expected_id=None):
        user = discord_get("/users/@me", token)
        ident = user.get("id")
        if not isinstance(ident,str) or not ident.isdigit() or user.get("bot") or (expected_id is not None and ident != expected_id):
            raise PermissionError("Invalid identity")
        member = discord_get("/users/@me/guilds/"+GUILD_ID+"/member", token)
        if not member_allowed(member): raise PermissionError("Required role missing")
        return ident
    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"]="no-store"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response
    @app.post("/auth/start")
    def start():
        challenge=body().get("challenge")
        if not isinstance(challenge,str) or not re.fullmatch(r"[0-9a-f]{64}",challenge): abort(400)
        with lock:
            purge()
            if len(flows)>=100: abort(429)
            flow=secrets.token_urlsafe(32)
            flows[flow]={"challenge":challenge,"expires":now()+FLOW_TTL,"status":"new"}
        return jsonify(flow_id=flow,authorize_url=base+"/auth/browser?"+urlencode({"flow":flow}))
    @app.get("/auth/browser")
    def browser():
        with lock:
            purge()
            flow=request.args.get("flow","")
            f=flows.get(flow)
            if not f or f["status"]!="new": abort(400)
            state=secrets.token_urlsafe(32)
            states[state]={"flow":flow,"expires":f["expires"]}
            f["status"]="waiting"
        return redirect("https://discord.com/oauth2/authorize?"+urlencode({
            "client_id":client,"response_type":"code","redirect_uri":callback,
            "scope":"identify guilds.members.read","state":state,"prompt":"consent"}))
    @app.get("/auth/callback")
    def oauth_callback():
        with lock:
            purge()
            entry=states.pop(request.args.get("state",""),None)
            if not entry: abort(400)
            f=flows.get(entry["flow"])
            if not f or f["status"]!="waiting": abort(400)
            f["status"]="processing"
        try:
            code=request.args.get("code")
            if not code or request.args.get("error"): raise PermissionError()
            r=requests.post("https://discord.com/api/oauth2/token", data={
                "client_id":client,"client_secret":secret,"grant_type":"authorization_code",
                "code":code,"redirect_uri":callback},timeout=10,allow_redirects=False)
            r.raise_for_status()
            if r.status_code!=200: raise ValueError()
            tokens=r.json()
            if not {"identify","guilds.members.read"}.issubset(set(tokens.get("scope","").split())): raise PermissionError()
            access=tokens["access_token"]
            ident=verify(access)
            lifetime=min(SESSION_TTL,int(tokens["expires_in"]))
            if lifetime<=0: raise PermissionError()
            with lock:
                if flows.get(entry["flow"]) is not f or f["expires"]<=now(): raise PermissionError()
                f.update(status="ready",access=access,discord_id=ident,session_expiry=now()+lifetime)
            app.logger.info("Discord membership and role verified: %s",ident)
            return "Discord access verified. Return to Livery Manager and select Complete sign-in."
        except Exception:
            with lock: flows.pop(entry["flow"],None)
            app.logger.warning("Discord authorization denied or unavailable")
            return "Authorization failed. Return to the application and start a new login.",403
    @app.post("/auth/finish")
    def finish():
        data=body()
        flow,proof=data.get("flow_id"),data.get("proof")
        if not isinstance(flow,str) or not isinstance(proof,str) or len(proof)>256: abort(400)
        with lock:
            purge()
            f=flows.get(flow)
            if not f or not hmac.compare_digest(f["challenge"],hashlib.sha256(proof.encode()).hexdigest()): abort(403)
            if f["status"]!="ready": return jsonify(error="Login not completed"),409
            if f["session_expiry"]<=now() or len(sessions)>=100: abort(403)
            token=secrets.token_urlsafe(48)
            sessions[hashlib.sha256(token.encode()).hexdigest()]={"access":f["access"],"discord_id":f["discord_id"],"expires":f["session_expiry"]}
            flows.pop(flow)
        return jsonify(session_token=token)
    @app.post("/auth/check")
    def check():
        permission=body().get("permission")
        auth=request.headers.get("Authorization","")
        if not auth.startswith("Bearer ") or len(auth)>300: abort(401)
        key=hashlib.sha256(auth[7:].encode()).hexdigest()
        with lock:
            purge()
            s=sessions.get(key)
        if not s: abort(401)
        try:
            ident=verify(s["access"],s["discord_id"])
            with lock:
                if sessions.get(key) is not s or s["expires"]<=now(): raise PermissionError()
            # Publication remains disabled until server-side upload authorization exists.
            if permission!="member": return jsonify(authorized=False,policy=POLICY),403
            return jsonify(authorized=True,discord_id=ident,policy=POLICY)
        except Exception:
            with lock: sessions.pop(key,None)
            app.logger.warning("Session authorization denied or unavailable")
            return jsonify(authorized=False,policy=POLICY),403
    return app

if __name__=="__main__":
    from waitress import serve
    serve(create_app(),host="127.0.0.1",port=8766,threads=4)
