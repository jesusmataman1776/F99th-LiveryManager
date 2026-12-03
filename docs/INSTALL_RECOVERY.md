# Manager installation recovery

A Manager install takes an exclusive per-profile guard and prepares a transaction under `.f99th-livery-manager`. Before changing live livery directories it writes the planned changes, filesystem directory identities, and expected install-record digests to a recovery journal. The installed database is replaced after the directory moves. A second install stops when the profile has an outstanding recovery journal.

## Recover an isolated profile

1. Close Manager and DCS for the profile. Keep a copy of the profile and its current `.f99th-livery-manager` folder before any recovery operation. Perform development qualification on an isolated copy.
2. From this release's source checkout run the command below. Pass the offline profile folder that contains `Liveries`.

   ```text
   python installer.py "PATH_TO_OFFLINE_DCS_SAVED_GAMES_PROFILE" --confirm
   ```

3. **Restored previous install** means Manager restored the prior managed directories. Any interrupted new placements are retained in staging within the reported transaction directory. **Confirmed committed install** means the recorded install and placed directories matched the committed transaction. Original managed directories remain in the transaction backup. Inspect the result and keep the reported evidence until verified.
4. If recovery reports changed evidence, an unexpected destination, an active process, or a missing journal, preserve the profile, lock directory, and transaction directories for manual operator review. An interrupted install from an older release or one interrupted before the journal was saved may need manual recovery. The command requires consistent evidence and leaves unrelated files in place.

Normal exceptions still attempt rollback under the active install's lock. Restarting Manager does not automatically recover an interrupted transaction. Recovery moves only directories identified by the transaction evidence. Recovery can resume after a second interruption without discarding the old or new livery data.

The development tests cover interrupted updates, an interruption partway through recovery, committed state, a competing guard, and preservation of user files. Qualify real Windows process termination on a disposable NTFS profile and test antivirus and power-loss behavior before relying on this for operational recovery.
