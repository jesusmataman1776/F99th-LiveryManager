"""Offline backend security regression tests; no live Discord credentials."""
import hashlib
import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit, parse_qs
import auth_server
from auth_policy import SKIN_MAKER_ID, MISSION_BUILDER_ID

PROOF = "test-proof-not-secret"
CODE = "mock-callback-code"
ACCESS = "mock-discord-access"
IDENT = "123456789"

class BackendTests(unittest.TestCase):
    def setUp(self):
        self.t = 0
        self.env = patch.dict("os.environ", {
            "DISCORD_CLIENT_ID": "123456789",
            "DISCORD_CLIENT_SECRET": "mock-client-secret",
            "F99TH_AUTH_URL": "https://auth-test.invalid"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.app = auth_server.create_app(clock=lambda: self.t)
        self.app.testing = True
        self.c = self.app.test_client()
        self.roles = [SKIN_MAKER_ID]
        self.lifetime = 7200
        self.get = patch.object(auth_server.requests, "get", side_effect=self.discord_get)
        self.post = patch.object(auth_server.requests, "post", side_effect=self.discord_post)
        self.get_mock = self.get.start()
        self.post_mock = self.post.start()
        self.addCleanup(self.get.stop)
        self.addCleanup(self.post.stop)

    def reply(self, body):
        r = Mock(status_code=200)
        r.json.return_value = body
        return r

    def discord_get(self, url, **kwargs):
        return self.reply({"id": IDENT} if url.endswith("/users/@me") else {"roles": self.roles})

    def discord_post(self, *args, **kwargs):
        return self.reply({"scope": "identify guilds.members.read",
                           "access_token": ACCESS, "expires_in": self.lifetime})

    def flow(self):
        r = self.c.post("/auth/start", json={"challenge": hashlib.sha256(PROOF.encode()).hexdigest()})
        self.assertEqual(r.status_code, 200)
        flow = r.json["flow_id"]
        r = self.c.get("/auth/browser", query_string={"flow": flow})
        self.assertEqual(r.status_code, 302)
        state = parse_qs(urlsplit(r.location).query)["state"][0]
        return flow, state

    def callback(self, state):
        return self.c.get("/auth/callback", query_string={"state": state, "code": CODE})

    def finish(self, flow):
        return self.c.post("/auth/finish", json={"flow_id": flow, "proof": PROOF})

    def session(self):
        flow, state = self.flow()
        self.assertEqual(self.callback(state).status_code, 200)
        r = self.finish(flow)
        self.assertEqual(r.status_code, 200)
        return {"Authorization": "Bearer "+r.json["session_token"]}

    def check(self, headers, permission="member"):
        return self.c.post("/auth/check", json={"permission": permission}, headers=headers)

    def test_logout_revokes_and_is_idempotent(self):
        h = self.session()
        self.assertEqual(self.check(h).status_code, 200)
        for _ in range(2):
            r = self.c.post("/auth/logout", headers=h, json={})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json["revoked"])
        self.assertEqual(self.check(h).status_code, 401)

    def test_logout_invalid_bearer(self):
        for headers in ({}, {"Authorization": "Bearer short"}):
            self.assertEqual(self.c.post("/auth/logout", headers=headers).status_code, 401)

    def test_expired_flow_rejects_callback(self):
        flow, state = self.flow()
        self.t = 300
        self.assertEqual(self.callback(state).status_code, 400)
        self.assertEqual(self.finish(flow).status_code, 403)
        self.post_mock.assert_not_called()

    def test_expired_ready_flow_rejects_finish(self):
        flow, state = self.flow()
        self.assertEqual(self.callback(state).status_code, 200)
        self.t = 300
        self.assertEqual(self.finish(flow).status_code, 403)

    def test_session_capped_at_one_hour(self):
        h = self.session()
        self.t = 3599
        self.assertEqual(self.check(h).status_code, 200)
        self.t = 3600
        self.assertEqual(self.check(h).status_code, 401)

    def test_short_discord_lifetime(self):
        self.lifetime = 15
        h = self.session()
        self.t = 14
        self.assertEqual(self.check(h).status_code, 200)
        self.t = 15
        self.assertEqual(self.check(h).status_code, 401)

    def test_exchange_delay_counts_against_lifetime(self):
        self.lifetime = 15
        flow, state = self.flow()
        def delayed(*args, **kwargs):
            self.t = 15
            return self.discord_post()
        self.post_mock.side_effect = delayed
        self.assertEqual(self.callback(state).status_code, 403)
        self.assertEqual(self.finish(flow).status_code, 403)

    def test_invalid_lifetime_denied(self):
        self.lifetime = True
        flow, state = self.flow()
        self.assertEqual(self.callback(state).status_code, 403)

    def test_role_removal_revokes(self):
        h = self.session()
        self.roles = []
        self.assertEqual(self.check(h).status_code, 403)
        self.roles = [SKIN_MAKER_ID]
        self.assertEqual(self.check(h).status_code, 401)

    def test_discord_outage_revokes(self):
        h = self.session()
        self.get_mock.side_effect = OSError("mock offline")
        self.assertEqual(self.check(h).status_code, 403)
        self.assertEqual(self.check(h).status_code, 401)

    def test_mission_builder_allowed_publisher_denied(self):
        self.roles = [MISSION_BUILDER_ID]
        h = self.session()
        self.assertEqual(self.check(h).status_code, 200)
        self.assertEqual(self.check(h,"publisher").status_code, 403)
        self.assertEqual(self.check(h).status_code, 200)

    def test_state_and_finish_replay(self):
        flow,state = self.flow()
        self.assertEqual(self.callback(state).status_code, 200)
        self.assertEqual(self.callback(state).status_code, 400)
        self.assertEqual(self.finish(flow).status_code, 200)
        self.assertEqual(self.finish(flow).status_code, 403)

    def test_per_peer_rate_and_reset(self):
        for _ in range(10):
            self.assertEqual(self.c.post("/auth/start",json={}).status_code,400)
        r = self.c.post("/auth/start",json={},headers={"X-Forwarded-For":"192.0.2.22"})
        self.assertEqual(r.status_code,429)
        self.assertGreater(int(r.headers["Retry-After"]),0)
        self.t = 60
        self.assertEqual(self.c.post("/auth/start",json={}).status_code,400)

    def test_global_budget(self):
        with patch.object(auth_server,"GLOBAL_LIMIT",3):
            for i in range(3):
                self.assertEqual(self.c.post("/auth/start",json={},environ_overrides={"REMOTE_ADDR":f"192.0.2.{i+1}"}).status_code,400)
            self.assertEqual(self.c.post("/auth/check",json={},environ_overrides={"REMOTE_ADDR":"192.0.2.9"}).status_code,429)

    def test_audit_redaction_and_revocation(self):
        with self.assertLogs(self.app.logger,level="INFO") as logs:
            h = self.session()
            self.assertEqual(self.check(h).status_code,200)
            self.c.post("/auth/logout",headers=h,json={})
        messages = [r.getMessage() for r in logs.records]
        entries = [json.loads(m.split("AUTH_AUDIT ",1)[1]) for m in messages if m.startswith("AUTH_AUDIT ")]
        self.assertTrue(any(e.get("reason")=="logout" and e.get("discord_id")==IDENT for e in entries))
        self.assertTrue(all("timestamp" in e for e in entries))
        for secret in (PROOF,CODE,ACCESS,h["Authorization"][7:],"mock-client-secret"):
            self.assertNotIn(secret," ".join(messages))

    def test_expiry_audited(self):
        h = self.session()
        self.t = 3600
        with self.assertLogs(self.app.logger,level="INFO") as logs:
            self.assertEqual(self.check(h).status_code,401)
        self.assertTrue(any('"event":"session_expired"' in line for line in logs.output))
