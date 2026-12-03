# Development moderation and storage qualification

Moderation is a local operator action. Run the broker on loopback and use an approved private HTTPS route for any integration test. Use development identities, an ephemeral signing key and synthetic fixtures. Keep live DCS paths outside every configured storage root.

## Identity and evidence

Publisher proposals carry exactly the aircraft ID, stable package ID, version, install target, name and description. The Publisher, broker and operator use the same validation rules. Display names are single-line and at most 120 characters. Descriptions are at most 500 characters and may include line breaks and tabs. The UTF-8 JSON proposal is capped at 1,800 bytes. The creator is the Discord ID verified by the broker and persisted in the quarantine receipt.

Run `python secure_store.py --help` for the operator commands. Use `queue` to inspect quarantine receipts. Use `approve` with the proposal file, moderator Discord ID, inspection workspace, ClamAV executable and signature database. Review the livery and its Lua during moderation. A clean scan represents scanner results for the submitted bytes. Use `reject` to persist a rejection reason and operator ID. A stable package ID advances only to a higher version without changing its approved install target.

Each approval creates an immutable versioned package directory and an `approval.json` record with the original receipt, moderator, exact metadata, scan coverage, preview checksums, decision time and intended catalog revision. The signed catalog includes the approval record's SHA-256. Use it to verify the exact bytes of `approval.json` in a restricted audit review. Rejections are committed atomically in separate local records. Keep restricted backups of signed catalogs, decisions and broker audit logs under the operator's retention policy. Retain the signed catalog that included each historical package to verify the original evidence after later revisions.

## Filesystem and account checks

Provision dedicated absolute paths on a local filesystem with inherited ACLs. Use separate non-administrator broker and operator accounts. Keep the operator signing key and scanner workspace inaccessible to the broker. On Windows, verify the ACL on each configured root and on actual generated ZIP, receipt, preview and evidence files while signed in as the intended accounts. On POSIX, use restricted parent modes and inheritance so the test accounts get only the documented cross-account access.

| Location | Broker identity | Operator identity |
| --- | --- | --- |
| Quarantine | Create and read intake records | Read committed records and ZIPs |
| Inspection workspace | No access | Read, write and delete test extracts |
| Approved store | Read catalog, finalized packages and previews | Create decisions, immutable package directories and signed catalogs |
| Catalog public key | Read | Install through controlled provisioning |
| Catalog private key | No access | Read during signing |
| Broker audit sink | Append and rotate using the configured sink | Read for authorized review |

Qualify both allowed and denied operations using synthetic data and effective identities. Verify that an unrelated local identity has no access, the broker cannot alter approved bytes or use the signing key, and the operator can scan a broker-created receipt. Run simultaneous moderation attempts to verify lock behavior, and check actual free-space and quota outcomes under expected load with isolated volumes. The intake limits one upload per broker process, with a 2 GiB logical quarantine quota. The inspector requires free space for the archive, the permitted expansion and a 256 MiB reserve. The approved store counts package directories and checks free space before staging. Use operating-system volume or directory quotas to bound total approved-store consumption and retain headroom for concurrent I/O.

## Interrupted operation recovery

- Retain the fixed `.inspection.lock` and `.moderation.lock` files. The OS releases their locks when a process exits. Keep those filenames in place so all operators continue to contend on the same file.
- When an approval is interrupted before catalog publication, verify the current signed catalog and associated evidence. If the record is for the next catalog revision, retry the same upload, metadata and moderator. The retry rescans from quarantine and recreates evidence before signing. If the catalog already lists the upload, treat it as published. If the revision has advanced or evidence is inconsistent, preserve the record and reconcile from the signed catalog and backups before any manual changes. Earlier published versions remain immutable.
- A process crash can leave `.incoming-*`, `inspect-*`, `.approval-*`, `.decision-*`, or `.catalog-*` staging artifacts. Only an operator should reconcile and remove staging artifacts after confirming the relevant service or operation is idle and the files are outside all committed records. Retain interrupted evidence when needed for audit.
- If Publisher reports an unconfirmed submission, look up the upload by creator and checksum in the quarantine queue before sending another request.

Offline tests cover evidence binding, role removal, preview integrity, scanner failure with synthetic fixtures, and retry after a failed signed-catalog commit. Effective Windows ACLs, local filesystem power-loss behavior, disk quotas under representative load, live OAuth, a current ClamAV detection result, signature refresh, retention, DCS compatibility, and separate Windows account operation require local development qualification.
