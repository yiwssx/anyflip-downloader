# Security administration and quality assurance

Security policies, source checks and physical acceptance are different evidence classes. Never weaken CSP, RBAC, publisher restrictions, host quota or GitHub gates to pass a check.

Work status and accepted closure are governed by [GitHub Issues](https://github.com/yiwssx/anyflip-downloader/issues), not by this technical document. Historical evidence is not new authorization.

## GitHub security administration

This covers **GitHub repository settings only**. It neither deploys the project nor
changes the real Ubuntu server, quota store, Google OAuth, Cloudflare Tunnel or DNS.

### Access boundary

The connected GitHub app can read and write repository code, issues, and PRs, but
cannot administer several GitHub Settings endpoints. The operator's GitHub CLI
session, authenticated with repository Admin permissions, must apply those
settings. A successful Pull Request does **not** activate the GitHub settings.

This repository is intentionally hard-coded as `yiwssx/anyflip-downloader` in
`scripts/gh-security-hardening.sh`. The script fails closed if the repository,
branch, visibility or Admin rights are not what is expected.

### Operator-only commands

From a trusted local clone on the `main` branch, after merging the PR:

```bash
gh auth status
git pull --ff-only origin main
bash scripts/gh-security-hardening.sh audit
bash scripts/gh-security-hardening.sh apply
bash scripts/gh-security-hardening.sh audit
```

The `audit` mode (default) is read-only. `apply` requests only protective
repository-side settings:

- Default GitHub Actions workflow token `read` and disallow workflow bot PR approvals.
- Dependabot alerts and automated security-fix PRs.
- Private vulnerability reporting.
- Secret scanning and push protection, only when the current settings can be
  read. It does not turn off an existing security feature.
- CodeQL default setup, **only if** the current state is `not-configured`;
  it never overwrites an existing configured CodeQL setup. Initial scans can
  take time or report findings that need triage.

Security API failures are reported; they must **not** be counted as success.
The script never removes collaborators, invitations, webhooks, Apps or Environments.

### Human administrative review

`audit` includes collaborator permissions, invitations, webhooks (without
URLs/secrets), environment names and feature statuses when the account can
read them. Inspect the full Settings pages for:

1. Unexpected human users, inherited/team privileges, invitations, installed
   GitHub Apps and webhooks; revoke stale access only after confirming use.
2. Administrator MFA/passkeys and recovery readiness.
3. Whether `CodeQL default setup` completed a successful scan; assess and
   remediate relevant findings. Keep the existing Go `govulncheck` CI.
4. Whether Secret Scanning and Push Protection are enabled and alerts reviewed.
5. Old commits for historical exposure: invalidate any actually leaked tokens
   at their providers. Never post secret values in public issues.
6. Any GitHub Environments with deployment credentials or unreviewed jobs.
7. Dependency alerts/security fixes; test each PR. Do not enable unattended
   production deployments or blind auto-merges.

The repository's `main-branch-policy` ruleset is already active, with PRs,
strict `build` and `Docker Compose smoke test`, no force pushes/deletion,
linear history, and zero bypass actors. Do not weaken these rules to complete
the administrative closeout.

### Evidence and closure

Keep sensitive audit output on the operator's machine. Report only nonsecret
settings states (for example enabled/disabled, checks' result, whether extra
access was found) to [Issue #91](https://github.com/yiwssx/anyflip-downloader/issues/91).
Only close it after GitHub-side controls have been **independently verified**;
a script or PR existing on main is not sufficient evidence.

As a minimum, verify:
- Actions token read, PR approval false.
- Dependabot alerts/security updates enabled.
- Secret scanning/push protection enabled (or an explicit unsupported-status
  justification), private vulnerability reporting enabled.
- CodeQL default setup configured and its initial run passed, or a documented
  incompatibility.
- Human / App access, invitations, webhooks and environments reviewed.

## Frontend trust-boundary risks and acceptance criteria

Tracking: [Epic #93](https://github.com/yiwssx/anyflip-downloader/issues/93), [UIH-00 #94](https://github.com/yiwssx/anyflip-downloader/issues/94). Code and synthetic CI are **not** live-host verification.

| Risk and evidence | Severity | Remediation owner and disposition |
| --- | --- | --- |
| Owner-scoped DOM/form/history can survive Google logout; delayed job response can reopen prior job (`web/workspace.js`) | High, confidentiality | Frontend owner: reset on logout and reject responses from a previous generation; browser CI test. Backend owner continues enforcing real job ownership. |
| Client-side Admin can be mistaken for authorization authority (`web/admin-api.js`, Go RBAC) | High, authorization | Backend/security owner: role and job ownership checked in Go. Frontend treats 401/403 as authoritative; negative API and browser tests. |
| Slow/failed/offline responses, 429/503, malformed stages, stale jobs (`web/workspace.js`) | Medium–High, reliability | Frontend owner: AbortController, single-flight polling, bounded backoff and generation checks. QA owner: synthetic browser fault injection. Actual Wi-Fi/offline under #101. |
| Legacy CSS cascades and responsive drift (`web/style.css`, `web/tokens.css`) | Medium, UX | Design-system/QA owner: canonical tokens and layered CSS; review screenshot diffs and touch targets. Visual approval recorded separately in #95/#100. |
| Playwright WebKit screenshots inject CSP-blocked styles | Medium, QA tooling | Browser QA owner: WebKit functional/axe tests remain mandatory, screenshot capture limited to Chromium/Firefox until compatible. Do not relax CSP. |
| Automated axe and synthetic keyboard checks alone cannot certify WCAG 2.2 AA | Medium, accessibility | Accessibility owner: screen reader and physical phone/keyboard checks #97/#101. |
| Host-local `compose.web.yaml` edits block `git pull`; replacing overlay could lose filesystem hard quota | Critical, operations | RCAT host operator: review/stash host override, preserve `.env`, `compose.quota.yaml` and service; run preflight before deploy. See `docs/HOST_OPERATIONS.md`. |
| Actual Google SSO, TLS/cookies, RBAC two-account isolation, quota-under-load and rollback rehearsal were unverified at the 8 November UIH checkpoint | Critical, release blocker | RCAT host operator: controlled acceptance and signed release gate #101. **No code merge can close this gate.** |

### Architecture / baseline references

- `docs/FRONTEND_DESIGN.md` records mode-specific routes, trust boundaries, state and responsive matrix, ADR and CI scope.
- [PR #102](https://github.com/yiwssx/anyflip-downloader/pull/102) through [PR #109](https://github.com/yiwssx/anyflip-downloader/pull/109) contain corresponding frontend, admin, accessibility, reliability and CSS changes.
- Source gates: `go test ./...`, `go test -race ./...`, `go vet ./...`, `node scripts/check-frontend-policy.mjs`.
- UI E2E in `.github/workflows/browser-e2e.yml` covers Chromium/Firefox/WebKit, token + Google, Admin role cases, WCAG automated subset and responsive testing.
- Live host evidence and approvals remain in `docs/UIH_RELEASE_ACCEPTANCE.md` and UIH-07 #101.
