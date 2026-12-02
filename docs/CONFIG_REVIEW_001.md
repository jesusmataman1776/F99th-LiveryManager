# Configuration control review 001 ? v0.4.0 development

- Original remote baseline: f174755 (upload quarantine). All three corresponding local branch trees matched their remote counterparts. The original UI branch was one commit behind its remote documentation update.
- Integration branch: develop/v0.4.0-config-review. Reconciliation merge 43ce6ca retains all local tips as parents without changing the verified latest remote tree. Existing branches and worktree remain unchanged.
- Initial regression suite: 84 passed on Jesse-Rig. Added four offline Qt state smoke tests and isolated the test log handler, closing it before deleting temporary files on Windows.
- Both manually triggered Windows build workflows install Qt dependencies before regression tests. No workflow dispatched; no executable built or released.
- Authentication and quarantine intake are development-only. Accepted uploads remain pending scan, not approved for distribution. No live OAuth or cloud writes were tested.
- Release blockers: ClamAV, bounded extraction, moderation, immutable storage, signed manifest, authenticated downloads, production proxy and ACL qualification, real-package limits and recovery tests. Image signatures and UTF-8 Lua validation do not establish content safety.
- Existing Manager workflow still targets the legacy Tkinter entry point; migration to the Qt packaging target requires separate build qualification. Previously distributed binaries and Drive permissions are unchanged.
