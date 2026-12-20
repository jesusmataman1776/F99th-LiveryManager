"""Single-process development OAuth broker; deploy behind trusted HTTPS."""
import base64
from contextlib import contextmanager
import hashlib
import json
from datetime import datetime, timezone
import logging
from logging.handlers import RotatingFileHandler
import hmac
import os
import re
import secrets
import time
import threading
from urllib.parse import urlencode, urlsplit
import requests
from flask import Flask, request, jsonify, redirect, abort, g
from auth_policy import GUILD_ID, POLICY, member_allowed, publisher_allowed
from proposal import decode_proposal
from quarantine import Quarantine, Rejected, Busy, Limits
from quarantine_inspect import overlaps
from secure_store import Store, public_key

API = "https://discord.com/api/v10"
FLOW_TTL = 300
SESSION_TTL = 3600
RATE_WINDOW = 60
GLOBAL_LIMIT = 600
RATE_LIMITS = {"start": 10, "browser": 20, "oauth_callback": 20,
               "finish": 30, "check": 60, "logout": 30, "upload": 3, "catalog": 30, "package_download": 12, "preview_download": 60}
BEARER = re.compile(r"[A-Za-z0-9_-]{32,256}")

class MembershipLost(PermissionError):
    """Discord no longer confirms current squadron membership."""


