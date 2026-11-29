# Automatic updates — development build

The application checks the remote manifest at launch and every 60 minutes while open. Choose the DCS Saved Games profile (must contain Config), select aircraft, and save preferences. Automatic installation is off by default; explicit opt-in is required. Changing profile disables automatic installation. The installer checks for DCS.exe and DCS_server.exe before writing. If running, installation is deferred until a subsequent check or manual refresh. Closing the app stops scheduled checks.

Version comparison is per package and profile. New, Update and Repair are eligible; downgrade, changed target and reused version with changed hash are blocked. Repair currently checks description.lua presence, not every installed texture. Local manifest preview cannot install packages.

Preferences and rotating maintenance logs are in %LOCALAPPDATA%/F99th/LiveryManager. Installed version records are in the selected profile/.f99th-livery-manager. Test with a disposable profile and verified package before enabling unattended updates. Verify access, startup, periodic refresh, persistence, failure handling, DCS deferral and manual installation. No Windows startup integration or production qualification yet.
