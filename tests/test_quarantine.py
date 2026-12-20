"""Quarantine security tests. All files and Discord responses are synthetic."""
import hashlib
import io
import json
import os
import stat
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
import auth_server
from auth_policy import SKIN_MAKER_ID, MISSION_BUILDER_ID
from quarantine import Limits, Quarantine, Rejected, Busy
from publisher_drive import publish
from publisher_upload import submit
from discord_gate import Gate, AuthorizationError
from unittest.mock import Mock

IDENT = "123456789"
PROOF = "test-proof-not-secret"
LUA = b'name = "F99th Test"\n'
DDS = b"DDS " + bytes(range(1,64))

def archive(entries=None, compression=zipfile.ZIP_DEFLATED):
    f=io.BytesIO()
    with zipfile.ZipFile(f,"w",compression=compression) as z:
        for name,body in entries if entries is not None else [("Hornet/description.lua",LUA),("Hornet/paint.dds",DDS)]:
            z.writestr(name,body)
    return f.getvalue()

class UploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.t=0
        self.roles=[SKIN_MAKER_ID]
        self.env=patch.dict(os.environ,{"DISCORD_CLIENT_ID":"123456789",
            "DISCORD_CLIENT_SECRET":"mock-only","F99TH_AUTH_URL":"https://auth-test.invalid",
            "F99TH_QUARANTINE_DIR":str(self.root)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.app=auth_server.create_app(clock=lambda:self.t)
        self.app.testing=True
        self.c=self.app.test_client()
        self.get=patch.object(auth_server.requests,"get",side_effect=self.discord_get)
        self.post=patch.object(auth_server.requests,"post",return_value=self.reply({
            "scope":"identify guilds.members.read","access_token":"mock-access","expires_in":3600}))
        self.get_mock=self.get.start()
        self.post.start()
        self.addCleanup(self.get.stop)
        self.addCleanup(self.post.stop)

    @staticmethod
    def reply(body):
        r=Mock(status_code=200)
        r.json.return_value=body
        return r

    def discord_get(self,url,**kwargs):
        return self.reply({"id":IDENT} if url.endswith("/users/@me") else {"roles":self.roles})

    def login(self):
        r=self.c.post("/auth/start",json={"challenge":hashlib.sha256(PROOF.encode()).hexdigest()})
        self.assertEqual(r.status_code,200)
        flow=r.json["flow_id"]
        r=self.c.get("/auth/browser",query_string={"flow":flow})
        state=parse_qs(urlsplit(r.location).query)["state"][0]
        self.assertEqual(self.c.get("/auth/callback",query_string={"state":state,"code":"mock"}).status_code,200)
        r=self.c.post("/auth/finish",json={"flow_id":flow,"proof":PROOF})
        self.assertEqual(r.status_code,200)
        return r.json["session_token"]

    def upload(self,data,token=None,checksum=None,media="application/zip",headers=None):
        h={"X-Content-SHA256":checksum if checksum is not None else hashlib.sha256(data).hexdigest()}
        if token:
            h["Authorization"]="Bearer "+token
        h.update(headers or {})
        return self.c.post("/uploads",data=data,content_type=media,headers=h)

    def empty(self):
        self.assertEqual([p for p in self.root.iterdir() if p.name != ".upload.lock"], [])

    def test_valid_quarantined_receipt_and_no_publication(self):
        token=self.login()
        data=archive()
        r=self.upload(data,token,headers={"X-Discord-ID":"999","X-Publish":"true"})
        self.assertEqual(r.status_code,202,r.get_data(as_text=True))
        self.assertEqual(r.json["status"],"quarantined_pending_scan")
        self.assertEqual(r.json["discord_id"],IDENT)
        self.assertEqual(r.json["sha256"],hashlib.sha256(data).hexdigest())
        p=self.root/r.json["upload_id"]
        self.assertEqual((p/"package.zip").read_bytes(),data)
        self.assertEqual(json.loads((p/"receipt.json").read_text()),r.json)
        self.assertEqual(sorted(x.name for x in p.iterdir()),["package.zip","receipt.json"])
        self.assertEqual(self.c.get("/uploads/"+r.json["upload_id"]).status_code,404)
        self.assertEqual(self.c.post("/publish",json={}).status_code,404)
        self.assertEqual(self.c.post("/auth/check",headers={"Authorization":"Bearer "+token},json={"permission":"publisher"}).status_code,403)

    def check_upload(self, token):
        return self.c.post("/auth/check", json={"permission":"upload"},
                           headers={"Authorization":"Bearer "+token})

    def test_upload_permission_and_recheck(self):
        for role in (SKIN_MAKER_ID, MISSION_BUILDER_ID):
            self.roles = [role]
            token = self.login()
            self.assertTrue(self.check_upload(token).json["authorized"])
            self.roles = []
            self.assertEqual(self.upload(archive(), token).status_code, 403)
            self.empty()

    def test_regular_member_cannot_submit(self):
        self.roles = []
        token = self.login()
        self.assertEqual(self.check_upload(token).status_code, 403)
        self.assertEqual(self.upload(archive(), token).status_code, 401)
        self.empty()

    def test_either_role_can_submit_without_individual_approval(self):
        for role in (SKIN_MAKER_ID, MISSION_BUILDER_ID):
            with self.subTest(role=role):
                self.roles = [role]
                token = self.login()
                self.assertTrue(self.check_upload(token).json["authorized"])
                receipt = self.upload(archive(), token)
                self.assertEqual(receipt.status_code, 202)
                self.assertEqual(receipt.json["status"], "quarantined_pending_scan")
                self.assertEqual(receipt.json["discord_id"], IDENT)

    def test_preflight_requires_configured_quarantine(self):
        with patch.dict(os.environ, {"F99TH_QUARANTINE_DIR":""}):
            self.c = auth_server.create_app(clock=lambda:self.t).test_client()
        self.assertEqual(self.check_upload(self.login()).status_code, 503)

    def test_gate_requests_upload_at_finish(self):
        gate = Gate("https://auth-test.invalid")
        gate.flow, gate.proof = "x"*43, "y"*43
        with patch.object(gate, "request", return_value={"session_token":"s"*64}), patch.object(gate, "check") as check:
            gate.finish("upload")
            check.assert_called_once_with("upload")

    def test_multiple_liveries_rejected_at_intake(self):
        data = archive([("One/description.lua", LUA), ("Two/description.lua", LUA)])
        r = self.upload(data, self.login())
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json["error"], "one_livery_required")
        self.empty()

    def test_no_token(self):
        self.assertEqual(self.upload(archive()).status_code,401)
        self.empty()

    def test_unknown_token(self):
        self.assertEqual(self.upload(archive(),"x"*64).status_code,401)
        self.empty()

    def test_role_removed(self):
        token=self.login()
        self.roles=[]
        self.assertEqual(self.upload(archive(),token).status_code,403)
        self.assertEqual(self.upload(archive(),token).status_code,401)
        self.empty()

    def test_legacy_list_and_claimed_role_cannot_grant_upload(self):
        self.roles = ["999"]
        with patch.dict(os.environ, {"F99TH_UPLOAD_DISCORD_IDS": IDENT}):
            self.c = auth_server.create_app(clock=lambda:self.t).test_client()
        response = self.upload(archive(), self.login(), headers={"X-Discord-Role": SKIN_MAKER_ID})
        self.assertEqual(response.status_code, 403)
        self.empty()

    def test_legacy_list_cannot_block_qualified_role(self):
        with patch.dict(os.environ, {"F99TH_UPLOAD_DISCORD_IDS":"987654321"}):
            self.c = auth_server.create_app(clock=lambda:self.t).test_client()
        self.assertEqual(self.upload(archive(), self.login()).status_code, 202)

    def test_expired_session(self):
        token=self.login()
        self.t=3600
        self.assertEqual(self.upload(archive(),token).status_code,401)
        self.empty()

    def test_revoked_session(self):
        token=self.login()
        self.c.post("/auth/logout",headers={"Authorization":"Bearer "+token})
        self.assertEqual(self.upload(archive(),token).status_code,401)
        self.empty()

    def test_disabled_quarantine(self):
        with patch.dict(os.environ,{"F99TH_QUARANTINE_DIR":""}):
            self.app=auth_server.create_app(clock=lambda:self.t)
            self.c=self.app.test_client()
        self.assertEqual(self.upload(archive(),self.login()).status_code,503)
        self.empty()

    def test_checksum_mismatch(self):
        self.assertEqual(self.upload(archive(),self.login(),"0"*64).status_code,400)
        self.empty()

    def test_checksum_missing(self):
        self.assertEqual(self.upload(archive(),self.login(),"").status_code,400)
        self.empty()

    def test_media_type(self):
        self.assertEqual(self.upload(archive(),self.login(),media="application/octet-stream").status_code,415)
        self.empty()

    def test_content_encoding(self):
        self.assertEqual(self.upload(archive(),self.login(),headers={"Content-Encoding":"gzip"}).status_code,415)
        self.empty()

    def test_zero_size(self):
        token=self.login()
        r=self.c.post("/uploads",data=b"",content_type="application/zip",headers={"Authorization":"Bearer "+token,"X-Content-SHA256":hashlib.sha256(b"").hexdigest()},environ_overrides={"CONTENT_LENGTH":"0"})
        self.assertEqual(r.status_code,413)
        self.empty()

    def test_oversize_request(self):
        with patch.object(auth_server,"Quarantine",side_effect=lambda root:Quarantine(root,replace(Limits(),archive=100))):
            self.app=auth_server.create_app(clock=lambda:self.t)
            self.c=self.app.test_client()
        self.assertEqual(self.upload(archive(),self.login()).status_code,413)
        self.empty()

    def test_missing_length(self):
        token=self.login()
        r=self.c.post("/uploads",data=b"",content_type="application/zip",headers={"Authorization":"Bearer "+token})
        self.assertEqual(r.status_code,411)
        self.empty()

    def test_malformed_zip(self):
        self.assertEqual(self.upload(b"not a ZIP",self.login()).status_code,400)
        self.empty()

    def test_second_check_denies_role_removed_during_upload(self):
        token=self.login()
        original=self.discord_get
        count=0
        def change_roles(url,**kw):
            nonlocal count
            if not url.endswith("/users/@me"):
                count+=1
                if count==2:
                    self.roles=[]
            return original(url,**kw)
        self.get_mock.side_effect=change_roles
        self.assertEqual(self.upload(archive(),token).status_code,403)
        self.empty()

    def test_upload_rate_limit(self):
        token=self.login()
        for _ in range(3):
            self.assertEqual(self.upload(archive(),token,"0"*64).status_code,400)
        r=self.upload(archive(),token)
        self.assertEqual(r.status_code,429)
        self.assertIn("Retry-After",r.headers)
        self.empty()

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def reject(self,data,limits=Limits()):
        q=Quarantine(self.root,limits)
        with self.assertRaises(Rejected):
            with q.stage(io.BytesIO(data),len(data),hashlib.sha256(data).hexdigest()) as commit:
                commit(IDENT)
        self.assertEqual([p for p in self.root.iterdir() if p.name != ".upload.lock"], [])

    def test_traversal(self):
        self.reject(archive([("Hornet/description.lua",LUA),("../escape.dds",DDS)]))

    def test_absolute(self):
        self.reject(archive([("/Hornet/description.lua",LUA)]))

    def test_windows_paths(self):
        for path in ("C:/Hornet/description.lua","Hornet/CON.dds","Hornet/paint.dds:evil","Hornet/../paint.dds"):
            with self.subTest(path=path):
                self.reject(archive([(path,DDS)]))

    def test_raw_backslash_path(self):
        # Python's Windows ZIP writer normalizes separators. Mutate both stored names.
        data=archive([("Hornet/description.lua",LUA)])
        self.reject(data.replace(b"Hornet/description.lua",b"Hornet"+bytes([92])+b"description.lua"))

    def test_case_collision(self):
        self.reject(archive([("Hornet/description.lua",LUA),("hornet/paint.dds",DDS)]))

    def test_parent_conflict(self):
        self.reject(archive([("Hornet/description.lua",LUA),("Hornet/paint.dds",DDS),("Hornet/paint.dds/texture.dds",DDS)]))

    def test_symlink(self):
        i=zipfile.ZipInfo("Hornet/paint.dds")
        i.create_system=3
        i.external_attr=(stat.S_IFLNK|0o777)<<16
        self.reject(archive([("Hornet/description.lua",LUA),(i,DDS)]))

    def test_disallowed_file(self):
        for name in ("Hornet/run.exe","Hornet/script.lua","Hornet/inner.zip"):
            with self.subTest(name=name):
                self.reject(archive([("Hornet/description.lua",LUA),(name,b"data")]))

    def test_signature(self):
        self.reject(archive([("Hornet/description.lua",LUA),("Hornet/paint.dds",b"MZ not a texture")]))

    def test_lua_binary(self):
        self.reject(archive([("Hornet/description.lua",b"\x00\xff")]))

    def test_missing_description(self):
        self.reject(archive([("Hornet/paint.dds",DDS)]))

    def test_ratio_limit(self):
        self.reject(archive([("Hornet/description.lua",LUA),("Hornet/paint.dds",b"DDS "+b"X"*100000)]),replace(Limits(),ratio=10))

    def test_expanded_limit(self):
        self.reject(archive(),replace(Limits(),expanded=20))

    def test_entry_limit(self):
        self.reject(archive(),replace(Limits(),files=1))

    def test_member_limit(self):
        self.reject(archive(),replace(Limits(),member=20))

    def test_truncated_body(self):
        data=archive()
        q=Quarantine(self.root)
        with self.assertRaises(Rejected):
            with q.stage(io.BytesIO(data[:-1]),len(data),hashlib.sha256(data).hexdigest()):
                pass
        self.assertEqual([p for p in self.root.iterdir() if p.name != ".upload.lock"], [])

    def test_quota(self):
        data=archive()
        q=Quarantine(self.root,replace(Limits(),quota=10))
        with self.assertRaises(Busy):
            with q.stage(io.BytesIO(data),len(data),hashlib.sha256(data).hexdigest()):
                pass

    def test_parallel_upload_rejected(self):
        data=archive()
        q=Quarantine(self.root)
        h=hashlib.sha256(data).hexdigest()
        with q.stage(io.BytesIO(data),len(data),h):
            with self.assertRaises(Busy):
                with q.stage(io.BytesIO(data),len(data),h):
                    pass
        self.assertEqual([p for p in self.root.iterdir() if p.name != ".upload.lock"], [])

    def stage_fixture(self, q):
        data = archive()
        return q.stage(io.BytesIO(data), len(data), hashlib.sha256(data).hexdigest())

    def test_two_brokers_share_intake_lock(self):
        with self.stage_fixture(Quarantine(self.root)):
            with self.assertRaises(Busy):
                with self.stage_fixture(Quarantine(self.root)):
                    self.fail("second reservation accepted")

    def test_other_process_cannot_reserve_same_storage(self):
        import subprocess
        import sys
        probe = """
import sys
from pathlib import Path
from quarantine import operator_lock, Busy
try:
    with operator_lock(Path(sys.argv[1]) / '.upload.lock', 'upload_busy'):
        sys.exit(1)
except Busy:
    sys.exit(0)
"""
        with self.stage_fixture(Quarantine(self.root)):
            result = subprocess.run([sys.executable, "-c", probe, str(self.root)],
                                    cwd=Path(__file__).resolve().parents[1], timeout=20)
            self.assertEqual(result.returncode, 0)

    def test_replaced_root_denied(self):
        root = self.root / "uploads"
        root.mkdir()
        q = Quarantine(root)
        root.rename(self.root / "old")
        root.mkdir()
        with self.assertRaises(Busy):
            with self.stage_fixture(q):
                self.fail("replacement used")
        self.assertEqual(list(root.iterdir()), [])

    def test_changed_archive_never_committed(self):
        with self.assertRaises(Rejected):
            with self.stage_fixture(Quarantine(self.root)) as commit:
                path = next(self.root.glob(".incoming-*/package.zip"))
                path.write_bytes(b"x" * path.stat().st_size)
                commit(IDENT)
        self.assertFalse(list(self.root.glob("*/package.zip")))

    def test_hardlinked_storage_blocks_intake(self):
        with self.stage_fixture(Quarantine(self.root)) as commit:
            folder = self.root / commit(IDENT)["upload_id"]
        (folder / "another.zip").hardlink_to(folder / "package.zip")
        with self.assertRaises(Busy):
            with self.stage_fixture(Quarantine(self.root)):
                self.fail("unsafe storage accepted")

    def test_capacity_includes_orphaned_staging(self):
        (self.root / (".incoming-" + "a"*32)).mkdir()
        with self.assertRaisesRegex(Busy, "quarantine_capacity"):
            with self.stage_fixture(Quarantine(self.root, replace(Limits(), packages=1))):
                self.fail("staging ignored")

    def test_free_space_reserve(self):
        with patch("quarantine.shutil.disk_usage", return_value=Mock(free=64*1024**2)):
            with self.assertRaisesRegex(Busy, "quarantine_capacity"):
                with self.stage_fixture(Quarantine(self.root)):
                    self.fail("reserve consumed")

    def test_direct_drive_publication_disabled(self):
        service=Mock()
        with self.assertRaises(PermissionError):
            publish(service,None,None,None)
        self.assertEqual(service.mock_calls,[])

class ClientTests(unittest.TestCase):
    def test_submit_and_verify_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            data=archive()
            path=Path(d)/"package.zip"
            path.write_bytes(data)
            gate=Gate("https://auth-test.invalid")
            gate.token="s"*64
            receipt={"upload_id":"a"*32,"sha256":hashlib.sha256(data).hexdigest(),
                     "size_bytes":len(data),"status":"quarantined_pending_scan"}
            response=Mock(status_code=202)
            response.__enter__=Mock(return_value=response)
            response.__exit__=Mock(return_value=False)
            response.raw.read.return_value=json.dumps(receipt).encode()
            with patch("publisher_upload.requests.post",return_value=response) as post:
                self.assertEqual(submit(gate,path),receipt)
                self.assertFalse(post.call_args.kwargs["allow_redirects"])
                self.assertEqual(post.call_args.kwargs["headers"]["X-Content-SHA256"],receipt["sha256"])

    def test_prepared_archive_change_stops_before_request(self):
        gate = Gate("https://auth-test.invalid")
        gate.token = "s" * 64
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"package.zip"
            data = archive()
            path.write_bytes(data)
            with patch("publisher_upload.requests.post") as post:
                with self.assertRaisesRegex(ValueError, "Prepared archive changed"):
                    submit(gate, path, expected_sha256="0"*64, expected_size=len(data))
                with self.assertRaisesRegex(ValueError, "Prepared archive changed"):
                    submit(gate, path, expected_sha256=hashlib.sha256(data).hexdigest(), expected_size=1)
                post.assert_not_called()

    def test_no_session(self):
        with self.assertRaises(AuthorizationError):
            submit(Gate("https://auth-test.invalid"),"missing.zip")
