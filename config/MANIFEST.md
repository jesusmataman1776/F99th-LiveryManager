# Manifest v1

`manifest.json` is the draft deployment catalog. Aircraft folder labels are distinct from DCS installation paths. All targets require validation. Publish the raw JSON to the Drive repository root after access setup; do not publish credentials.

Each aircraft has a stable aircraft_id, display name, folder, Drive folder ID, proposed install_targets, targets_verified, visible, enabled and packages. The client must reject unsupported manifest versions and refuse installation unless enabled and targets_verified are true. Empty packages means no download available.

Each package requires a unique package_id within its aircraft, version (major.minor.patch), file_id (Drive ZIP), sha256 (64 hex digits), size_bytes (positive integer), install_target (one verified aircraft target), and release_notes (string). ZIP root must contain individual livery directories with description.lua; reject traversal, links and collisions with unmanaged files. Never infer a package target from its filename. Increment revision for each catalog publication and package version for changed ZIP bytes. Upload ZIP first, calculate SHA-256, then publish catalog last. Preserve existing aircraft IDs.

Initial catalog contains no active packages. Existing ZIP files outside Aircraft have not been inspected. Google Drive sharing and runtime authentication remain to be configured.
