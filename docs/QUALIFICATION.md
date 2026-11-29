# Development qualification gate
Run the Windows development build workflow manually from Actions, or run build_windows.bat locally. Compilation and tests must pass before an executable is produced. A successful build does not certify DCS compatibility.

Use a disposable Windows DCS profile with Config folder. Keep unattended updates disabled. Confirm manifest access using a normal member account or approved anonymous access. Inspect the actual Hornet ZIP, remove outer wrappers, check description.lua and texture files, verify target in DCS, record size and SHA-256, then publish to a separate test catalog before any production release. Verify installation, update, personal collision, checksum rejection, DCS process deferral, backup recovery, and visual appearance in Mission Editor. Do not enable production manifest entries until qualification is complete.

Current source limitations: Drive confirmation pages and private OAuth downloads are not handled; crash recovery is manual; no code signing or custom icon. Do not distribute development artifacts as production software.
