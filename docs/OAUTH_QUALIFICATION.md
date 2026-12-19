# Secure edition OAuth qualification

Use an isolated HTTPS origin and a test Discord application. Register the exact F99TH_AUTH_URL plus /auth/callback. Supply DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET to the broker process only. Keep public client mode disabled for this confidential broker. Use matching v2 Manager, Publisher and broker builds. Keep one broker process because login state is in memory.

Run python -m unittest discover -s tests in a clean development environment. Tests simulate Discord. They do not establish live provider acceptance.

## Proxy logging

Use a dedicated authentication host. Disable request tracing and request capture on every upstream hop. Exclude query strings, cookies, Authorization, Location, request bodies and response bodies. Restrict log file permissions. For an isolated NGINX test host, place this format in the http context and the access_log directive in the dedicated server context, replacing inherited or duplicate access logs.

```nginx
log_format f99th_safe '$time_iso8601 $request_method $status $request_time';
access_log logs/f99th-safe.log f99th_safe;
```

Error logs and upstream providers can independently capture URLs. Before live sign-in, send synthetic callback and browser requests with unique dummy values in query and cookie fields. Check access, error, proxy, tracing and broker logs for those values. Stop if any value is recorded or logging cannot be verified. Do not use real credentials for this check.

## Acceptance

1. Sign in with a screened regular member. Confirm catalog, preview and approved download access. Confirm upload denial. Check that denied consent and pending membership prevent login.
2. Confirm a listed Skin Maker or Mission Builder can submit only to quarantine. Remove the role and verify upload denial. Reauthenticate for normal downloads. Remove guild membership and confirm access ends.
3. Verify the provider accepts S256 with the configured confidential app. Never retry without PKCE. Verify a different browser cannot complete the callback.
4. Sign out. Verify local session rejection and a discord_revocation event with confirmed true. A false result requires separate Discord authorization removal. Use a dedicated test account because revocation can affect other sessions sharing that authorization.
5. Record build SHA, UTC time and outcomes only. Stop the isolated broker after testing. Keep production services unchanged.
