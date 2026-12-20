"""Development-only signed-distribution qualification using test keys and fixtures."""
import base64
import hashlib
import io
import json
import os
import tempfile
import zipfile
from PIL import Image
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
import auth_server
import test_quarantine as tq
from quarantine import Quarantine
from quarantine_inspect import ScanBlocked
from secure_store import Store, sign_catalog, verify_catalog
from secure_client import fetch_package, fetch_preview, remote_catalog
from publisher import prepare
from publisher_upload import submit
from installer import install
from gallery import normalize
from discord_gate import Gate, AuthorizationError

def template():
    return {"manifest_version":1,"revision":0,"aircraft":[{"aircraft_id":"hornet","name":"Hornet",
        "visible":True,"enabled":False,"targets_verified":True,"install_targets":["FA-18C_hornet"],"packages":[]}]}

META={"aircraft_id":"hornet","package_id":"fixture","version":"1.0.0","install_target":"FA-18C_hornet",
      "name":"Test livery","description":"Synthetic package"}

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.q=self.base/"quarantine"; self.q.mkdir()
        self.w=self.base/"work"; self.w.mkdir()
        root=self.base/"approved"; root.mkdir(); (root/"packages").mkdir()
        self.store=Store(root)
        self.key=Ed25519PrivateKey.generate()
        self.store.initialize(template(),self.key)
        self.public=self.base/"public.pem"
        self.public.write_bytes(self.key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
        self.data=tq.archive()
        self.uid=self.stage(self.data)
        self.scan=Mock()

    def stage(self,data):
        with Quarantine(self.q).stage(io.BytesIO(data),len(data),hashlib.sha256(data).hexdigest()) as commit:
            return commit(tq.IDENT)["upload_id"]

    def approve(self,metadata=None,uid=None):
        return self.store.approve(self.q,self.w,uid or self.uid,self.scan,self.key,metadata or META,"456")

    def catalog(self):
        return verify_catalog(self.store.envelope(self.key.public_key()),self.key.public_key())

    def test_signature_tamper_wrong_key_and_expiry(self):
        e=sign_catalog(template(),self.key,now=1000)
        self.assertEqual(verify_catalog(e,self.key.public_key(),now=1001)["revision"],0)
        with self.assertRaises(InvalidSignature):
            verify_catalog(e,Ed25519PrivateKey.generate().public_key(),now=1001)
        raw=base64.b64decode(e["payload"]).replace(b'"revision":0',b'"revision":1')
        with self.assertRaises(InvalidSignature):
            verify_catalog({**e,"payload":base64.b64encode(raw).decode()},self.key.public_key(),now=1001)
        with self.assertRaises(ValueError):
            verify_catalog(e,self.key.public_key(),now=1000+86400)
        with self.assertRaises(ValueError):
            verify_catalog(e,self.key.public_key(),now=1001,min_revision=1)

    def test_unapproved_package_not_downloadable(self):
        with self.assertRaises(FileNotFoundError):
            self.store.open_package(self.uid,self.key.public_key())

    def test_approval_persists_evidence_and_only_one_livery(self):
        p=self.approve()
        self.assertEqual(p["creator"],tq.IDENT)
        self.assertEqual(self.catalog()["revision"],1)
        f,entry=self.store.open_package(self.uid,self.key.public_key())
        with f: self.assertEqual(f.read(),self.data)
        self.assertEqual(entry,p)
        evidence_raw = (self.store.packages/self.uid/"approval.json").read_bytes()
        self.assertEqual(p["approval_sha256"], hashlib.sha256(evidence_raw).hexdigest())
        evidence = json.loads(evidence_raw)
        self.assertEqual(evidence["decision"], "approved")
        self.assertEqual(evidence["catalog_revision"], 1)
        self.assertEqual(evidence["scan"]["archive_files_scanned"], 1)
        self.assertEqual(evidence["moderator"],"456")
        self.assertFalse(evidence["scan"]["publication_authorized"])
        with self.assertRaises(ValueError):
            self.approve()

    def test_interrupted_catalog_commit_can_resume_after_a_fresh_scan(self):
        with patch.object(self.store, "write_catalog", side_effect=OSError("fixture interruption")):
            with self.assertRaises(OSError):
                self.approve()
        self.assertTrue((self.store.packages/self.uid/"approval.json").is_file())
        self.assertEqual(self.catalog()["revision"], 0)
        with self.assertRaises(FileNotFoundError):
            self.store.open_package(self.uid, self.key.public_key())
        with self.assertRaises(ValueError):
            self.approve({**META, "name": "A different decision"})
        self.assertEqual(self.scan.scan.call_count, 2)
        restarted_store = Store(self.store.root)
        restarted_store.approve(self.q, self.w, self.uid, self.scan, self.key, META, "456")
        self.assertEqual(self.scan.scan.call_count, 4)
        self.assertEqual(self.catalog()["revision"], 1)
        with self.assertRaises(ValueError):
            self.approve()

    def test_approval_accepts_only_valid_display_metadata(self):
        with self.assertRaisesRegex(ValueError, "name"):
            self.approve({**META, "name": "First line" + chr(10) + "Second line"})
        self.scan.scan.assert_not_called()
        self.assertEqual(self.catalog()["revision"], 0)

    def test_scan_failure_cannot_approve(self):
        self.scan.scan.side_effect=ScanBlocked("scanner_alert")
        with self.assertRaises(ScanBlocked):
            self.approve()
        self.assertEqual(self.catalog()["revision"],0)
        self.assertEqual(list(self.store.packages.iterdir()),[])

    def test_unverified_target_rejected(self):
        with self.assertRaises(ValueError):
            self.approve({**META,"install_target":"unverified"})
        self.assertEqual(self.catalog()["revision"],0)

    def test_immutable_versions_and_tamper(self):
        self.approve()
        uid=self.stage(self.data)
        with self.assertRaises(ValueError):
            self.approve(uid=uid)
        self.approve({**META,"version":"1.0.1"},uid)
        with self.assertRaises(FileNotFoundError):
            self.store.open_package(self.uid,self.key.public_key())
        self.assertTrue((self.store.packages/self.uid/"package.zip").exists())
        (self.store.packages/uid/"package.zip").write_bytes(b"tamper")
        with self.assertRaises(ValueError):
            self.store.open_package(uid,self.key.public_key())

    def test_multiple_livery_archive_rejected(self):
        data=tq.archive([("One/description.lua",tq.LUA),("Two/description.lua",tq.LUA)])
        uid=self.stage(data)
        with self.assertRaisesRegex(ValueError,"one livery"):
            self.approve(uid=uid)

    def test_authenticated_catalog_and_download_routes(self):
        self.approve()
        t=tq.UploadTests("test_no_token")
        t.setUp()
        self.addCleanup(t.doCleanups)
        with patch.dict(os.environ,{"F99TH_APPROVED_STORE":str(self.store.root),"F99TH_CATALOG_PUBLIC_KEY":str(self.public)}):
            t.app=auth_server.create_app(clock=lambda:t.t)
            t.c=t.app.test_client()
            self.assertEqual(t.c.get("/catalog").status_code,401)
            self.assertEqual(t.c.get("/packages/"+self.uid).status_code,401)
            t.roles=[]
            token=t.login()
            h={"Authorization":"Bearer "+token}
            r=t.c.get("/catalog",headers=h)
            self.assertEqual(r.status_code,200)
            self.assertEqual(verify_catalog(r.json,self.key.public_key())["revision"],1)
            with t.c.get("/packages/"+self.uid,headers=h) as r:
                self.assertEqual(r.status_code,200)
                self.assertEqual(r.data,self.data)
            self.assertEqual(t.c.get("/packages/"+"a"*32,headers=h).status_code,404)
            t.roles=None
            self.assertEqual(t.c.get("/catalog",headers=h).status_code,403)
            self.assertEqual(t.c.get("/packages/"+self.uid,headers=h).status_code,401)

    def test_signed_client_catalog_and_download(self):
        p=self.approve()
        gate=Gate("https://auth-test.invalid"); gate.token="t"*64
        def reply(body,url):
            r=Mock(status_code=200,url=url,headers={})
            r.__enter__=Mock(return_value=r); r.__exit__=Mock(return_value=False)
            r.iter_content.return_value=[body]
            return r
        env={"F99TH_CATALOG_PUBLIC_KEY":str(self.public),"LOCALAPPDATA":str(self.base)}
        with patch.dict(os.environ,env),patch("secure_client.requests.get",return_value=reply(json.dumps(self.store.envelope(self.key.public_key())).encode(),gate.base+"/catalog")) as get:
            self.assertEqual(remote_catalog(gate)["revision"],1)
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            self.assertEqual(get.call_args.kwargs["headers"]["Authorization"],"Bearer "+gate.token)
        dest=self.base/"received.zip"
        with patch("secure_client.requests.get",return_value=reply(self.data,gate.base+"/packages/"+self.uid)):
            fetch_package(gate,p,dest)
        self.assertEqual(dest.read_bytes(),self.data)
        with patch("secure_client.requests.get",return_value=reply(b"bad",gate.base+"/packages/"+self.uid)):
            with self.assertRaises(ValueError):
                fetch_package(gate,p,self.base/"bad.zip")

    def test_moderation_rejection_persists_and_blocks_approval(self):
        self.assertEqual(self.store.queue(self.q)[0]["moderation_status"],"pending_moderation")
        self.store.reject(self.q,self.uid,"456","Operator rejected fixture")
        self.assertEqual(self.store.queue(self.q)[0]["moderation_status"],"rejected")
        with self.assertRaisesRegex(ValueError,"rejected"):
            self.approve()
        self.scan.scan.assert_not_called()
        self.assertEqual(self.catalog()["revision"],0)

    def test_proposal_binds_to_quarantine_receipt(self):
        data=self.data
        with Quarantine(self.q).stage(io.BytesIO(data),len(data),hashlib.sha256(data).hexdigest()) as commit:
            receipt=commit(tq.IDENT,META)
        uid=receipt["upload_id"]
        with self.assertRaisesRegex(ValueError,"differs"):
            self.approve({**META,"name":"Different"},uid)
        self.approve(uid=uid)
        self.assertEqual(self.catalog()["aircraft"][0]["packages"][0]["name"],META["name"])

    def test_renew_preserves_revision(self):
        self.approve()
        old=self.catalog()
        self.store.renew(self.key)
        self.assertEqual(self.catalog(),old)

    def test_gallery_prepare_publish_fetch_install(self):
        source=self.base/"Hornet"; source.mkdir()
        (source/"description.lua").write_bytes(tq.LUA)
        (source/"paint.dds").write_bytes(tq.DDS)
        image=self.base/"screenshot.png"
        Image.new("RGB",(640,360),(31,90,160)).save(image)
        out=self.base/"prepared"; out.mkdir()
        release=prepare(template(),"hornet","FA-18C_hornet","fixture","1.0.0",source,out,"test",preview_paths=[image])
        archive=release/"fixture-1.0.0.zip"
        draft = json.loads((release/"release-draft.json").read_text(encoding="utf-8"))
        package = draft["package"]
        transport = tq.UploadTests("test_no_token")
        transport.setUp()
        self.addCleanup(transport.doCleanups)
        env = {"F99TH_APPROVED_STORE": str(self.store.root),
               "F99TH_CATALOG_PUBLIC_KEY": str(self.public), "LOCALAPPDATA": str(self.base)}
        with patch.dict(os.environ, env):
            transport.app = auth_server.create_app(clock=lambda: transport.t)
            transport.c = transport.app.test_client()
            gate = Gate("https://auth-test.invalid")
            gate.token = transport.login()

            def reply(url, response):
                result = Mock(status_code=response.status_code, url=url, headers=response.headers)
                with response:
                    data = response.get_data()
                result.raw.read.return_value = data
                result.iter_content.return_value = [data]
                result.__enter__ = Mock(return_value=result)
                result.__exit__ = Mock(return_value=False)
                return result

            def upload(url, *, data, headers, **kwargs):
                return reply(url, transport.c.post(urlsplit(url).path, data=data.read(), headers=headers))

            def download(url, *, headers, **kwargs):
                if urlsplit(url).netloc == "discord.com":
                    return transport.discord_get(url)
                return reply(url, transport.c.get(urlsplit(url).path, headers=headers))

            with patch("publisher_upload.requests.post", side_effect=upload):
                receipt = submit(gate, archive, proposed=META, expected_sha256=package["sha256"],
                                 expected_size=package["size_bytes"])
            uid = receipt["upload_id"]
            self.assertEqual(self.catalog()["revision"], 0)
            entry = self.store.approve(transport.root, self.w, uid, self.scan, self.key, META, "456")
            self.assertEqual(len(entry["previews"]), 1)
            with patch("secure_client.requests.get", side_effect=download):
                a = remote_catalog(gate)["aircraft"][0]
                signed = a["packages"][0]
                self.assertEqual(signed, entry)
                thumb = fetch_preview(gate, signed, 1, "thumb")
                with Image.open(io.BytesIO(thumb)) as preview:
                    self.assertEqual(preview.format, "JPEG")
                    self.assertLessEqual(preview.width, 480)
                    self.assertLessEqual(preview.height, 270)
                profile = self.base/"DCS"
                profile.mkdir()
                with patch("installer.check_dcs"):
                    install(a, signed, profile, fetch=lambda pkg, dest: fetch_package(gate, pkg, dest))
        livery=profile/"Liveries"/"FA-18C_hornet"/"Hornet"
        self.assertTrue((livery/"description.lua").is_file())
        self.assertFalse((livery/"F99th-Previews").exists())
        (self.store.packages/uid/"01-thumb.jpg").write_bytes(b"tamper")
        with self.assertRaises(ValueError): self.store.preview(uid,1,"thumb",self.key.public_key())

    def test_gallery_rejects_invalid_or_excessive_images(self):
        with self.assertRaises(Exception): normalize(b"not an image")
        raw=io.BytesIO(); Image.new("RGB",(20,20)).save(raw,format="PNG")
        with self.assertRaises(ValueError): normalize(raw.getvalue())
        data=tq.archive([("Hornet/description.lua",tq.LUA),("Hornet/F99th-Previews/02.jpg",b"\xff\xd8\xfffake")])
        uid=self.stage(data)
        with self.assertRaises(ValueError): self.approve(uid=uid)
        self.assertEqual(self.catalog()["revision"],0)

    def test_preview_route_requires_membership_and_approval(self):
        image=io.BytesIO(); Image.new("RGB",(160,90)).save(image,format="JPEG")
        uid=self.stage(tq.archive([("Hornet/description.lua",tq.LUA),("Hornet/F99th-Previews/01.jpg",image.getvalue())]))
        self.approve(uid=uid)
        t=tq.UploadTests("test_no_token"); t.setUp(); self.addCleanup(t.doCleanups)
        with patch.dict(os.environ,{"F99TH_APPROVED_STORE":str(self.store.root),"F99TH_CATALOG_PUBLIC_KEY":str(self.public)}):
            t.app=auth_server.create_app(clock=lambda:t.t); t.c=t.app.test_client()
            url=f"/previews/{uid}/1/thumb"
            self.assertEqual(t.c.get(url).status_code,401)
            t.roles=[]
            h={"Authorization":"Bearer "+t.login()}
            r=t.c.get(url,headers=h)
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.data,self.store.preview(uid,1,"thumb",self.key.public_key()))
            self.assertEqual(t.c.get(f"/previews/{self.uid}/1/thumb",headers=h).status_code,404)
            t.roles=None
            self.assertEqual(t.c.get(url,headers=h).status_code,403)

    def test_proposal_upload_endpoint(self):
        t=tq.UploadTests("test_no_token"); t.setUp(); self.addCleanup(t.doCleanups)
        token=t.login()
        header=base64.b64encode(json.dumps(META).encode()).decode()
        r=t.upload(self.data,token,headers={"X-F99th-Proposal":header})
        self.assertEqual(r.status_code,202)
        self.assertEqual(r.json["proposed"],META)
        self.assertEqual(r.json["discord_id"],tq.IDENT)
        r=t.upload(self.data,token,headers={"X-F99th-Proposal":"invalid!"})
        self.assertEqual(r.status_code,400)

    def test_package_transfer_stops_at_logout_or_expiry(self):
        t = tq.UploadTests("test_no_token")
        t.setUp()
        self.addCleanup(t.doCleanups)
        with patch.dict(os.environ, {"F99TH_APPROVED_STORE": str(self.store.root),
                                     "F99TH_CATALOG_PUBLIC_KEY": str(self.public)}):
            for reason in ("logout", "expiry"):
                with self.subTest(reason=reason):
                    t.app = auth_server.create_app(clock=lambda: t.t)
                    t.c = t.app.test_client()
                    h = {"Authorization": "Bearer " + t.login()}
                    data = b"x" * (256 * 1024)
                    source = io.BytesIO(data)
                    with patch.object(Store, "open_package", return_value=(source, {"size_bytes": len(data)})):
                        with t.c.get("/packages/" + self.uid, headers=h, buffered=False) as response:
                            self.assertEqual(response.status_code, 200)
                            stream = iter(response.response)
                            self.assertTrue(next(stream))
                            if reason == "logout":
                                t.c.post("/auth/logout", headers=h)
                            else:
                                t.t += 3600
                            self.assertEqual(list(stream), [])
                    self.assertTrue(source.closed)
