# F99th-LiveryManager
DCS World automated aircraft livery installer and updater for the F99th Virtual Fighter Squadron.


## Development baseline — v0.1.0 (planned)
Windows desktop utility for DCS World. Members select aircraft, download approved livery ZIP packages from Google Drive, and receive updates for selected aircraft.

- Python desktop client; proposed CustomTkinter interface and PyInstaller packaging.
- Remote JSON manifest defines aircraft, package file IDs, versions and SHA-256 hashes.
- Install under the user-selected DCS Saved Games profile's Liveries directory.
- Preserve unrelated liveries, reject unsafe ZIP paths and verify checksums before installation. Back up managed files and support rollback.
- Retain aircraft selections and installation records locally. Proposed update interval: 60 minutes, with installation deferred while DCS is running.

## Status
Design only; no executable or production Google Drive configuration yet.

## Next steps
1. Configure Google Drive repository and read-only download access.
2. Implement manifest validation and package download.
3. Implement safe installation, version tracking and GUI.
4. Test on Windows with sample liveries before release.

Do not commit credentials, tokens or aircraft texture archives to this public repository.
