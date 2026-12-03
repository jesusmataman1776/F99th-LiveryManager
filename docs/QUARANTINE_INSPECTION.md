# Quarantine inspection for development

The local operator CLI in quarantine_inspect.py adds inspection after authenticated upload intake. It does not expose a network endpoint, perform publication, edit the original receipt, or grant authorization to distribute any package.

## Preconditions

- Install a supported, trusted ClamAV release from its official distribution and provision a signature directory maintained by FreshClam. The scanner rejects a database older than two days; automatic signature refresh and live scanner qualification are separate pending tasks.
- Provide absolute paths to clamscan.exe, the trusted database, the quarantine root and a separate inspection workspace. Provision restricted service-account ACLs and disk quotas outside the repository and public directories. The code rejects links/reparse points and overlapping workspace paths; it does not configure or certify Windows ACLs.
- Keep one inspection worker per dedicated workspace. Do not share a workspace with other jobs. The fixed lock file is retained across runs and the OS releases the lock on process exit. Reconcile abandoned temporary data with the workspace idle.
- Run with least privilege, no public exposure and no access to live DCS profiles. Scanner engine and runtime integrity must be separately qualified.

## Operation

Example (replace all paths and the upload ID with approved local development values):

    python quarantine_inspect.py --quarantine C:/F99th/DevQuarantine --workspace C:/F99th/DevInspection --upload-id <32-hex-upload-id> --clamscan C:/ClamAV/clamscan.exe --database C:/ClamAV/database

The inspector validates the receipt and copies a bounded, checksum-matched snapshot to a private temporary directory. It validates ZIP structure before invoking ClamAV on the archive. Only after a clean scan does it extract members with exclusive creation, path checks, entry count, per-file and total expanded limits. It scans the extracted tree and checks the reported file count. Temporary extracted data is removed at normal completion or failure. Original quarantine bytes and receipt remain intact.

Exit zero produces JSON evidence with status scan_passed_pending_moderation and publication_authorized=false. Every other result is blocked, including malware/heuristic alerts, timeout, nonzero exit, stale signatures, unexpected output, invalid receipt, checksum mismatch and insufficient storage. Store operator evidence in a restricted audit location; the CLI does not persist an authoritative scan state. No scan result is a publication decision. A clean result is not proof that Lua or images are safe.

## Development limits and validation

Archive: 256 MiB; expanded total: 1 GiB; member: 128 MiB; entries: 2,000. The original intake validation also enforces compression-ratio and path rules. Scanner options require official signatures, a fresh database, archive scanning, scan-limit alerts and a complete summary. Each invocation has a bounded timeout (default 300 seconds).

References: https://docs.clamav.net/manual/Usage/Scanning.html and https://github.com/Cisco-Talos/clamav/blob/main/docs/man/clamscan.1.in

Regression tests use synthetic ZIPs and mocked scanner responses. The moderation CLI reruns inspection before publication. See [moderation and storage qualification](MODERATION.md) for evidence, recovery and outstanding host checks. Do not deploy to production.
