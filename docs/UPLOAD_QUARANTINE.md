# Increment 3 — Development quarantine intake

Status: development only. No public deployment, cloud writes, publication, extraction, or download endpoint.

Provision an absolute, dedicated non-public directory outside the source tree, writable by the service account and readable by the inspection operator. Set F99TH_QUARANTINE_DIR to this directory. The role-only policy ignores the old F99TH_UPLOAD_DISCORD_IDS setting. Update the broker and both clients together for f99th-role-upload-v3. Missing configuration denies uploads. Publisher requests the upload permission at sign-in. The broker requires membership in guild 302322959140519936, either Skin Makers (697613792871186442) or mission builder (579701083459420183), and configured quarantine. Manager requests member access only. Upload permission never grants approval or direct publication. The service verifies membership, identity and qualifying role before reading an upload and again before committing it.

POST /uploads accepts a raw application/zip body with Content-Length, a lowercase hexadecimal X-Content-SHA256 header and an opaque session bearer token. HTTP 202 means quarantine receipt only. Retain the receipt ID. The server generates storage names, verifies actual size and SHA-256, validates ZIP structure, streams members to check CRC and file signatures, and atomically moves staged bytes and receipt into quarantine. It does not extract or execute files. Rejected requests clean up staging under normal operation. A crash can leave incoming directories; inspect and remove only after confirming no upload is active.

Development limits:
- 256 MiB compressed archive; 1 GiB expanded total; 128 MiB per member.
- 2,000 ZIP entries; 200:1 maximum per-member expansion; 4 MiB central directory.
- 2 GiB storage quota; 100 package directories; 64 MiB minimum free-space reserve at intake; one concurrent upload per process; three upload requests per peer per minute.
- ZIP stored/deflated only; no encrypted entries, ZIP64, archive comments, links, duplicate paths, case collisions, traversal, or unsafe Windows names.
- Each top-level livery directory requires UTF-8 description.lua (256 KiB maximum); other files limited to DDS, PNG, JPEG or BMP with matching initial signatures. These checks are not full image decoding or Lua safety analysis. Validate the provisional allowlist against real squadron assets before release.

Receipts include server-verified Discord ID, SHA-256, length, counts, timestamp and quarantined_pending_scan state. The secure Publisher submits through the authenticated endpoint. Its legacy direct-write function is disabled. Previously distributed executables and existing Drive permissions are not revoked by this source change.

Development qualification and operating procedures are documented in [moderation and storage qualification](MODERATION.md). Keep audit files restricted and qualify the actual HTTPS proxy limits, OAuth and file permissions with development identities before approving service use.
