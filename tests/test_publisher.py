import tempfile
import unittest
import json
from pathlib import Path
from publisher import prepare, finalize

class PublisherTests(unittest.TestCase):
    def test_prepare_finalize(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t)
            src=base/"Hornet"; src.mkdir()
            (src/"description.lua").write_text('name = "Test"')
            out=base/"out"; out.mkdir()
            catalog={"revision":3,"aircraft":[{"aircraft_id":"fa18c","drive_folder_id":"test","targets_verified":True,"install_targets":["FA-18C_hornet"],"packages":[],"enabled":False}]}
            release=prepare(catalog,"fa18c","FA-18C_hornet","hornet","1.0.0",src,out,"test")
            draft=json.loads((release/"release-draft.json").read_text())
            new=finalize(catalog,draft,"test_file")
            self.assertEqual(new["revision"],4)
            self.assertTrue(new["aircraft"][0]["enabled"])
            self.assertEqual(catalog["revision"],3)
            self.assertEqual(catalog["aircraft"][0]["packages"],[])
            with self.assertRaises(ValueError):
                finalize(new,draft,"test_file")
    def test_unverified(self):
        catalog={"revision":1,"aircraft":[{"aircraft_id":"fa18c","targets_verified":False,"install_targets":[],"packages":[]}]}
        with self.assertRaises(ValueError):
            prepare(catalog,"fa18c","FA-18C_hornet","hornet","1.0.0",".",".","")
