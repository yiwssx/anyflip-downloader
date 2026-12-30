# Identity, authorization and data boundaries

Google OIDC is the interactive production identity provider. The backend is authoritative for every permission and job owner; legacy token compatibility does not grant Google privileges. Initial Google cutover/RBAC deployment is historical accepted work (#68/#69).

Work status and accepted closure are governed by [GitHub Issues](https://github.com/yiwssx/anyflip-downloader/issues), not by this technical document. Historical evidence is not new authorization.

## Authentication protocol and configuration

**Target access:** Only a Google account verified as a member of the Google Workspace domain `rcat.ac.th` may use the Web GUI.

### What changes

- `ANYFLIP_AUTH_MODE=google`: Browser shows **Sign in with Google**; no local usernames, passwords, access tokens, local account provisioning or password-reset database; Admin uses separately enabled server RBAC.
- Google OAuth 2.0 Authorization Code Flow with PKCE, random state and nonce. Google ID token's RSA signature (JWKS) and `iss`, `aud`, `nonce`, `exp`, `iat`, `hd=rcat.ac.th`, `email_verified=true` and `@rcat.ac.th` email address are verified **on the server**. Google `hd` authorization parameter is only a UI hint and is never the sole access check.
- Each user receives a server-managed, HttpOnly, SameSite=Strict session lasting at most 12 hours. Jobs and archived history are assigned by a one-way hash derived from the stable Google account `sub` value; users cannot access other users' jobs.
- Google tokens are not sent to the browser as session credentials and no Google refresh token is stored. Google mode rejects legacy machine Bearer credentials: every Web/API action requires Google login.
- `ANYFLIP_AUTH_MODE=token` remains the **default only to avoid breaking the currently running deployment**. In token mode the original API/GUI work unchanged. In Google mode, `ANYFLIP_WEB_TOKEN` is **not required**, and any legacy Bearer credential is **rejected**. Switch only after HTTPS and OAuth settings are configured. An unknown auth mode fails closed.

### Setup (operator-owned Google Cloud project)

1. In Google Cloud Console, configure the OAuth consent screen / Google Auth Platform. Where possible select **Internal** for the organization's Google Workspace project. Create an OAuth 2.0 Client ID of type **Web application**.
2. Configure the real production **Authorized Redirect URI** exactly: `https://anyflip.rcat.ac.th/auth/google/callback`. Also set the **Authorized JavaScript Origin** to `https://anyflip.rcat.ac.th` if the Google OAuth client UI requires one. The protocol, host, port and path must match exactly. A raw LAN IP such as `http://10.10.1.100:8094` is **not** a suitable Google OAuth production redirect.
3. Keep the client secret only on the server in its existing private `.env` or secret manager, never in GitHub or a frontend variable:

   ```dotenv
   ANYFLIP_AUTH_MODE=google
   GOOGLE_CLIENT_ID=<Google Web OAuth client ID>
   GOOGLE_CLIENT_SECRET=<Google Web OAuth client secret>
   GOOGLE_REDIRECT_URI=https://anyflip.rcat.ac.th/auth/google/callback
   ```

4. The current production ingress is **Cloudflare for SaaS O2O → Cloudflare Tunnel → `10.10.1.100:8094`**, not a direct Apache or loopback origin. Preserve the public Host `anyflip.rcat.ac.th` and have the trusted edge overwrite, rather than trust client-provided, `X-Forwarded-Proto: https`. Keep the backend bound to its existing LAN interface and maintain the hard-quota Compose overlay. The app requires matching callback host and HTTPS indication in this mode. Google Identity and OAuth servers are contacted over HTTPS.
5. Before deployment, verify both successful sign-in using a real `@rcat.ac.th` Workspace account and rejection of a Gmail/personal/outside-domain account. Verify mobile/tablet UX, logout, job isolation, and persistence of archived owner metadata. The existing server's quota-aware Compose overlays, volumes, mounts and `anyflip-quota.service` must be preserved.

**No credentials supplied to ChatGPT:** The owner must create the Google OAuth Client and configure its settings in the operator-owned environment. Do not send Google client secrets, OAuth codes, session cookies, or any legacy tokens in chat, GitHub or log files. CI uses synthetic signed tokens with locally generated RSA keys; it never uses production Google credentials.

**Port preservation:** The stock Compose defaults to `ANYFLIP_HOST_BIND_IP=127.0.0.1`; on the existing Ubuntu host explicitly set `ANYFLIP_HOST_BIND_IP=10.10.1.100` in the private `.env` *before* preflight/deploy. The read-only preflight blocks if Compose plans a different port or data mount.

**Production checklist:** See [`ACCESS_OPERATIONS.md`](ACCESS_OPERATIONS.md) and the read-only `scripts/preflight-google-cutover.sh` before rebuilding the existing container. Never use the stock Compose file alone on the customized server; doing so can change the LAN bind or discard the quota mount.

### Notes and limitations

- **Google SSO is the only interactive authentication provider.** The earlier local account/Admin/recovery modules were removed from the application in favor of Google's account lifecycle and recovery facilities. Old `.anyflip-accounts.json` and authentication audit files, if present on the host, are **not automatically deleted** or migrated; back up and handle them separately.
- The application session lives in server memory and is invalidated on restart or logout. When an organization revokes a user's Google Workspace account, an already-issued app session may remain usable until expiry; consider a shorter session duration or a directory integration if immediate revocation becomes a requirement.
- Existing token-authenticated jobs have no Google owner; they are not exposed to regular Google users, though old metadata remains within the original retention rules.
- The output remains an image-based PDF created from permitted source pages. Google login does not confer rights to download third-party copyrighted documents.
- Production setup/Google Cloud organization ownership, DNS/HTTPS, host cutover and acceptance are **not performed by repository code changes**.

Sources: [Google OAuth Web Server](https://developers.google.com/identity/protocols/oauth2/web-server) and [Google OpenID Connect validation](https://developers.google.com/identity/openid-connect/openid-connect).

## RBAC policy, persistence and API contract

**Issues:** [#69](https://github.com/yiwssx/anyflip-downloader/issues/69) parent, [#70](https://github.com/yiwssx/anyflip-downloader/issues/70) policy, [#71](https://github.com/yiwssx/anyflip-downloader/issues/71) persistence. This is the design/API contract; the original code-only baseline preceded the separate operator-reported SSO/RBAC acceptance recorded in [#68](https://github.com/yiwssx/anyflip-downloader/issues/68) and [#69](https://github.com/yiwssx/anyflip-downloader/issues/69). Consult the Issues for execution status; configuration changes and release approval remain operator-controlled.

### Identity and privilege boundaries

- Browser authentication remains **Google OIDC only**. Existing verifier checks RS256 JWKS, issuer, audience, subject, nonce, expiry, `hd=rcat.ac.th`, verified email and `@rcat.ac.th`. Authorization binds to the existing `g-<SHA256(canonical_issuer|sub)>` identity reference; email is display-only.
- `user` is the default for every newly verified Workspace identity. Neither the first sign-in nor an email claim can grant administrator access. `super_admin` is an application role, not a Google Workspace domain-admin role.
- Token mode stays available for pre-existing installations; its bearer token never inherits Google RBAC. Only the Google mode can enable RBAC, and only after operator-controlled initialization.
- RBAC is **opt-in**, `ANYFLIP_RBAC_ENABLED=1`. The default is disabled to preserve current running containers. Without an initialized, valid private store, enabled RBAC refuses startup rather than resetting privileges.
- Every protected request must recompute the caller's current role from the server registry, not the browser or an old session role. A role change therefore takes effect for existing Google sessions without logging out.

### Permission matrix (v1)

| Operation | user | admin | super_admin |
| --- | --- | --- | --- |
| Google SSO login / logout / own identity | yes | yes | yes |
| Create single/batch jobs | own | own | own |
| View job listing, status, archived history | own | own | own |
| Retry, cancel, download | own | own | own |
| Aggregate metrics and redacted cross-user job status | no | yes | yes |
| Cancel another user's active job | no | audited | audited |
| List verified users and role (minimal fields) | no | read-only | yes |
| Change application role | no | no | yes |
| Read privileged audit | no | no | yes |
| Download another user's PDF | **never** | **never** | **never** |
| Manage Workspace, DNS, Tunnel, Docker, secrets or host | never | never | never |

All privileged operations use dedicated `/api/admin/*` endpoints. Normal job routes stay owner-scoped even for super_admin. Cross-account status/retry/download on normal routes must return 404 to avoid ID enumeration. Unauthenticated APIs return 401; authenticated insufficient role returns 403; unknown roles fail closed.

**Implemented API contracts** (PRs #80, #84 and #85): `GET /api/admin/summary`; `GET /api/admin/jobs?limit=50&offset=0`; `POST /api/admin/jobs/{id}/cancel` with bounded reason category; `GET /api/admin/users`; `PUT /api/admin/users/{identityRef}/role` with validated role; `GET /api/admin/audit` with a bounded, redacted result. All mutations require same-origin protections and reliable audit before committing the privileged action.

### Store architecture and security

- Private `/data/jobs/.anyflip-rbac.json` in the **existing durable job volume**. No new volume, database, network service, reverse proxy, DNS setting, image-data migration or hard quota mount alteration.
- The store contains only versioned, bounded account metadata: irreversible identity reference, display email, role, disabled flag and last login. Never Google tokens, OAuth code, cookies or book URLs. JSON is validated for known roles, duplicate IDs and the existence of an active super_admin.
- Enforce private directory permissions (no group/other access) and regular `0600` store; reject symlinks and malformed records. Save using a same-directory temporary file, fsync, atomic rename and directory sync. The previous complete image is stored as a private `.bak` file. No silent recovery from a corrupt store.
- Updates are serialized with a mutex and tested for concurrency. The previous known good file is backed up on registration and role-store updates. Operator backups must remain off-volume and encrypted; `.bak` is only a convenient local rollback snapshot and may be in the same failure domain.
- Scope limitation: the current registry is intentionally in-process. **Do not run multiple writing Web replicas** until a cross-process transactional store/locking solution is introduced.

### Operator bootstrap (one-time, code-ready, NOT yet production)

1. Finish Google Workspace SSO rollout and verify a designated person's account via Google OIDC (issue #68). With RBAC disabled, the verified user opens `/auth/me` in their signed-in browser and obtains `identityRef`. Cross-check the returned institutional email and the intended Workspace account. Never use the displayed email itself as an RBAC key.
2. Ensure the existing job volume is backed up, persistent, and owned by the non-root app process. Confirm its directory is private (`0700`) before enabling RBAC; don't change mounts or delete volumes.
3. During an authorized maintenance window, execute the application binary **offline** with `-rbac-bootstrap-owner <verified_identityRef>` and `ANYFLIP_JOB_DIR=/data/jobs` against the existing mounted volume. This creates the first role store once and refuses overwrites. It is not available over HTTP.
4. Confirm the file is regular and `0600`, with exactly one expected super_admin. Only then set `ANYFLIP_RBAC_ENABLED=1` and restart the Web process using the host's existing Compose **plus quota overlay**. Avoid `down -v`. Newly authenticated, non-admin Workspace accounts remain `user`.
5. Recovery: restore a reviewed, operator-kept private backup with the app stopped, verify file ownership/mode and restart. Never rerun bootstrap over an existing store; do not expose a break-glass HTTP endpoint.

**Caution:** `identityRef` is evidence derived from a verified session, not an OAuth token. The offline bootstrap program validates its format and relies on the operator to authenticate the recipient out-of-band; never copy an arbitrary value from an untrusted user.

### Threat model and acceptance gates

- **IDOR:** cross-user PDF, archived history, batch, retry and cancellation cannot be retrieved through owner routes.
- **Privilege escalation:** no automatic first-user administrator, client-side role header, email alias promotion, self-promotion or last-super-admin demotion. No use of legacy service tokens in Google mode.
- **Request forgery and replay:** verify origin/fetch metadata on mutations, one-time Google state/nonce, canonical HTTPS host. The origin proxy must overwrite forwarding headers rather than pass client-supplied ones.
- **Store corruption / races:** missing, symlinked, world-readable, malformed or unknown-role record fails closed, with concurrency and restart tests.
- **Privacy:** privileged audit logs (RBAC-6) may include event type, actor/target identity reference and time, but must omit passwords, secrets, OAuth codes, source URLs and PDF content.
- **Release:** require Go build/vet/unit/race/security, Docker/Compose and desktop/mobile RBAC E2E, two real institutional accounts and negative Gmail checks, operator backup/restore drill, last-admin recovery, quota persistence, preserved `10.10.1.100:8094`, Cloudflare Tunnel and `www.rcat.ac.th`. None of these host checks can be proven by code review alone.

**Release gate:** #68 must be accepted before RBAC is turned on in production. No host deployment, `.env` mutation, quota migration or Google credential changes were performed by the RBAC repository implementation.
