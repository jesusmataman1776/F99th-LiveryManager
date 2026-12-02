# F99th Livery Manager and Publisher — User Manual

**Document ID:** F99-LM-UM-001  
**Revision:** 0.1  
**Date:** 2026-12-02  
**Applicability:** Manager v0.4.0-dev (Qt), legacy Manager v0.3.0-dev, Publisher v0.4.0-dev (quarantine), legacy Publisher v0.2.0-dev
**Status:** Development reference — not a production release authorization.

## 1. Purpose and scope

The F99th Livery Manager installs and updates squadron aircraft liveries for DCS World. The Publisher prepares and distributes livery packages through a controlled administrator workflow. This manual describes the user interface, operating procedures, restrictions, and corrective actions. It does not authorize deployment, changes to the live catalog, or changes to access policy.

| Component | Function | Current status |
| --- | --- | --- |
| Manager v0.4.0-dev | Discord-gated catalog and manual installation | Development; security and operational qualification pending |
| Legacy Manager v0.3.0-dev | Google Drive catalog, manual and optional automatic updates | Earlier development build; not protected by the new Discord gate |
| Publisher v0.2.0-dev | Google Drive OAuth, ZIP preparation and publication | Earlier administrator development build; secure Discord-gated publication not implemented |

## 2. Before operation

- Use Windows with an existing DCS World Saved Games profile. The profile must contain a `Config` folder. Use a disposable test profile for development qualification.
- Obtain the applicable development build and instructions from an F99th administrator. Do not distribute unqualified builds as production software.
- Use an internet connection for remote catalog and package access.
- Close DCS World and DCS dedicated server processes before installation.
- Keep a separate backup of personal liveries. Do not place test files in a live profile unnecessarily.

Example profile: `%USERPROFILE%\Saved Games\DCS` or an existing `DCS.openbeta` profile. The actual profile name can differ. Liveries are installed below the selected profile in `Liveries\<aircraft target>\<livery folder>`. Do not select the DCS program installation directory.

## 3. Manager v0.4.0-dev — normal operation

### 3.1 Sign in

The new Manager requires current F99th Discord membership **and** either the **Skin Maker** or **Mission Builder** role. Ordinary membership alone is not sufficient under the current policy. A trusted authentication service must be configured by the administrator. Production deployment of that service is not confirmed.

1. Start F99th Livery Manager. The initial status is **LOCKED — Discord verification required**.
2. Select **Sign in with Discord**.
3. Complete the Discord authorization in the browser. Check that the destination is the approved authentication service and Discord.
4. Return to the Manager. Select **Complete sign-in**.
5. Confirm **Discord member verified — refresh catalog**.
6. Select **Refresh catalog**. Confirm that the catalog displays its manifest revision.

If verification fails, the Manager locks the catalog and blocks installation. Do not bypass the gate or use the legacy client as an access-control workaround. Contact an administrator.

### 3.2 Select a profile and aircraft

1. Select **Select DCS profile**.
2. Select the applicable Saved Games profile with a `Config` folder.
3. Confirm the path displayed in the Manager.
4. Select the aircraft required in the **SELECT** column.
5. Select **Save selections** to retain the profile and aircraft choices.
6. Review **INSTALLED / AVAILABLE** and **STATUS** before installation.

| Indication | Meaning / action |
| --- | --- |
| New | Package has no installation record in this profile. Eligible for installation. |
| Update | A newer version is available. Eligible for installation. |
| Repair | A recorded livery is missing its description.lua file. Eligible for repair. |
| Current | Recorded version and hash agree with the catalog; recorded description.lua files exist. This is not a complete texture-integrity check. |
| Not released | No enabled, verified release is available. Do not install. |
| Available | Released package is listed; select a profile to calculate installation status. |
| Blocked: target changed | Contact an administrator for migration. |
| Blocked: downgrade | Older version is not eligible. |
| Blocked: version reused | Package content changed without a new version. Report the discrepancy. |
| Configuration error | Check the profile and report the condition if it persists. |

### 3.3 Install or update

1. Close DCS and confirm the correct profile and aircraft selections.
2. Select **Install / update selected**.
3. Review the confirmation dialog. Confirm the displayed destination.
4. Permit the Manager to complete the installation sequence. Do not interrupt the operation.
5. Confirm **Installation sequence complete** or **No eligible updates**. Refresh the catalog and check the applicable version and status.
6. Open DCS. In the Mission Editor or an applicable aircraft selection screen, select the installed livery. Check the visual appearance.

The Manager rechecks authorization, retrieves the catalog, and installs only eligible New, Update, or Repair packages. It verifies download size and SHA-256, checks archive paths, and blocks collisions with unrelated or personal liveries. Previous managed folders are backed up when applicable. A batch can stop after some packages have completed; review each package status after a failure.

### 3.4 Sign out and close

Select **Sign out** when finished. The client clears its local authorization and catalog. The development client attempts server-side session revocation. If the server cannot confirm revocation, the client remains locked and the session expires automatically. Closing without sign-out does not explicitly revoke the server session. The Qt build does not perform hourly automatic updates. Use manual refresh and installation.

