import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from installer import install, extract, check_dcs, recover, move_directory, transaction_guard
from unittest.mock import patch
from subprocess import CompletedProcess, run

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

    def interrupted_update(self, *, move_after=2):
        install(self.aircraft, self.pack(), self.profile, self.fetch)
        package = self.pack("1.1.0", "updated")
        moves = 0

        def interrupt(source, destination):
            nonlocal moves
            move_directory(source, destination)
            moves += 1
            if moves == move_after:
                raise KeyboardInterrupt

        with patch("installer.move_directory", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            install(self.aircraft, package, self.profile, self.fetch)
        return package

    def test_recovers_interrupted_update_without_touching_personal_livery(self):
        package = self.interrupted_update()
        personal = self.target / "Personal"
        personal.mkdir()
        (personal / "description.lua").write_text("personal")
        with self.assertRaisesRegex(RuntimeError, "recovery is required"):
            install(self.aircraft, package, self.profile, self.fetch)
        with self.assertRaisesRegex(ValueError, "explicit confirmation"):
            recover(self.profile)
        self.assertIn("Restored previous install", recover(self.profile, confirm=True))
        self.assertEqual((self.target / "F99th Test/description.lua").read_text(), "original")
        self.assertEqual((personal / "description.lua").read_text(), "personal")
        self.assertIn("Installed 1.1.0", install(self.aircraft, package, self.profile, self.fetch))

    def test_recovery_resumes_after_interruption_while_rolling_back(self):
        self.interrupted_update()

        def interrupt(source, destination):
            move_directory(source, destination)
            raise KeyboardInterrupt

        with patch("installer.move_directory", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            recover(self.profile, confirm=True)
        self.assertIn("Restored previous install", recover(self.profile, confirm=True))
        self.assertEqual((self.target / "F99th Test/description.lua").read_text(), "original")

    def test_recovery_after_abrupt_process_exit(self):
        install(self.aircraft, self.pack(), self.profile, self.fetch)
        package = self.pack("1.1.0", "updated")
        script = """
import installer
import json
import os
import shutil
import sys
from unittest.mock import patch

real_move = installer.move_directory

def interrupt(source, destination):
    real_move(source, destination)
    os._exit(23)

def fetch(package, destination):
    shutil.copyfile(sys.argv[2], destination)

aircraft, package = json.loads(sys.argv[3])
with patch('installer.move_directory', side_effect=interrupt), patch('installer.check_dcs'):
    installer.install(aircraft, package, sys.argv[1], fetch)
"""
        outcome = run([sys.executable, "-c", script, str(self.profile), str(self.archive),
                       json.dumps([self.aircraft, package])], capture_output=True, text=True, timeout=20)
        self.assertEqual(outcome.returncode, 23, outcome.stderr)
        self.assertIn("Restored previous install", recover(self.profile, confirm=True))
        self.assertEqual((self.target / "F99th Test/description.lua").read_text(), "original")

    def test_committed_record_and_livery_survive_interrupted_cleanup(self):
        install(self.aircraft, self.pack(), self.profile, self.fetch)
        package = self.pack("1.1.0", "updated")

        def interrupt(source, destination):
            if source.name == "install.lock":
                raise KeyboardInterrupt
            move_directory(source, destination)

        with patch("installer.move_directory", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            install(self.aircraft, package, self.profile, self.fetch)
        self.assertIn("Confirmed committed install", recover(self.profile, confirm=True))
        self.assertEqual((self.target / "F99th Test/description.lua").read_text(), "updated")
        self.assertEqual(install(self.aircraft, package, self.profile, self.fetch), "Already current")

    def test_changed_destination_blocks_recovery_and_preserves_files(self):
        self.interrupted_update(move_after=1)
        changed = self.target / "F99th Test"
        changed.mkdir()
        (changed / "description.lua").write_text("personal replacement")
        with self.assertRaisesRegex(RuntimeError, "Live livery changed"):
            recover(self.profile, confirm=True)
        self.assertEqual((changed / "description.lua").read_text(), "personal replacement")
        meta = self.profile / ".f99th-livery-manager"
        self.assertTrue((meta / "install.lock" / "transaction.json").is_file())
        with transaction_guard(meta):
            with self.assertRaisesRegex(RuntimeError, "Another installation"):
                recover(self.profile, confirm=True)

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
