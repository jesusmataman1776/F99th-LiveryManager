"""Offline backend security regression tests; no live Discord credentials."""
import base64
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
        self.params = parse_qs(urlsplit(r.location).query)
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

    def test_membership_loss_revokes(self):
        h = self.session()
        self.roles = []
        self.assertEqual(self.check(h).status_code, 200)
        self.roles = None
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

    def test_pkce_per_flow(self):
        _, state = self.flow()
        challenge, = self.params["code_challenge"]
        self.assertEqual(self.params["code_challenge_method"], ["S256"])
        self.assertNotIn("code_verifier", self.params)
        self.flow()
        self.assertNotEqual(self.params["code_challenge"], [challenge])
        self.assertEqual(self.callback(state).status_code, 200)
        args = self.post_mock.call_args.kwargs
        verifier = args["data"]["code_verifier"]
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        self.assertEqual(base64.urlsafe_b64encode(digest).decode().rstrip("="), challenge)
        self.assertFalse(args["allow_redirects"])

    def test_other_browser_cannot_consume_state(self):
        _, state = self.flow()
        other = self.app.test_client()
        r = other.get("/auth/callback", query_string={"state": state, "code": CODE})
        self.assertEqual(r.status_code, 400)
        self.post_mock.assert_not_called()
        self.assertEqual(self.callback(state).status_code, 200)

    def test_denied_consent_ends_login(self):
        flow, state = self.flow()
        r = self.c.get("/auth/callback", query_string={"state": state, "error": "access_denied"})
        self.assertEqual(r.status_code, 403)
        self.assertIn("Max-Age=0", r.headers["Set-Cookie"])
        self.assertEqual(self.finish(flow).status_code, 403)
        self.post_mock.assert_not_called()

    def test_revoke_only_once(self):
        h = self.session()
        self.post_mock.reset_mock()
        for _ in range(2):
            self.c.post("/auth/logout", headers=h)
        self.post_mock.assert_called_once_with(
            "https://discord.com/api/oauth2/token/revoke",
            auth=("123456789", "mock-client-secret"),
            data={"token": ACCESS, "token_type_hint": "access_token"},
            timeout=8, allow_redirects=False)

    def test_disconnect_during_logout(self):
        h = self.session()
        self.post_mock.side_effect = auth_server.requests.Timeout(ACCESS)
        with self.assertLogs(self.app.logger, level="INFO") as logs:
            self.assertTrue(self.c.post("/auth/logout", headers=h).json["revoked"])
        self.assertEqual(self.check(h).status_code, 401)
        self.assertIn('"confirmed":false', str(logs.output))
        self.assertNotIn(ACCESS, str(logs.output))

    def test_pending_and_bot_denied(self):
        for user, member in (({"id": IDENT, "bot": True}, {"roles":[]}),
                             ({"id": IDENT}, {"pending":True, "roles":[SKIN_MAKER_ID]})):
            self.get_mock.side_effect = [self.reply(user), self.reply(member)]
            flow, state = self.flow()
            self.assertEqual(self.callback(state).status_code, 403)
            self.assertEqual(self.finish(flow).status_code, 403)

    def test_failed_exchange_has_no_fallback_or_sensitive_audit(self):
        self.post_mock.side_effect = auth_server.requests.Timeout(CODE)
        with self.assertLogs(self.app.logger, level="INFO") as logs:
            flow, state = self.flow()
            self.assertEqual(self.callback(state).status_code, 403)
            self.assertEqual(self.callback(state).status_code, 400)
            self.assertEqual(self.finish(flow).status_code, 403)
        self.post_mock.assert_called_once()
        for value in (flow, state, CODE, self.post_mock.call_args.kwargs["data"]["code_verifier"]):
            self.assertNotIn(value, str(logs.output))

    def test_ambiguous_callback_rejected(self):
        flow, state = self.flow()
        response = self.c.get("/auth/callback", query_string={"state":state, "code":[CODE, CODE]})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.finish(flow).status_code, 403)
        self.post_mock.assert_not_called()

    def test_login_checks_f99th_squadron_guild(self):
        self.session()
        self.assertEqual(self.get_mock.call_args.args[0],
                         "https://discord.com/api/v10/users/@me/guilds/302322959140519936/member")

    def test_logout_closes_sibling_even_when_discord_is_offline(self):
        first, second = self.session(), self.session()
        self.post_mock.side_effect = auth_server.requests.Timeout()
        self.c.post("/auth/logout", headers=first)
        self.assertEqual(self.check(second).status_code, 401)

    def test_logout_invalidates_ready_and_pending_signins(self):
        h = self.session()
        ready, state = self.flow()
        self.assertEqual(self.callback(state).status_code, 200)
        _, pending = self.flow()
        self.c.post("/auth/logout", headers=h)
        self.assertEqual(self.finish(ready).status_code, 403)
        self.assertEqual(self.callback(pending).status_code, 403)
        self.assertEqual(self.check(self.session()).status_code, 200)

    def test_logout_isolated_by_identity(self):
        first = self.session()
        with patch(__name__ + ".IDENT", "987654321"):
            second = self.session()
            self.c.post("/auth/logout", headers=first)
            self.assertEqual(self.check(second).status_code, 200)

    def test_login_started_during_revocation_is_denied(self):
        h = self.session()
        pending = []
        def revoke(*args, **kwargs):
            pending.append(self.flow()[1])
            return self.reply({})
        self.post_mock.side_effect = revoke
        self.c.post("/auth/logout", headers=h)
        self.post_mock.side_effect = self.discord_post
        self.assertEqual(self.callback(pending[0]).status_code, 403)

    def test_account_loses_membership_across_sessions(self):
        first, second = self.session(), self.session()
        self.roles = None
        self.assertEqual(self.check(first).status_code, 403)
        self.roles = []
        self.assertEqual(self.check(second).status_code, 401)

    def test_expiry_during_revalidation(self):
        h = self.session()
        def delayed(url, **kwargs):
            self.t = 3600
            return self.discord_get(url, **kwargs)
        self.get_mock.side_effect = delayed
        self.assertEqual(self.check(h).status_code, 403)
        self.assertEqual(self.check(h).status_code, 401)

    def test_discord_404_revokes_other_session(self):
        first, other = self.session(), self.session()
        missing = auth_server.requests.Response()
        missing.status_code = 404
        self.get_mock.side_effect = [self.reply({"id": IDENT}), missing]
        self.assertEqual(self.check(first).status_code, 403)
        self.assertEqual(self.check(other).status_code, 401)
