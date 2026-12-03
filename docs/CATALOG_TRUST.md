# Development catalog signing and renewal

The Manager and distribution service each receive an Ed25519 **public** key PEM at the absolute path in `F99TH_CATALOG_PUBLIC_KEY`. Install it separately from the application and catalog, through a trusted administrator-controlled channel. Set `F99TH_AUTH_URL` to the approved private development HTTPS origin. Use isolated development paths and a development-only key pair. Before using the key, compare the PEM file's SHA-256 against a digest the signer supplies through an independently authenticated administrative channel.

## Signer and service access

1. Provision separate signer and service accounts or execution roles. Pre-create an operator-only key directory, an approved-store root with a `packages` subdirectory, and a separate public-key directory. On Windows use filesystem ACLs and verify effective permissions with the actual identities. The signing account controls the private key and approved-store writes. The distribution service can read the approved store and public key. The Manager needs only the local copy of the public key and its own per-user state directory.
2. On the signing host, generate an Ed25519 key pair in the restricted directory using a trusted OpenSSL installation. Check that neither output exists before running these commands. Use approved absolute paths for the placeholder files.

   ```text
   openssl genpkey -algorithm ED25519 -out private.pem
   openssl pkey -in private.pem -pubout -out public.pem
   openssl dgst -sha256 public.pem
   ```

3. Place the public PEM where the Manager and service can read it and only the provisioning administrator can replace it. Keep the private PEM on the signing host or in an approved secure backup. The moderation CLI opens an unencrypted PKCS#8 PEM, so filesystem protections and restricted backups are required. Exclude it from the repository, application builds, approved store, web service configuration, and logs.
4. For a new isolated store, initialize it from an operator-reviewed aircraft template. Supply paths on the signing host. Initialization creates revision zero and omits legacy package entries.

   ```text
   python secure_store.py --store APPROVED_STORE --key PRIVATE_PEM initialize --template REVIEWED_TEMPLATE
   ```

   Set `F99TH_APPROVED_STORE` and `F99TH_CATALOG_PUBLIC_KEY` for the read-only distribution service. Leave private-key access with the signing account.

## Renewal and recovery

The signed envelope expires 24 hours after signing. Plan a supervised renewal well before expiry, such as every 12 hours with alerts on errors. Run the following from the repository checkout on the signing host under the signing identity.

```text
python secure_store.py --store APPROVED_STORE --key PRIVATE_PEM renew
```

Renewal verifies the stored signature, preserves catalog contents and revision, and atomically replaces the envelope with fresh validity times. An expired but otherwise valid stored catalog can be renewed with the same command. Confirm host time is synchronized, use a qualified member in the isolated HTTPS environment to refresh in Manager, and confirm the signed catalog remains available at its expected revision. No credentials are needed for offline unit tests; a live renewal and ACL check still requires an operator-qualified environment.

Manager saves the highest verified revision and a digest of its catalog content in `F99th/LiveryManager/catalog-trust.sqlite3` under `%LOCALAPPDATA%` (the user home directory on systems without `LOCALAPPDATA`). State is scoped to HTTPS hostname and port and survives logout, restart, and a change of the provisioned key at that origin. The first refresh for an origin uses the provisioned signature and envelope lifetime. Subsequent refreshes reject older revisions and changed content at an already accepted revision. A same-revision renewal with identical content is accepted.

Retain the Manager state and signing store during upgrades. Keep the hostname stable and restore the current approved store from trusted backup if needed. A restore must preserve the highest previously issued revision and its approved content or advance the revision with approved content. If the state database is unreadable, recover it from a trusted current backup and confirm the live signed revision against the signing operator's records before reconnecting. The Manager's local rollback guarantee depends on the integrity and retention of this database. Key rotation is a coordinated trust change. The `renew` command requires the current signing key and cannot migrate a store to a different signer. Qualify a rotation procedure separately, including continuity of the previously accepted revision and coordinated public-key distribution.
