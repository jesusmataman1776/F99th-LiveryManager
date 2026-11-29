# Operational test report 001

Build #1, v0.3.0-dev: automated syntax checks and regression tests passed; Windows executable compiled. Operator confirmed GUI launch, Google Drive manifest retrieval, DCS.openbeta profile selection, Hornet 1.0.0 installation and successful DCS operation. DCS results are operator-reported.

Controlled update: Drive manifest revision 3 advertises Hornet 1.0.1 with identical ZIP bytes and checksum to 1.0.0. No texture changes. Verify automatic update on refresh with DCS closed, version record, backup folder, and DCS operation. Still pending: periodic timing, DCS-running deferral, rollback fault injection, large downloads, other aircraft, production release.

## Version update test — 003
Operator screenshot confirms Hornet installed version 1.0.1 matches available version 1.0.1 (Current), and installation sequence finished. Other aircraft remain Not released. Automatic update checkbox is unchecked in evidence; unattended execution, backup integrity, DCS operation after update, hourly timing and rollback remain unverified.

## Backup verification — 004
Operator confirmed the transaction backup directory contains the previous Hornet livery after the 1.0.1 update. Backup creation passes operator inspection. Byte-level backup integrity, restoration and failure-induced rollback remain unverified.

## Publisher-to-Manager distribution test
Publisher v0.2.0-dev built and launched; operator screenshots confirm OAuth connection, manifest revision 3 retrieval, package preparation and successful publication of Hornet 1.0.2 with manifest revision 4 readback. Drive listing confirmed new ZIP and retained previous packages. Manager v0.3.0-dev screenshot confirms 1.0.2 installed and Current, automatic updates enabled. Exact automatic trigger and post-update DCS visual check remain to be confirmed. Hourly timing, failure rollback, multi-publisher concurrency, other aircraft and security qualification remain open.
