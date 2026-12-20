# SEC-05 development qualification

Run from the secured source root in a disposable PowerShell session with the test dependencies installed. Set both variables to absolute, trusted paths on the development host. Keep the official database outside the source tree.

```powershell
$env:F99TH_TEST_CLAMSCAN = 'C:\path\to\clamscan.exe'
$env:F99TH_TEST_DATABASE = 'C:\path\to\database'
python -m unittest discover -s tests -p test_clamav_live.py -v
```

Require one passing test. A skip means the scanner was not qualified. Check the FreshClam log, last scheduled result, and next run separately. Interactive tasks require a signed-in account. Verify unattended updates across sign-out and reboot before production use.

The test stages one synthetic ZIP and generates a temporary signing key and catalog. An empty database and a forced process timeout must each prevent approval. Official signatures must permit inspection of the ZIP and both extracted members without publication. For one invocation only, the test uses a standalone database with one temporary SHA-256 signature for the exact ZIP and requires a named detection. The fixture database has no official CVD timestamp, so only this isolated invocation omits the official database and age checks. The catalog and approved directory must remain unchanged. The same ZIP must then pass a separate approval with official signatures only.

This verifies detection handling, not detection rates. No live malware, service restart, installed database change, antivirus exclusion, production key or production catalog is required.
