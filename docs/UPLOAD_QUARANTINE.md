# Increment 3 — Development quarantine intake

Status: development only. No public deployment, cloud writes, publication, extraction, or download endpoint.

Provision an absolute, dedicated non-public directory outside the source tree, restricted to the service account. Set F99TH_QUARANTINE_DIR to this directory and F99TH_UPLOAD_DISCORD_IDS to a comma-separated list of explicitly approved Discord user IDs. Missing configuration denies uploads. Existing guild and role policy remains unchanged. The service verifies membership, role and uploader ID before reading an upload and again before committing it.

POST /uploads accepts a raw application/zip body with Content-Length, a lowercase hexadecimal X-Content-SHA256 header and an opaque session bearer token. HTTP 202 means quarantine receipt only. Retain the receipt ID. The server generates storage names, verifies actual size and SHA-256, validates ZIP structure, streams members to check CRC and file signatures, and atomically moves staged bytes and receipt into quarantine. It does not extract or execute files. Rejected requests clean up staging under normal operation. A crash can leave incoming directories; inspect and remove only after confirming no upload is active.

Development limits:
- 256 MiB compressed archive; 1 GiB expanded total; 128 MiB per member.
- 2,000 ZIP entries; 200:1 maximum per-member expansion; 4 MiB central directory.
- 2 GiB storage quota; 100 package directories; 64 MiB minimum free-space reserve at intake; one concurrent upload per process; three upload requests per peer per minute.
- ZIP stored/deflated only; no encrypted entries, ZIP64, archive comments, links, duplicate paths, case collisions, traversal, or unsafe Windows names.
- Each top-level livery directory requires UTF-8 description.lua (256 KiB maximum); other files limited to DDS, PNG, JPEG or BMP with matching initial signatures. These checks are not full image decoding or Lua safety analysis. Validate the provisional allowlist against real squadron assets before release.

Receipts include server-verified Discord ID, SHA-256, length, counts, timestamp and quarantined_pending_scan state. The new Publisher uses read-only Drive catalog access and submits through the authenticated endpoint. Its legacy direct-write function is disabled. Previously distributed executables and existing Drive permissions are not revoked by this source change.

Before deployment: implement ClamAV archive and extracted-file scanning, safe bounded extraction, moderation, immutable approved storage, signed manifest, authenticated downloads and publication, storage ACL verification, filesystem free-space protection under concurrent load, crash recovery, request buffering and reverse-proxy timeouts/rate limits, audit retention, live OAuth qualification, and independent adversarial tests. Do not treat a successful intake as a clean or approved livery. No production credentials or actual packages are required for the synthetic regression tests.