def create_app(clock=None):
    client = os.environ["DISCORD_CLIENT_ID"]
    secret = os.environ["DISCORD_CLIENT_SECRET"]
    base = os.environ["F99TH_AUTH_URL"].rstrip("/")
    u = urlsplit(base)
    if not client.isdigit() or not secret or u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment or u.path:
        raise ValueError("Invalid OAuth server configuration")
    callback = base + "/auth/callback"
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 4096
    root = os.environ.get("F99TH_QUARANTINE_DIR")
    quarantine = Quarantine(root) if root else None
    store_path=os.environ.get("F99TH_APPROVED_STORE")
    pubkey_path=os.environ.get("F99TH_CATALOG_PUBLIC_KEY")
    if bool(store_path)!=bool(pubkey_path):
        raise ValueError("Incomplete secure distribution configuration")
    store=Store(store_path) if store_path else None
    if quarantine and store and overlaps(quarantine.root, store.root):
        raise ValueError("Quarantine and approved storage must be separate")
    catalog_key=public_key(pubkey_path) if pubkey_path else None
    flows, states, sessions = {}, {}, {}
    revoking = set()
    lock = threading.RLock()
    now = clock or time.monotonic
    app.logger.setLevel(logging.INFO)
    rate_window = None
    rate_counts = {}
    global_count = 0

    def audit(event, **fields):
        # Never include request URLs, headers, tokens, proofs, OAuth codes or exceptions.
        app.logger.info("AUTH_AUDIT %s", json.dumps({"event": event, "timestamp": datetime.now(timezone.utc).isoformat(), **fields},
                                                   separators=(",", ":"), sort_keys=True))

    def bearer_key():
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or not BEARER.fullmatch(auth[7:]):
            abort(401)
        return hashlib.sha256(auth[7:].encode()).hexdigest()

    @app.before_request
    def limit_requests():
        nonlocal rate_window, global_count
        endpoint = request.endpoint
        if endpoint not in RATE_LIMITS:
            return
        # Do not trust X-Forwarded-For or other client-supplied addresses.
        # Behind the reverse proxy, this is a conservative shared loopback budget.
        key = (request.remote_addr or "unknown", endpoint)
        with lock:
            window = int(now() // RATE_WINDOW)
            if window != rate_window:
                rate_window = window
                rate_counts.clear()
                global_count = 0
            if global_count >= GLOBAL_LIMIT or rate_counts.get(key, 0) >= RATE_LIMITS[endpoint]:
                retry = max(1, int((window + 1) * RATE_WINDOW - now()) + 1)
                response = jsonify(error="Rate limit exceeded")
                response.status_code = 429
                response.headers["Retry-After"] = str(retry)
                return response
            global_count += 1
            rate_counts[key] = rate_counts.get(key, 0) + 1

    def purge():
        for mapping in (flows, states, sessions):
            for key, value in list(mapping.items()):
                if value["expires"] <= now():
                    mapping.pop(key, None)
                    if mapping is sessions:
                        audit("session_expired", discord_id=value["discord_id"])

    def end_account(ident, reason):
        # Caller holds lock. Pending callbacks may not know their identity yet.
        for key, session in list(sessions.items()):
            if session["discord_id"] == ident:
                del sessions[key]
                audit("session_revoked", discord_id=ident, reason=reason)
        for flow, record in list(flows.items()):
            if record.get("discord_id") == ident:
                del flows[flow]
            else:
                record["blocked"].add(ident)

    def failed_check(key, session, error):
        with lock:
            if sessions.get(key) is not session:
                return
            if isinstance(error, MembershipLost):
                end_account(session["discord_id"], "membership_lost")
            else:
                del sessions[key]
                audit("session_revoked", discord_id=session["discord_id"], reason="verification_failed")

    def body():
        value = request.get_json(silent=True)
        if not isinstance(value, dict): abort(400)
        return value
    def discord_get(path, token):
        r = requests.get(API + path, headers={"Authorization":"Bearer "+token}, timeout=10, allow_redirects=False)
        r.raise_for_status()
        if r.status_code != 200: raise ValueError("Unexpected Discord response")
        return r.json()
    def verify(token, expected_id=None, require_publisher=False):
        user = discord_get("/users/@me", token)
        ident = user.get("id")
        if not isinstance(ident,str) or not ident.isdigit() or user.get("bot") or (expected_id is not None and ident != expected_id):
            raise PermissionError("Invalid identity")
        try:
            member = discord_get("/users/@me/guilds/"+GUILD_ID+"/member", token)
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                raise MembershipLost() from None
            raise
        if not member_allowed(member):
            raise MembershipLost()
        if require_publisher and not publisher_allowed(member): raise PermissionError("Publisher role required")
        return ident
    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"]="no-store"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Content-Type-Options"]="nosniff"
        endpoint = request.endpoint
        if endpoint in RATE_LIMITS:
            fields = {"endpoint": endpoint, "status": response.status_code}
            if getattr(g, "discord_id", None):
                fields["discord_id"] = g.discord_id
            audit("request", **fields)
        return response
    @app.post("/auth/start")
    def start():
        challenge=body().get("challenge")
        if not isinstance(challenge,str) or not re.fullmatch(r"[0-9a-f]{64}",challenge): abort(400)
        with lock:
            purge()
            if len(flows)>=100: abort(429)
            flow=secrets.token_urlsafe(32)
            flows[flow]={"challenge":challenge,"expires":now()+FLOW_TTL,"status":"new","blocked":set(revoking)}
        return jsonify(flow_id=flow,authorize_url=base+"/auth/browser?"+urlencode({"flow":flow}))
    @app.get("/auth/browser")
    def browser():
        with lock:
            purge()
            flow=request.args.get("flow","")
            f=flows.get(flow)
            if not f or f["status"]!="new": abort(400)
            state=secrets.token_urlsafe(32)
            binding=secrets.token_urlsafe(32)
            verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(
                hashlib.sha256(verifier.encode("ascii")).digest()
            ).rstrip(b"=").decode("ascii")
            states[state]={
                "verifier": verifier, "flow": flow, "expires": f["expires"],
                "binding": hashlib.sha256(binding.encode()).hexdigest(),
            }
            f["status"]="waiting"
        response = redirect("https://discord.com/oauth2/authorize?"+urlencode({
            "client_id":client,"response_type":"code",
            "code_challenge":challenge,"code_challenge_method":"S256","redirect_uri":callback,
            "scope":"identify guilds.members.read","state":state,"prompt":"consent"}))
        response.set_cookie("__Host-f99th-oauth-"+state,binding,max_age=FLOW_TTL,secure=True,httponly=True,samesite="Lax",path="/")
        return response
    @app.get("/auth/callback")
    def oauth_callback():
        with lock:
            purge()
            if len(request.args.getlist("state")) != 1: abort(400)
            state=request.args.get("state","")
            entry=states.get(state)
            if not entry: abort(400)
            binding=request.cookies.get("__Host-f99th-oauth-"+state,"")
            if not hmac.compare_digest(entry["binding"],hashlib.sha256(binding.encode()).hexdigest()): abort(400)
            states.pop(state)
            f=flows.get(entry["flow"])
            if not f or f["status"]!="waiting": abort(400)
            f["status"]="processing"
        try:
            code=request.args.get("code")
            if not code or len(request.args.getlist("code")) != 1 or "error" in request.args: raise PermissionError()
            exchange_started = now()
            r=requests.post("https://discord.com/api/oauth2/token", data={
                "client_id":client,"client_secret":secret,"grant_type":"authorization_code",
                "code":code,"code_verifier":entry["verifier"],"redirect_uri":callback},timeout=10,allow_redirects=False)
            r.raise_for_status()
            if r.status_code!=200: raise ValueError()
            tokens=r.json()
            if not {"identify","guilds.members.read"}.issubset(set(tokens.get("scope","").split())): raise PermissionError()
            access=tokens["access_token"]
            if not isinstance(access,str) or not access: raise PermissionError()
            lifetime=tokens["expires_in"]
            if type(lifetime) is not int or lifetime<=0: raise PermissionError()
            expiry=exchange_started+min(SESSION_TTL,lifetime)
            ident=verify(access)
            with lock:
                if flows.get(entry["flow"]) is not f or f["expires"]<=now() or expiry<=now(): raise PermissionError()
                if ident in f["blocked"] or ident in revoking:
                    raise PermissionError()
                f.update(status="ready",access=access,discord_id=ident,session_expiry=expiry)
            g.discord_id = ident
            response=app.make_response("Discord access verified. Return to the F99th application and select Complete sign-in.")
            response.delete_cookie("__Host-f99th-oauth-"+state,path="/",secure=True,httponly=True,samesite="Lax")
            return response
        except Exception:
            with lock: flows.pop(entry["flow"],None)
            response = app.make_response(("Authorization failed. Start a new login.", 403))
            response.delete_cookie("__Host-f99th-oauth-"+state,path="/",secure=True,httponly=True,samesite="Lax")
            return response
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
            audit("session_started", discord_id=f["discord_id"])
            g.discord_id = f["discord_id"]
        return jsonify(session_token=token)
    @app.post("/auth/check")
    def check():
        permission=body().get("permission")
        if permission == "upload":
            _, ident = upload_identity(bearer_key())
            if quarantine is None:
                abort(503)
            return jsonify(authorized=True, discord_id=ident, policy=POLICY)
        key=bearer_key()
        with lock:
            purge()
            s=sessions.get(key)
        if not s: abort(401)
        g.discord_id = s["discord_id"]
        try:
            ident=verify(s["access"],s["discord_id"])
            with lock:
                if sessions.get(key) is not s or s["expires"]<=now(): raise PermissionError()
            # Uploads require separate checks at /uploads. Publication is offline.
            if permission!="member": return jsonify(authorized=False,policy=POLICY),403
            return jsonify(authorized=True,discord_id=ident,policy=POLICY)
        except Exception as exc:
            failed_check(key, s, exc)
            return jsonify(authorized=False,policy=POLICY),403

    def upload_identity(key, require_uploader=True):
        with lock:
            purge()
            session = sessions.get(key)
        if not session:
            abort(401)
        g.discord_id = session["discord_id"]
        try:
            ident = verify(session["access"],session["discord_id"],require_publisher=require_uploader)
        except Exception as exc:
            failed_check(key, session, exc)
            abort(403)
        with lock:
            if sessions.get(key) is not session or session["expires"]<=now():
                abort(401)
        return session, ident

    @app.post("/uploads")
    def upload():
        key = bearer_key()
        session, ident = upload_identity(key)
        if quarantine is None:
            abort(503)
        request.max_content_length = quarantine.limits.archive
        length = request.content_length
        if request.content_type != "application/zip" or request.headers.get("Content-Encoding"):
            abort(415)
        if length is None:
            abort(411)
        if not 0 < length <= quarantine.limits.archive:
            abort(413)
        checksum = request.headers.get("X-Content-SHA256","")
        if not re.fullmatch(r"[0-9a-f]{64}",checksum):
            abort(400)
        proposed=None
        encoded=request.headers.get("X-F99th-Proposal")
        if encoded is not None:
            try:
                proposed = decode_proposal(encoded)
            except (ValueError, RecursionError):
                abort(400)
        try:
            with quarantine.stage(request.stream,length,checksum,single_livery=True) as commit:
                @contextmanager
                def authorized_commit():
                    # Keep hashing and Discord network I/O outside the session lock.
                    current, verified = upload_identity(key)
                    with lock:
                        if (current is not session or verified != ident
                                or sessions.get(key) is not session or session["expires"] <= now()):
                            abort(401)
                        yield

                receipt = commit(ident, proposed, guard=authorized_commit)
                audit("upload_quarantined", discord_id=ident, upload_id=receipt["upload_id"],
                      sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
            return jsonify(receipt),202
        except Rejected as exc:
            audit("upload_rejected",discord_id=ident,reason=str(exc))
            return jsonify(error=str(exc)),400
        except Busy as exc:
            audit("upload_unavailable",discord_id=ident,reason=str(exc))
            return jsonify(error=str(exc)),503
        except (OSError, ValueError):
            audit("upload_storage_failure",discord_id=ident)
            return jsonify(error="quarantine unavailable"),503

    @app.get("/catalog")
    def catalog():
        key=bearer_key()
        upload_identity(key,require_uploader=False)
        if store is None:
            abort(503)
        try:
            return jsonify(store.envelope(catalog_key))
        except Exception:
            abort(503)

    @app.get("/packages/<upload_id>")
    def package_download(upload_id):
        key=bearer_key()
        upload_identity(key,require_uploader=False)
        if store is None:
            abort(503)
        try:
            f,entry=store.open_package(upload_id,catalog_key)
        except FileNotFoundError:
            abort(404)
        except Exception:
            abort(503)
        try:
            session, ident = upload_identity(key, require_uploader=False)

            def blocks():
                with f:
                    while chunk := f.read(64 * 1024):
                        with lock:
                            if sessions.get(key) is not session or session["expires"] <= now():
                                audit("download_stopped", discord_id=ident, reason="session_ended")
                                return
                        yield chunk

            response = app.response_class(blocks(), mimetype="application/zip")
            response.call_on_close(f.close)  # Includes HEAD and unstarted responses.
            response.headers.set("Content-Disposition", "attachment", filename=upload_id+".zip")
            response.content_length=entry["size_bytes"]
            return response
        except Exception:
            f.close()
            raise

    @app.get("/previews/<upload_id>/<int:index>/<kind>")
    def preview_download(upload_id,index,kind):
        key=bearer_key()
        upload_identity(key,require_uploader=False)
        if store is None: abort(503)
        try:
            raw=store.preview(upload_id,index,kind,catalog_key)
        except FileNotFoundError:
            abort(404)
        except Exception:
            abort(503)
        upload_identity(key,require_uploader=False)
        return app.response_class(raw,mimetype="image/jpeg")

    @app.post("/auth/logout")
    def logout():
        key = bearer_key()
        with lock:
            purge()
            s = sessions.get(key)
            if s:
                g.discord_id = s["discord_id"]
                revoking.add(g.discord_id)
                end_account(g.discord_id, "logout")
        # Complete local logout first. Never hold the session lock during network I/O.
        if s:
            try:
                result = requests.post(
                    "https://discord.com/api/oauth2/token/revoke",
                    auth=(client, secret),
                    data={"token": s["access"], "token_type_hint": "access_token"},
                    timeout=8, allow_redirects=False,
                )
                confirmed = result.status_code in (200, 204)
            except requests.RequestException:
                confirmed = False
            finally:
                with lock:
                    revoking.discard(s["discord_id"])
            audit("discord_revocation", discord_id=s["discord_id"], confirmed=confirmed)
        # Idempotent; do not disclose whether an unknown token ever existed.
        return jsonify(revoked=True)

    return app

if __name__=="__main__":
    from waitress import serve
    app = create_app()
    # Optional persistent audit sink. Provision a restricted, non-public directory first.
    audit_path = os.environ.get("F99TH_AUTH_AUDIT_FILE")
    if audit_path:
        handler = RotatingFileHandler(audit_path, maxBytes=5*1024*1024, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)sZ %(levelname)s %(message)s"))
        handler.formatter.converter = time.gmtime
        app.logger.addHandler(handler)
    serve(app,host="127.0.0.1",port=8766,threads=4,max_request_body_size=Limits().archive,connection_limit=32,channel_timeout=60)
