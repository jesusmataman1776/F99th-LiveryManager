import hashlib
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from installer import install, extract, check_dcs
from unittest.mock import patch
from subprocess import CompletedProcess

class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.guard=patch("installer.check_dcs")
        self.guard.start()
        self.addCleanup(self.guard.stop)
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.profile=self.root/"DCS"
        self.profile.mkdir()
        self.aircraft={"aircraft_id":"fa18c","enabled":True,"targets_verified":True,"install_targets":["FA-18C_hornet"]}
        self.archive=self.root/"pack.zip"
        self.target=self.profile/"Liveries"/"FA-18C_hornet"
    def tearDown(self):
        self.tmp.cleanup()
    def pack(self,version="1.0.0",body="original"):
        with zipfile.ZipFile(self.archive,"w") as z:
            z.writestr("F99th Test/description.lua",body)
        return {"package_id":"test","file_id":"test","version":version,"sha256":hashlib.sha256(self.archive.read_bytes()).hexdigest(),"size_bytes":self.archive.stat().st_size,"install_target":"FA-18C_hornet"}
    def fetch(self,p,dest):
        shutil.copyfile(self.archive,dest)
    def test_install_update(self):
        p=self.pack()
        install(self.aircraft,p,self.profile,self.fetch)
        self.assertEqual((self.target/"F99th Test/description.lua").read_text(),"original")
        self.assertEqual(install(self.aircraft,p,self.profile,self.fetch),"Already current")
        p=self.pack("1.1.0","updated")
        install(self.aircraft,p,self.profile,self.fetch)
        self.assertEqual((self.target/"F99th Test/description.lua").read_text(),"updated")
    def test_personal_collision(self):
        d=self.target/"F99th Test"
        d.mkdir(parents=True)
        (d/"description.lua").write_text("personal")
        with self.assertRaises(ValueError):
            install(self.aircraft,self.pack(),self.profile,self.fetch)
        self.assertEqual((d/"description.lua").read_text(),"personal")
    def test_bad_checksum(self):
        p=self.pack()
        p["sha256"]="0"*64
        with self.assertRaises(ValueError):
            install(self.aircraft,p,self.profile,self.fetch)
        self.assertFalse((self.target/"F99th Test").exists())
    def test_secure_install_excludes_reserved_preview_directories(self):
        p = self.pack()
        with zipfile.ZipFile(self.archive, "a") as archive:
            archive.writestr("F99th Test/f99th-previews/01.jpg", "fixture thumbnail")
            archive.writestr("F99th Test/nested/F99TH-PREVIEWS/02.jpg", "fixture thumbnail")
            archive.writestr("F99th Test/nested/paint.dds", "fixture texture")
        p.update(sha256=hashlib.sha256(self.archive.read_bytes()).hexdigest(),
                 size_bytes=self.archive.stat().st_size)
        install(self.aircraft, p, self.profile, self.fetch, exclude_previews=True)
        livery = self.target / "F99th Test"
        self.assertFalse((livery / "f99th-previews").exists())
        self.assertFalse((livery / "nested" / "F99TH-PREVIEWS").exists())
        self.assertTrue((livery / "nested" / "paint.dds").exists())

    def test_traversal(self):
        with zipfile.ZipFile(self.archive,"w") as z:
            z.writestr("../escape.txt","bad")
        stage=self.root/"stage"
        stage.mkdir()
        with self.assertRaises(ValueError):
            extract(self.archive,stage)
        self.assertFalse((self.root/"escape.txt").exists())

if __name__=="__main__":
    unittest.main()

class DCSGuardTests(unittest.TestCase):
    @patch("installer.os.name", "nt")
    @patch("installer.subprocess.run")
    def test_running_dcs_is_blocked(self, run):
        for name in ("DCS.exe", "DCS_server.exe"):
            with self.subTest(name=name):
                run.return_value=CompletedProcess([],0,stdout=f'"{name}","42"',stderr="")
                with self.assertRaisesRegex(RuntimeError,"Close DCS"):
                    check_dcs()

    @patch("installer.os.name", "nt")
    @patch("installer.subprocess.run")
    def test_no_dcs_allows_install(self, run):
        run.return_value=CompletedProcess([],0,stdout='"notepad.exe","42"',stderr="")
        check_dcs()