## 4. Legacy Manager v0.3.0-dev

This section is retained for controlled testing of the earlier build only. It is not an alternative to the current Discord authorization policy.

1. Select **Refresh Google Drive** to retrieve the remote catalog.
2. Select the DCS profile, select aircraft, and select **Save selections**.
3. With DCS closed, select **Install / update selected**.
4. Verify package status and DCS appearance.

The legacy client checks at launch and every 60 minutes while open. **Automatic updates (opt-in)** is off by default. Enable it only for approved testing after verification of the test catalog and profile. A profile change disables automatic installation. If DCS is running, installation is deferred until a later check or manual refresh. Closing the application stops scheduled checks. **Open local manifest** is a preview function and cannot install packages. Windows startup integration and unattended-update qualification remain pending.

## 5. Publisher ? v0.4.0 development quarantine

The new development Publisher cannot publish directly to Drive. The existing Drive connection reads the catalog only. Legacy executables and existing cloud access permissions remain unchanged.

1. Connect to the read-only catalog, select the verified aircraft target, and prepare the ZIP.
2. Configure the trusted HTTPS development authentication origin, then select Discord sign-in and complete the browser flow.
3. Select Complete sign-in. The server separately checks its uploader allowlist on every submission.
4. Select Submit to quarantine. Review the confirmation and retain the receipt ID.
5. A successful submission is quarantined pending scan, not published. Do not install or distribute it.

If upload completion is uncertain, do not retry blindly; request operator inspection of the quarantine receipts. No production endpoint is authorized. See [UPLOAD_QUARANTINE.md](UPLOAD_QUARANTINE.md) for limits and qualification restrictions.

## 6. Fault isolation and recovery

| Symptom | Corrective action |
| --- | --- |
| Discord sign-in fails or Manager locks | Check network, approved authentication service, guild membership and role. Restart sign-in after correcting the condition. |
| Invalid DCS profile | Select the existing Saved Games profile containing Config. |
| Catalog cannot load | Check network and authorized service availability. Report the error if it persists. |
| Close DCS before installation | Close DCS and the dedicated server process if running. Retry with the correct profile. |
| Download size or SHA-256 mismatch | Stop. Do not install manually or bypass validation. Report package ID and version. |
| Personal/unmanaged livery collision | Preserve the personal livery. Contact an administrator to resolve ownership. |
| Another installation is active or recovery is required | Stop. Preserve the transaction files. Request administrator recovery before retrying. |
| Publisher target is not verified | Stop. Request aircraft target qualification. |
| Publication failed or outcome is uncertain | Preserve release files, verify the actual catalog and package state before retrying. |
| Livery not visible in DCS | Verify profile, aircraft target, package version, description.lua and DCS appearance. Report the discrepancy. |

### 6.1 Records and logs

- Manager data: `%LOCALAPPDATA%\F99th\LiveryManager\`.
- Qt preferences: `preferences-qt-dev.json`; Qt log: `qt-development.log`.
- Legacy preferences: `preferences.json`; legacy log: `maintenance.log`.
- Installation records: selected profile `.f99th-livery-manager\installed.json`.
- Transaction backup: use the path reported in the installation result or log.
- Publisher log: `%LOCALAPPDATA%\F99th\Publisher\publication.log`.

Do not delete transaction data or edit installation records to force an update. Automatic crash recovery and full rollback qualification are pending. Request administrator recovery if installation or rollback fails. When reporting a fault, include application version, profile, aircraft, package ID/version, manifest revision, error message and relevant sanitized log excerpt. Remove credentials and tokens before sharing logs.

## 7. Qualification status and future changes

The repository test report records operator-confirmed legacy Hornet installation, version update, backup presence and a Publisher-to-Manager distribution test through Hornet 1.0.2. It does not establish complete rollback, unattended timing, all-aircraft compatibility, or production security qualification. Qt v0.4.0 operation has been reviewed against source, not independently exercised for this manual.

Planned or pending functions are not normal operating procedures: secure server-mediated downloads and uploads, Discord-gated Publisher authorization, quarantine and malware scanning, moderated publication, signed manifests, visual livery gallery, automatic Qt updates, and production release qualification. Add procedures only when the corresponding function is implemented and its qualification status is recorded.

## 8. References

- [Qt v0.4.0 development baseline and access policy](UI_V040.md)
- [Legacy automatic updates](AUTOMATIC_UPDATES.md)
- [Publisher CLI](PUBLISHER.md)
- [Publisher OAuth and restrictions](PUBLISHER_OAUTH.md)
- [Qualification gate](QUALIFICATION.md)
- [Operational test report](TEST_REPORT_001.md)

## 9. Revision record

| Revision | Date | Change |
| --- | --- | --- |
| 0.1 | 2026-12-02 | Initial consolidated user manual. Separate Qt, legacy and Publisher procedures; document access restrictions, fault isolation and qualification limits. |

Maintain this manual as the software changes. Increment the document revision independently of the software version. Record changes in this table and identify the applicable build. Keep development instructions distinct from qualified operating procedures.
