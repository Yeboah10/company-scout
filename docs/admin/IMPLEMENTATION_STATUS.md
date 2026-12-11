# Private owner dashboard implementation

## Foundation and sign-in

- PR #8 retired the old usage page and token access. The live paths return `410 Gone`.
- Migrations `000` to `002` cover the existing schema, additive user/company/run fields, and private owner sessions, sign-in attempts and audit records.
- Existing reports and account rows are preserved. Historical runs have no assigned user until their ownership can be verified. Suspension is introduced with the later user-management work.
- The owner sign-in uses a separate Google callback, a verified Google account ID and email, a database-backed session, and a sign-out request tied to the same site and session. The route is disabled by default.
- This stage provides the private sign-in page and account screen. Research tracking, charts, user management, company history, quotas, and health views follow in later changes.
- Tests cover fresh and existing databases, migration retries and concurrent execution, ordinary user denial, verified Google claims, single-use sign-in, session expiry and logout. The local suite passed against a temporary PostgreSQL 16 database with simulated Google credentials.

## Before any production enablement

- Run the migrations against an isolated staging database with `python -m backend.migrate`. Use a direct PostgreSQL connection, since the migration advisory lock must stay on the same connection between transactions.
- Use a separate staging origin and create a Google OAuth web client in Google Cloud. Register the exact HTTPS callback `https://<staging-host>/admin/auth/google/callback`. Staging should use its own database and secrets. A separate client is recommended. If reusing the existing client, register the additional callback and review how its settings affect ordinary sign-in.
- Set up two-step verification on the owner’s Google account. The owner authorizes the correct Google account during provisioning.
- Obtain a fresh Google ID token for that account and a web client you control. One option is Google's OAuth 2.0 Playground with a temporary test client, its Playground redirect registered, your own OAuth credentials selected, and the `openid email` scopes. Exchange the code for tokens and use the `id_token` from the response locally. Run `python -m backend.admin_identity` with that client ID and the expected owner email. The command verifies the token and prints the stable Google subject for `ADMIN_OWNER_GOOGLE_SUB`. Keep the token, client secret and credentials out of chat and source control. Remove the temporary Playground redirect and revoke its grant after setup.
- Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `ADMIN_OWNER_EMAIL`, `ADMIN_OWNER_GOOGLE_SUB`, and a fresh random `ADMIN_SESSION_SECRET` of at least 32 bytes. Set `ADMIN_ALLOWED_ORIGIN` to the exact HTTPS origin with no trailing slash and `ADMIN_GOOGLE_REDIRECT_URI` to that origin plus `/admin/auth/google/callback`. Apply environment changes across all instances at once. Generate a fresh session secret when changing or restoring owner settings so older sessions remain invalid.
- Keep `ADMIN_ENABLED=false` on production. On staging, check the correct account, an ordinary account, logout, database outage, callback URLs, and the public site's existing flows. Review the public site's scripts and user-generated content for same-origin access risks. Confirm the hosting proxy's address handling and that access/error logs do not retain callback query strings.
- Production rollout requires a separate review of the database, backups, deployment and enablement. If access must be withdrawn, disable the feature and rotate the session secret before reenabling. Retention and scheduled cleanup for expired sessions and audit entries belong to the later operational release work.
