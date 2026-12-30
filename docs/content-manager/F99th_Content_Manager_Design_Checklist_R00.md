# F99th Content Manager — Detailed Design Checklist
**Revision R00 | 30 December 2026 | Status: Proposed requirements; implementation not started or verified**

## 1. Application architecture and first-run configuration
- [ ] Single Windows desktop application built from the existing F99th livery manager, after source review.
- [ ] Two operating modes: Content Manager and Content Uploader; switch without restarting.
- [ ] Preconfigure published Google Drive repository and catalog links.
- [ ] First-run wizard requires only DCS installation, DCS Saved Games, and backup folders; offer automatic detection and validate paths.
- [ ] Preserve user settings; allow changes in Settings.
- [ ] No mandatory background process; refresh catalog on launch and by manual sync.
- [ ] Provide signed/versioned application updates, announced via Discord.

## 2. Visual identity and usability
- [ ] Use approved F99th insignia, squadron colors, aircraft artwork, and consistent aviation-themed controls.
- [ ] Shared navigation, consistent terminology, readable layouts, clear progress and errors.
- [ ] Manager: prioritize catalog, installed status, updates, and one-click actions.
- [ ] Uploader: guided workflow, format/structure instructions, validation and listing preview.
- [ ] Distinguish required and optional packages; avoid unnecessary dashboard metrics.

## 3. Content Manager
- [ ] Catalog sections: Liveries, Mods, Missions, Installed, Updates.
- [ ] Categorize liveries by aircraft/airframe, mods by type and supported aircraft, missions by theater and mission type.
- [ ] Search and filter; show thumbnails, descriptions, creator credit, version, release notes, requirements and installation instructions.
- [ ] Support direct authorized downloads from Google Drive; no manual repository setup for pilots.
- [ ] Install, update, uninstall, restore and optionally sync all required content in one action.
- [ ] Track installed package ID/version and exact file ownership; avoid deleting unmanaged files.
- [ ] Verify package manifest, size and SHA-256; require user confirmation for conflicts and protected game-folder changes.
- [ ] Back up replaced files, support rollback and interrupted-operation recovery.
- [ ] Warn about known multiplayer integrity-check risks; never guarantee integrity without testing.
- [ ] Show progress, transfer failures, retry and actionable diagnostic output.
- [ ] Support campaign/training profiles, dependency checks and mission-readiness checks (later phase).
- [ ] Mission viewer: briefings, theater, aircraft, requirements and preview artwork.

## 4. Common uploader workflow
- [ ] Select Livery, Mod or Mission; import local files with browse or drag-and-drop.
- [ ] Explain supported formats and expected folder structure; detect package type where reliable.
- [ ] Safely inspect archives without running embedded code; reject unsafe paths and suspicious packages.
- [ ] Validate required files, naming, metadata and compatibility; flag discrepancies before publishing.
- [ ] Collect title, creator credit, version, description (typed or imported), thumbnail, optional screenshots and installation instructions.
- [ ] Automatically create consistent filenames and a machine-readable manifest; preview name, listing, destination and file contents.
- [ ] Detect duplicate content and version conflicts; preserve stable content IDs across revisions.
- [ ] Package, hash, upload and verify files; update the catalog only after successful upload.
- [ ] Require authenticated repository write access; pilot downloads need no write credentials.
- [ ] Members submit for moderation; authorized administrators approve/publish or reject with reasons.
- [ ] Never republish third-party assets without redistribution permission.

## 5. Livery uploader
- [ ] Identify supported airframe from known folder names/metadata; request confirmation when ambiguous.
- [ ] Validate required description.lua and referenced textures where applicable; show DCS-compatible folder example.
- [ ] Preserve exact DCS-required internal names and paths.
- [ ] Standardize external package identity: F99th_<Aircraft>_<Livery>_<Variant>_v<Version>.zip.
- [ ] Route automatically to Liveries/<Aircraft>; halt on unsupported or ambiguous designation.

## 6. Mod uploader
- [ ] Identify mod category/aircraft and installation target (Saved Games or DCS installation).
- [ ] Inspect package layout and dependencies; flag overwrites, executable/script files and integrity risks.
- [ ] Include DCS compatibility, version, creator, license and install/uninstall instructions.
- [ ] Route to Mods/<Category>/<Aircraft or General>; reject unsafe or unsupported packages.
- [ ] Do not execute third-party content during validation.

## 7. Mission uploader
- [ ] Accept .miz and inspect archive safely; identify internal mission data and map/theater identifier.
- [ ] Automatically route to Missions/<Map>, e.g. Missions/Syria or Missions/Caucasus; no manual folder selection.
- [ ] Validate mission structure, mission/briefings, embedded resources and references, required modules/mods and scripts as feasible.
- [ ] Flag missing briefings, unrecognized maps, invalid archives and unresolved prerequisites.
- [ ] Collect mission title, version, author, mission type, preview and notes; generate standardized filename and catalog metadata.
- [ ] Distinguish structural validation from in-game test certification.
- [ ] Later: authorized deployment to Georgia F99th3 and Pennsylvania servers with separate approval and rollback.

## 8. Google Drive repository and Discord
- [ ] Confirm current repository structure, published manifest URL, access permissions and service limits.
- [ ] Map stable content IDs to verified Drive file IDs; support version history, archive and replacement workflow.
- [ ] Keep write permissions least-privilege; no embedded administrator keys in distributed client.
- [ ] Post one Discord announcement only after verified publication (new content, revised content, or application release).
- [ ] Include item title, thumbnail, aircraft/map, version, release notes, required/optional flag and catalog link.
- [ ] Keep webhook credentials server-side; avoid duplicate announcements; log delivery failures.
- [ ] Keep application quiet when closed; Discord is the primary notification channel.

## 9. Acceptance testing and deployment
- [ ] Inspect existing manager code, repository format and approved F99th artwork before selecting implementation approach.
- [ ] Test clean install and three-folder setup; test both modes and each content type.
- [ ] Test large downloads, network failure, invalid archives, duplicate versions, conflicting files, update/restore and interrupted installations.
- [ ] Test authentication boundaries, approval workflow, Drive routing, catalog consistency and Discord announcements.
- [ ] Test installation in actual DCS and relevant multiplayer environment.
- [ ] Run pilot beta; review usability and gather feedback before production release.

## Phased delivery proposal
1. Core: shared shell, setup, Drive catalog, livery installation/uploader, safety and rollback.
2. Expansion: mod and mission upload/validation, moderation, Discord announcements.
3. Operations: profiles, dependency/readiness checks, application updates, optional server deployment.

**Open decisions:** Existing code technology and reuse, approved visual assets and palette, exact Drive schema and account access, moderation policy, DCS package validation rules, Discord channel and deployment authorization. All mockup content/statuses are illustrative.
