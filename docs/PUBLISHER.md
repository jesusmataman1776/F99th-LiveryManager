# F99th Livery Publisher v0.1.0-dev

Offline administrator CLI. No Google credentials or uploads are implemented. Download the current live manifest before preparing a release. Only verified aircraft targets are accepted. Use a source folder containing description.lua, or a parent containing only individual livery folders. Choose a separate output folder.

Example (paths are placeholders):

```powershell
python publisher.py prepare --manifest manifest.json --aircraft fa18c --target FA-18C_hornet --package f99th-hornet-general --version 1.0.2 --source C:/Liveries/Hornet --output C:/Releases --notes 'Test release'
```

Historical procedure only ? do not perform live publication in this development branch. The supported new workflow is quarantine submission; see [UPLOAD_QUARANTINE.md](UPLOAD_QUARANTINE.md). Previously the operator would upload the generated ZIP to the correct Drive aircraft folder as a new file, preserving prior package bytes. Verify the uploaded bytes and record the Drive file ID. Download the latest manifest again. Run finalize with --manifest, --draft (release-draft.json), --file-id and --output (a new candidate JSON path). Review the candidate, verify package access and checksum, then replace the live manifest bytes in place only after approval. If revision changed, stop and prepare again. Use one publisher at a time; finalization does not provide atomic cloud concurrency protection.

Run python -m unittest discover -s tests -v. Windows GUI, OAuth upload, cloud revision preconditions, publication logs and actual release qualification remain pending.
