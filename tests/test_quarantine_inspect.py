"""Offline inspection tests; no malware, network, or production data."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from quarantine import Limits, Quarantine, Rejected, Busy, operator_lock, validate_zip
from quarantine_inspect import ClamAV, ScanBlocked, inspect_upload, extract_bounded

def zip_bytes(entries=None):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_STORED) as z:
        for name,body in entries or [("Hornet/description.lua",b'name="test"'),
                                     ("Hornet/paint.dds",b"DDS "+bytes(range(64)))]:
            z.writestr(name,body)
    return stream.getvalue()

class InspectionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"quarantine"
        self.work=Path(tmp.name)/"inspection"
        self.root.mkdir()
        self.work.mkdir()
        self.data=zip_bytes()
        with Quarantine(self.root).stage(io.BytesIO(self.data),len(self.data),hashlib.sha256(self.data).hexdigest()) as commit:
            self.receipt=commit("123456789")
        self.uid=self.receipt["upload_id"]
        self.folder=self.root/self.uid
        self.scanner=Mock()

    def inspect(self,limits=Limits()):
        return inspect_upload(self.root,self.work,self.uid,self.scanner,limits)

    def test_clean_stays_pending_moderation(self):
        def scan(target,count,temp_dir):
            self.assertTrue(temp_dir.is_dir())
            if target.is_dir():
                self.assertEqual(count,2)
                self.assertEqual((target/"Hornet"/"paint.dds").read_bytes(),b"DDS "+bytes(range(64)))
            else:
                self.assertEqual(count,1)
                self.assertEqual(target.read_bytes(),self.data)
        self.scanner.scan.side_effect=scan
        report=self.inspect()
        self.assertEqual(report["status"],"scan_passed_pending_moderation")
        self.assertFalse(report["publication_authorized"])
        self.assertEqual(report["files_scanned"],2)
        self.assertEqual(self.scanner.scan.call_count,2)
        self.assertEqual(json.loads((self.folder/"receipt.json").read_text()),self.receipt)
        self.assertEqual(list(self.work.iterdir()),[self.work/".inspection.lock"])

    def test_archive_alert_prevents_extraction(self):
        self.scanner.scan.side_effect=ScanBlocked("scanner_alert")
        with self.assertRaisesRegex(ScanBlocked,"scanner_alert"):
            self.inspect()
        self.scanner.scan.assert_called_once()
        self.assertEqual(list(self.work.iterdir()),[self.work/".inspection.lock"])

    def test_extracted_alert_blocks(self):
        self.scanner.scan.side_effect=[{},ScanBlocked("scanner_alert")]
        with self.assertRaises(ScanBlocked):
            self.inspect()
        self.assertEqual(list(self.work.iterdir()),[self.work/".inspection.lock"])

    def test_scanner_outage_blocks(self):
        self.scanner.scan.side_effect=ScanBlocked("scanner_unavailable")
        with self.assertRaises(ScanBlocked):
            self.inspect()
        self.assertEqual(list(self.work.iterdir()),[self.work/".inspection.lock"])

    def test_tampered_archive_blocks_before_scan(self):
        (self.folder/"package.zip").write_bytes(b"X"+self.data[1:])
        with self.assertRaisesRegex(ScanBlocked,"checksum"):
            self.inspect()
        self.scanner.scan.assert_not_called()

    def test_invalid_archive_blocks_before_scan(self):
        data=zip_bytes([("../outside.txt",b"fixture"),("Hornet/description.lua",b"name='test'")])
        (self.folder/"package.zip").write_bytes(data)
        receipt={**self.receipt,"sha256":hashlib.sha256(data).hexdigest(),"size_bytes":len(data)}
        (self.folder/"receipt.json").write_text(json.dumps(receipt))
        with self.assertRaises(Rejected):
            self.inspect()
        self.scanner.scan.assert_not_called()
        self.assertFalse((self.work.parent/"outside.txt").exists())

    def test_expanded_limit_blocks(self):
        with self.assertRaises(Rejected):
            self.inspect(replace(Limits(),expanded=8))
        self.scanner.scan.assert_not_called()

    def test_member_limit_blocks(self):
        with self.assertRaises(Rejected):
            self.inspect(replace(Limits(),member=16))
        self.scanner.scan.assert_not_called()

    def test_extraction_enforces_runtime_total_limit(self):
        archive=self.folder/"package.zip"
        details=validate_zip(archive,Limits())
        dest=self.work/"extract"
        dest.mkdir()
        with self.assertRaisesRegex(ScanBlocked,"extraction_limit"):
            extract_bounded(archive,dest,replace(Limits(),expanded=16),details)
        self.assertLessEqual(sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()),16)

    def test_extraction_enforces_runtime_member_limit(self):
        archive=self.folder/"package.zip"
        details=validate_zip(archive,Limits())
        dest=self.work/"extract"
        dest.mkdir()
        with self.assertRaisesRegex(ScanBlocked,"extraction_limit"):
            extract_bounded(archive,dest,replace(Limits(),member=16),details)
        self.assertTrue(all(p.stat().st_size<=16 for p in dest.rglob("*") if p.is_file()))

    def test_invalid_id_blocks(self):
        with self.assertRaises(ScanBlocked):
            inspect_upload(self.root,self.work,"../other",self.scanner)
        self.scanner.scan.assert_not_called()

    def test_workspace_overlap_blocks(self):
        with self.assertRaises(ScanBlocked):
            inspect_upload(self.root,self.root,self.uid,self.scanner)

    def test_competing_inspection_preserves_lock_and_can_retry(self):
        lock = self.work/".inspection.lock"
        with operator_lock(lock, "fixture_busy"):
            with self.assertRaises(Busy):
                self.inspect()
            self.assertTrue(lock.is_file())
        self.assertEqual(self.inspect()["files_scanned"], 2)
        self.assertTrue(lock.is_file())

    def test_inspection_lock_releases_after_process_exit(self):
        lock = self.work/".inspection.lock"
        program = (
            "import os, sys; from pathlib import Path; from quarantine import operator_lock\n"
            "with operator_lock(Path(sys.argv[1]), 'fixture_busy'):\n"
            "    os._exit(0)\n"
        )
        subprocess.run([sys.executable, "-c", program, str(lock)],
                       cwd=Path(__file__).resolve().parents[1], check=True, timeout=10)
        self.assertTrue(lock.is_file())
        self.assertEqual(self.inspect()["files_scanned"], 2)

    def test_bad_receipt_blocks(self):
        (self.folder/"receipt.json").write_text("{}")
        with self.assertRaises(ScanBlocked):
            self.inspect()
        self.scanner.scan.assert_not_called()

    def test_insufficient_space_blocks(self):
        with patch("quarantine_inspect.shutil.disk_usage",return_value=Mock(free=0)):
            with self.assertRaisesRegex(ScanBlocked,"capacity"):
                self.inspect()
        self.assertEqual(list(self.work.iterdir()),[self.work/".inspection.lock"])

class ScannerTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        exe=self.root/"clamscan.exe"
        exe.write_bytes(b"fixture; never executed")
        self.scanner=ClamAV(exe,self.root,timeout=5)
        self.target=self.root/"package.zip"
        self.target.write_bytes(b"fixture")

    def response(self,code=0,summary=None,stderr=b""):
        return subprocess.CompletedProcess([],code,stdout=summary if summary is not None else
            b"Known viruses: 1000\nScanned files: 1\nInfected files: 0\n",stderr=stderr)

    def run_scan(self):
        return self.scanner.scan(self.target,1,self.root)

    def test_clean_requires_complete_summary(self):
        with patch("quarantine_inspect.subprocess.run",return_value=self.response()) as run:
            self.assertEqual(self.run_scan(),{"scanned_files":1})
        args=run.call_args.args[0]
        self.assertIn("--alert-exceeds-max=yes",args)
        self.assertIn("--fail-if-cvd-older-than=2",args)
        self.assertIn("--official-db-only=yes",args)
        self.assertFalse(run.call_args.kwargs["shell"])

    def test_detection_blocks(self):
        with patch("quarantine_inspect.subprocess.run",return_value=self.response(1)):
            with self.assertRaisesRegex(ScanBlocked,"alert"):
                self.run_scan()

    def test_error_or_unknown_status_blocks(self):
        for code in (2,3,-1):
            with self.subTest(code=code),patch("quarantine_inspect.subprocess.run",return_value=self.response(code)):
                with self.assertRaises(ScanBlocked):
                    self.run_scan()

    def test_timeout_blocks(self):
        with patch("quarantine_inspect.subprocess.run",side_effect=subprocess.TimeoutExpired([],5)):
            with self.assertRaises(ScanBlocked):
                self.run_scan()

    def test_unavailable_scanner_blocks(self):
        with patch("quarantine_inspect.subprocess.run",side_effect=FileNotFoundError()):
            with self.assertRaises(ScanBlocked):
                self.run_scan()

    def test_incomplete_summary_blocks(self):
        for summary in (b"",b"Known viruses: 1000\nScanned files: 0\nInfected files: 0\n",
                        b"Known viruses: 0\nScanned files: 1\nInfected files: 0\n",
                        b"Known viruses: 1000\nScanned files: 1\nInfected files: 1\n"):
            with self.subTest(summary=summary),patch("quarantine_inspect.subprocess.run",return_value=self.response(summary=summary)):
                with self.assertRaises(ScanBlocked):
                    self.run_scan()

    def test_warning_blocks_even_with_exit_zero(self):
        with patch("quarantine_inspect.subprocess.run",return_value=self.response(stderr=b"scanner warning")):
            with self.assertRaises(ScanBlocked):
                self.run_scan()

    def test_missing_executable_blocks(self):
        with self.assertRaises(ScanBlocked):
            ClamAV(self.root/"missing.exe",self.root)
