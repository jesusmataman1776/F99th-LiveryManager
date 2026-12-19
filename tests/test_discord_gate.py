"""Offline tests for the desktop authorization state machine."""
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from io import BytesIO
from discord_gate import Gate, AuthorizationError, LoginPending, POLICY

BASE = "https://auth-test.invalid"
FLOW = "f" * 43
SESSION = "s" * 64
LOGIN = BASE + "/auth/browser?flow=" + FLOW

class GateTests(unittest.TestCase):
    def setUp(self):
        self.gate = Gate(BASE)

    def assert_cleared(self):
        self.assertIsNone(self.gate.token)
        self.assertIsNone(self.gate.flow)
        self.assertIsNone(self.gate.proof)

    def start(self):
        with patch.object(self.gate, "request", return_value={"flow_id": FLOW, "authorize_url": LOGIN}):
            self.assertEqual(self.gate.start(), LOGIN)

    def test_reject_invalid_base(self):
        for url in ("http://auth-test.invalid", BASE+"/other", BASE+"?x=y", "https://u:p@auth-test.invalid"):
            with self.subTest(url=url), self.assertRaises(AuthorizationError):
                Gate(url)

    def test_start_accepts_valid_flow(self):
        self.start()
        self.assertEqual(self.gate.flow, FLOW)
        self.assertTrue(self.gate.proof)
        self.assertIsNone(self.gate.token)

    def test_start_failure_clears_state(self):
        for url in ("http://auth-test.invalid/auth/browser", "https://other.invalid/auth/browser", BASE+"/other", LOGIN+"extra", LOGIN+"&flow="+FLOW):
            with self.subTest(url=url):
                with patch.object(self.gate, "request", return_value={"flow_id":FLOW,"authorize_url":url}):
                    with self.assertRaises(AuthorizationError):
                        self.gate.start()
                self.assert_cleared()

    def test_bad_flow_denied(self):
        with patch.object(self.gate, "request", return_value={"flow_id":"bad","authorize_url":LOGIN}):
            with self.assertRaises(AuthorizationError):
                self.gate.start()
        self.assert_cleared()

    def test_finish_before_start_denied(self):
        with self.assertRaises(AuthorizationError):
            self.gate.finish()

    def test_pending_login_preserves_flow_then_completes(self):
        self.start()
        proof = self.gate.proof
        with patch.object(self.gate, "request", side_effect=LoginPending("not ready")):
            with self.assertRaises(LoginPending):
                self.gate.finish()
        self.assertEqual(self.gate.flow, FLOW)
        self.assertEqual(self.gate.proof, proof)
        self.assertIsNone(self.gate.token)
        with patch.object(self.gate, "request", side_effect=[{"session_token":SESSION},{"authorized":True,"policy":POLICY,"discord_id":"42"}]):
            self.assertEqual(self.gate.finish()["discord_id"], "42")
        self.assertEqual(self.gate.token, SESSION)
        self.assertIsNone(self.gate.flow)
        self.assertIsNone(self.gate.proof)

    def test_finish_rejects_bad_session(self):
        self.start()
        with patch.object(self.gate, "request", return_value={"session_token":"bad"}):
            with self.assertRaises(AuthorizationError):
                self.gate.finish()
        self.assert_cleared()

    def test_check_failure_clears_session(self):
        for value in ({"authorized":False}, {"authorized":True,"policy":"wrong","discord_id":"42"},
                      {"authorized":True,"policy":POLICY,"discord_id":"invalid"}):
            self.gate.token=SESSION
            with patch.object(self.gate, "request", return_value=value):
                with self.assertRaises(AuthorizationError):
                    self.gate.check()
            self.assert_cleared()

    def test_network_failure_clears_session(self):
        self.gate.token=SESSION
        with patch.object(self.gate, "request", side_effect=AuthorizationError("offline")):
            with self.assertRaises(AuthorizationError):
                self.gate.check()
        self.assert_cleared()

    def test_http_409_is_retryable_only_for_finish(self):
        error=HTTPError(BASE,409,"pending",{},BytesIO())
        with patch("discord_gate.build_opener") as opener:
            opener.return_value.open.side_effect=error
            with self.assertRaises(LoginPending):
                self.gate.request("/auth/finish",{})
            with self.assertRaises(AuthorizationError) as ctx:
                self.gate.request("/auth/check",{})
            self.assertNotIsInstance(ctx.exception,LoginPending)

    def test_signout_clears_all_state(self):
        self.start()
        self.gate.token=SESSION
        self.gate.clear()
        self.assert_cleared()


class LogoutTests(unittest.TestCase):
    def test_logout_revokes_and_clears(self):
        gate=Gate(BASE)
        gate.token=SESSION
        with patch.object(gate,"request",return_value={"revoked":True}) as request:
            self.assertTrue(gate.logout())
            request.assert_called_once_with("/auth/logout",{})
        self.assertIsNone(gate.token)

    def test_logout_failure_still_clears(self):
        gate=Gate(BASE)
        gate.token=SESSION
        with patch.object(gate,"request",side_effect=AuthorizationError("offline")):
            with self.assertRaises(AuthorizationError):
                gate.logout()
        self.assertIsNone(gate.token)

    def test_logout_requires_confirmation(self):
        gate=Gate(BASE)
        gate.token=SESSION
        with patch.object(gate,"request",return_value={"revoked":False}):
            with self.assertRaises(AuthorizationError):
                gate.logout()
        self.assertIsNone(gate.token)
