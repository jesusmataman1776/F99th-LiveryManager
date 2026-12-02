# Manager controls increment 001

Development baseline 9301c16; no production deployment.

- Enable installation only for selected aircraft with actionable packages.
- Display package identifiers, versions and actions before confirmation.
- Recheck authorization, DCS-running protection and the current catalog before installation.
- Reject a changed actionable package plan, including changed checksums, file IDs or targets.
- Preserve selected aircraft during catalog refresh; reject locked refresh requests.
- Windows batch and GitHub Manager build target the Qt entry point.
- 94 offline regression tests passed, including 10 Qt tests.
- Live OAuth, signed manifest, authenticated downloads, automatic updates, malware scanning and full production qualification remain pending. Package confirmation does not authenticate the manifest.
