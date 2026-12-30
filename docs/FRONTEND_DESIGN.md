# Frontend design, trust boundaries and compatibility

The approved primary frontend is Svelte 5 + shadcn-svelte, built into Go. The legacy frontend survives only as a source/test compatibility surface: it is excluded from the production svelte_only binary. Server-side authorization, same-origin CSP, quota, and API contracts remain invariant.

Work status and accepted closure are governed by [GitHub Issues](https://github.com/yiwssx/anyflip-downloader/issues), not by this technical document. Historical evidence is not new authorization.

## Svelte-only production policy

The build-time fail-closed selection contract is durable. The dated observed IDs and release sequence below document the original migration; consult current issue evidence before any maintenance.



## Design system and responsive UI

The source-owned green/white/gold palette below supersedes original preview blue. Dated evidence and foundation-only status entries describe 16 November, not current open work.

**Owner-requested change** tracked only in [SUI issue #130](https://github.com/yiwssx/anyflip-downloader/issues/130). Existing UIH-001's no-framework decision remains the **current production reality**; this ADR supersedes it **for the new optional frontend implementation only**, after a separate release decision.

### Decision and why

Use Svelte 5, TypeScript, Vite, Tailwind CSS v4, `shadcn-svelte` (new-york configuration, Bits UI primitives) and Lucide Svelte. A static build can later be embedded in the existing Go service without adding a Node runtime in production. Do not use Next.js, React, external CDN scripts/styles, a second authentication service or a separate SPA hosting domain.

This is a deliberate application redesign, not an exercise in recoding the existing Vanilla JS/CSS. SUI-01 is an isolated, navigable, no-data preview and carries **no claim of feature parity**. Real job and Admin UI migrations require their own API contract evidence before replacement.

### Visual system

| Semantic | Light | Dark |
| --- | --- | --- |
| Page | #F5F5F7 (approx.) | #1C1C1E (approx.) |
| Raised/card | #FFFFFF | #2C2C2E (approx.) |
| Text | high-contrast neutral | high-contrast near-white |
| Primary action | accessible system-blue inspired | lighter system-blue inspired |
| Success / warning / error | semantic, not decorative | semantic, not decorative |
| Typography | system UI, Thai-capable fallback | same |
| Spacing | 4/8/12/16/24/32px | same |
| Touch hit areas | >=44x44 CSS px | same |
| Radius | 12–20px common components | same |

Color source of truth: `frontend/src/app.css` using OKLCH `--background`, `--primary`, `--ring`, `--card`, etc. Both themes must maintain readable contrast. The institutional crest and official source logo are not altered by theme styling.

### Application architecture / trust boundaries

- `frontend/`: optional build candidate (current SUI-01 prototype, **not connected** to real APIs).
- `web/`: existing production UI, unchanged in the foundation PR.
- Existing Go backend remains the sole authority for `@rcat.ac.th` Google OIDC identity, session cookies, `user/admin/super_admin`, job ownership, quota, audit, output PDF and anti-SSRF policies.
- Svelte view state may choose navigation or show/hide admin options, **never** grant authorization.
- Later build integration must explicitly preserve strict same-origin CSP, no inline script/style/eval, no runtime CDN, non-cacheable HTML where needed and hashed asset content-type/refresh behavior. Every new asset served by Go must be allowlisted and embedded.
- Keep token-mode compatibility only as required by existing Go code contracts; do not expose Google token or private session state to JavaScript.

### Screen IA and interaction conventions

1. Mobile: four-item bottom nav for Overview, Download, History, Appearance; safe-area padding.
2. Desktop: accessible **collapsible** sidebar navigation; compact main content with clear hierarchy and grouped tasks.
3. User journeys: review/submit URL, stage timeline, progress, cancel/retry/download, batch operations, scoped history, exact errors.
4. Administration: role-aware navigation, separated modules, paginated tables, role-change confirmations, conflict feedback; **no giant never-ending dashboard**.
5. Accessible semantics: keyboard, skip navigation, aria-live for async status, focus management, reduced motion and contrast testing on changed screens.

### Bounded engineering gates (without repeating unrelated acceptance)

| Gate | Evidence required | Current evidence (2026-11-16) |
| --- | --- | --- |
| Foundation code | Svelte preview, semantic tokens, source-owned Button/Card, shadcn-svelte registry config | Implemented on PR #131; no feature parity claim |
| Dependencies | reproducible lockfile, `npm ci`, `svelte-check` and Vite production build | `package-lock.json` committed; final exact-head CI pending |
| Frontend regression | Desktop/mobile screenshot and keyboard checks against preview | 6-width Chromium/axe/keyboard run #43807229740 PASS; screenshots inspected at 320/390/768/1440. Final exact-head CI pending |
| API parity / auth | API and Google/RBAC browser matrix for newly migrated views | Not in foundation scope |
| Deployment | Go embedding, strict CSP, same-origin cookies, backup and rollback | Not in foundation scope |
| Production | Owner-approved exact digest and host/device acceptance | Not authorized |

**Evidence rule:** A successful foundation PR alone does not establish a completed migration. A green preview build is not proof of end-to-end job, OAuth or RBAC parity. Do not reopen historical accepted UIH tasks simply because this new implementation exists.

### Reviewed preview evidence (synthetic only)

- [Chromium visual run](https://github.com/yiwssx/anyflip-downloader/actions/runs/43807229740) captured 18 screenshots (overview light/dark + download dark at six widths); preview checks found no horizontal overflow, browser exceptions or unauthorized `/api`/`/auth` calls.
- Manual screenshot sample at 320/390/768/1440 identified fixed-width sidebar and compressed metric cards; SUI-01 follow-up adds an explicit sidebar collapse toggle and switches to two-column metric cards on tablet.
- Browser checks are only synthetic. None certify real Safari/iOS touch behavior, actual Google Workspace authentication, RBAC, host CSP or downloadable PDFs.


### RCAT institutional brand correction — 2026-11-16

The previous iOS-system-blue preview palette was replaced in the actual Svelte application at the owner's direction. The **official agricultural-college brand is green, white and yellow/gold, with a bright default appearance**, while retaining the compact responsive iOS-inspired layout. The earlier color examples above are historical architecture decisions, **not** the current final theme.

| New semantic token | Bright theme | Intent |
| --- | --- | --- |
| `--background` | `#F3FAF1` | bright mint-white canvas |
| `--card` | `#FFFFFF` | clean white information surfaces |
| `--primary` | `#176B3C` | readable forest-green primary actions |
| `--foreground` | `#183E2B` | high-contrast dark-green typography |
| `--secondary` | `#E8F5E5` | gentle green secondary/selected states |
| `--accent` | `#FFF1B6` | warm pale-yellow active states |
| `--gold` | `#E6B90C` | gold accent, not a low-contrast text color |
| `--ring` | `#176B3C` | visible keyboard focus |

Dark mode remains available with forest-green surfaces and green/gold semantics; light mode is default. All colors originate in `frontend/src/app.css` so the User, Admin and preview interfaces use a consistent shadcn-svelte token foundation. The landing/overview hero uses `rcat-hero` instead of blue-specific arbitrary gradients. **Do not add low-contrast yellow text on white backgrounds or recolor the college insignia.**

#### Existing official icon restored (no generated artwork)

The exact RCAT AnyFlip artwork already existed in the Go web assets as `web/logo.svg` (512x512, embedded same-origin image) and `web/favicon.svg`. The Svelte migration had failed to reference it. Identical original files are now mirrored under `frontend/public/` solely so Vite Preview and live Go serve the same images. The Go-hosted Svelte application serves **`/logo.svg` and `/favicon.svg` on the trusted origin**; Vite also rewrites static HTML links to its production base (`/svelte/favicon.svg`), so Go now explicitly allowlists `/svelte/favicon.svg` and `/svelte/logo.svg` from its embedded immutable bundle. No CDN or writable host folder is involved. The system displays it on Google login, workspace sidebar, responsive header, and as the browser favicon. Mobile browser theme color also matches the updated palette.

Changed-surface regression: `frontend/tests/preview.mjs` checks identical source/public assets, loaded icon, favicon link and the light palette across six widths; `frontend/tests/go-embed.mjs` checks the real Go asset routes, MIME, load and token colors for both login modes. Existing authenticated user/Admin tests remain the authoritative acceptance for job and role behavior. The backend, OAuth, RBAC, quotas, Docker and production deployment were **not** modified by this branding change.

Release of the new branding still requires a new Svelte image build and the controlled SUI-05 host cutover; GitHub merge alone cannot replace a running container.

## Legacy compatibility architecture and regression contracts

These are dated UIH-era design decisions that govern compatibility tests, not current production frontend selection.

_Tracking: [Epic #93](https://github.com/yiwssx/anyflip-downloader/issues/93); [UIH-00 #94](https://github.com/yiwssx/anyflip-downloader/issues/94), [UIH-01 #95](https://github.com/yiwssx/anyflip-downloader/issues/95), [UIH-02 #96](https://github.com/yiwssx/anyflip-downloader/issues/96), [UIH-05 #99](https://github.com/yiwssx/anyflip-downloader/issues/99)._

### Architecture decision (ADR-UIH-001)
**Keep** Go-embedded same-origin Vanilla JS/CSS and the existing backend API. Do not add a frontend framework, remote assets or runtime CDN. Maintain both token mode (legacy) and Google Workspace cookie mode (production) using separate transport adapters but **one** workspace controller. Frontend role hints do not grant privileges; Go enforces RBAC and per-job ownership. Admin operations remain separate in `admin.js`.

```text
HTML: index.html OR google.html
  ├─ style.css        (canonical design tokens, legacy CSS cascade retained for review)
  ├─ workspace.js     (job state, progress, history, batch UI, cancellable polling)
  └─ app.js           (token adapter)
     OR google.js     (Google HttpOnly session adapter)
       └─ admin.js    (role-aware presentation ONLY; /api/admin/* checks in Go)
                       ↘ same-origin /api/jobs/* & /auth/* served by Go
```

`web.go` maps assets explicitly and sets strict CSP (`script-src 'self'`, `style-src 'self'`; no unsafe-inline/eval), no-store and other protective response headers. Google sessions use HttpOnly cookies and SameSite; the backend validates claims and authorization. The separate `/workspace.js` file is public JavaScript, not privileged API data.

### Baseline/contract inventory
| Surface | Transport / route | Trust and recovery |
| --- | --- | --- |
| Token entry | `index.html`, `app.js` | Legacy token in sessionStorage; checked by Go API; no RBAC |
| Google Workspace | `google.html`, `google.js` | verified `@rcat.ac.th` Google OIDC, HttpOnly session; 401/403 show sign-in |
| Shared workspace | `workspace.js` | `GET/POST /api/jobs`, batch, status, cancel, retry, own PDF |
| Admin | `admin.js`, `/api/admin/*` | `user/admin/super_admin`; role/owner enforced in Go, not via UI hiding |
| Static assets | `web.go` Go embed | same-origin CSP, explicit routes, no-store; no external CDN |

### UI state matrix
- **Jobs:** queued → preparing → downloading → converting → completed/failed/cancelled; archived jobs are history-only.
- **Download:** page count and `aria-valuenow` reflect progress; output is image-based PDF.
- **Recovery:** 429/5xx/network failure shows a message and bounded retry; 401/403 stops protected polling, and Google mode returns to sign-in.
- **Navigation:** overview, create, batch, history; Admin only for authorized roles. History filters are local to the returned owner-scoped list.
- **Layouts for verification:** 320, 390, 768, 1024, 1365, 1440 CSS px; table horizontal scrolling must stay contained.

### Security / quality baseline and release limitations
Existing tests include Go HTTP/CSP/auth/RBAC checks and mock-origin Playwright Chromium flows for both login modes and responsive widths. Some manual production/physical-device gates cannot be inferred from these tests: **HTTPS reverse-proxy headers, actual Workspace account sessions, two-account ownership/role checks, Android/iOS, keyboard/screen-reader acceptance, filesystem quota and recovery** all require collected host/device evidence at UIH-07. No host settings, OAuth credentials, Docker volumes, DNS, Tunnel or production data are altered by this refactor.

### Historical follow-ups at the original UIH review
1. CSS now has one canonical `:root`, but additional repeated legacy responsive rules remain pending **UIH-01** visual comparison and consolidation.
2. Accessibility automation, visual baselines and Firefox/WebKit were originally **UIH-03/06** work; do not claim WCAG 2.2 AA compliance from basic ARIA or Chromium checks alone.
3. Admin presentation separation, confirmation UX and cross-role browser coverage were originally **UIH-04**; backend RBAC enforcement must not change.
4. After code-only CI, **UIH-07** still requires separately authorized host/browser acceptance and rollback rehearsal.


### Implementation and verification addendum — UIH quality gates (2026-11-08)

- [PR #105](https://github.com/yiwssx/anyflip-downloader/pull/105) extracts canonical `web/tokens.css` and the Google-mode `web/admin-api.js` transport. Both authentication modes load `tokens.css` before `style.css`; Google mode loads `admin-api.js` before its Admin UI.
- A small Node policy check guards against accidental inline handlers/styles, asset load order changes, competing token roots, missing Go-embedded assets and weakening the source-level CSP. It supplements, not replaces, Go HTTP security tests.
- Chromium and Firefox CI collect **synthetic only** screenshots for named login/workspace/admin viewports (WebKit still runs functional/axe tests but screenshots are skipped because Playwright injects CSP-blocked inline styles) and upload them for seven days. Reviewers must inspect the actual artifacts; **this is evidence capture, not automatic golden-image regression**.
- Additional negative browser paths exercise Google session expiry during polling and Admin API role revocation. CI test credentials and email addresses are synthetic, never actual Workspace users.
- A successful automated axe audit only establishes the scope of the selected rules and pages, **not full WCAG 2.2 AA compliance**. Actual accessibility on screen readers, physical Android/iOS and HTTPS reverse-proxy and quota checks are separately gated by `docs/UIH_RELEASE_ACCEPTANCE.md` (UIH-07 #101).

### Extended authenticated accessibility and malformed-response regression
- The GitHub Browser E2E fixture now audits serious/critical WCAG 2.x/2.2 violations not only on anonymous login and token mode but also on authenticated Workspace and Super Admin UI (synthetic data).
- Malformed status payload injection verifies a visible error, automatic bounded recovery and preserved final job state without unhandled page errors.
- These automated checks are **not** a claim of full manual WCAG compliance, production security or live account acceptance; retain UIH-07 as a separate gate.


### UIH-05 — browser recovery matrix (code-only)
This changeset adds synthetic regression cases for transient HTTP 429 (bounded exponential backoff), legacy-token HTTP 401 (terminate polling, hide actions, allow correcting credentials), and rapid selection of another job while an old request is unresolved (AbortController + generation guard). Combined with the existing 503/malformed status/Google 401/Admin 403 tests, these exercise core resilience paths without live institution accounts or publisher content.
**Unverified host acceptance:** real Wi-Fi offline, reverse proxy timeouts, production OAuth expiry, quota pressure and physical touch/screen-reader checks stay behind UIH-07 #101.

### UIH-00 full responsive baseline — six target widths (synthetic CI)
The browser matrix now measures `320, 390, 768, 1024, 1365, 1440` CSS pixels for both token workspace and Google sign-in, with synthetic screenshots for Chromium/Firefox (WebKit remains a functional/axe gate without screenshots because Playwright screenshot injection conflicts with CSP). Actual RCAT phone/browser QA, visual reviewer approval and screen-reader signoff remain outside CI and are required for #95/#97/#100/#101. See severity, owner and mitigation in `docs/QUALITY_AND_SECURITY.md`.

Tracking: [UIH-01 #95](https://github.com/yiwssx/anyflip-downloader/issues/95), [Epic #93](https://github.com/yiwssx/anyflip-downloader/issues/93).

### Cascade order (preserves the previous concatenated stylesheet order)
| Order | Token Mode | Google Workspace Mode | Scope |
| --- | --- | --- | --- |
| 1 | `tokens.css` | `tokens.css` | Shared canonical colors, spacing, typography/focus tokens |
| 2 | `style.css` | `style.css` | Common site shell, forms, downloads, history, sign-in, original core responsive rules |
| 3 | — | `admin.css` | Admin-only UI and its original responsive rules; endpoint served only in Google mode |
| 4 | `readability.css` | `readability.css` | Shared typography, spacing and responsive readability refinements (existing cascade tail) |

**Behavior-preservation method:** this change moves contiguous unmodified CSS segments, preserving declaration order for each active page. Token mode does not load Admin styles because no Admin elements are served. No selectors, values, colors or official RCAT artwork changed. Go embeds all assets and serves them with the existing strict CSP and no-store policy.

#### Developer rules
- Add new shared colors/font/spacing tokens to `tokens.css` only; do not introduce competing `:root` declarations.
- Add base component rules to `style.css`, Admin-specific rules to `admin.css`, and global final readability adjustments to `readability.css`. Avoid introducing new fallback rules in more than one file.
- Maintain stylesheet order: `tokens.css → style.css → [admin.css] → readability.css`. `scripts/check-frontend-policy.mjs` and Go tests enforce this contract.
- Do not weaken CSP or use inline HTML styles/handlers. Admin CSS is **not** authorization; backend RBAC remains authoritative.
- CI Browser E2E covers desktop and mobile in Chromium, Firefox and WebKit. Screenshot artifacts are synthetic review evidence, not pixel-perfect golden tests.

#### Remaining UIH-01 debt
The existing core and final readability layer still have older overlapping responsive breakpoint rules, deliberately preserved to prevent unreviewed layout changes. The eventual clean-up requires a viewport-by-viewport visual comparison and operator acceptance. **This refactor is not an assertion that all CSS overrides have been removed or that physical/mobile UX acceptance passed.**

Tracking: [#98](https://github.com/yiwssx/anyflip-downloader/issues/98), Epic [#93](https://github.com/yiwssx/anyflip-downloader/issues/93)

### Separation of concerns
- `/admin-api.js`: small same-origin transport restricted to `/api/admin/*`. Returns successful JSON or throws errors with HTTP status; **not an authorization engine**.
- `/admin.js`: role-aware presentation, keyboard-friendly tables, confirmations, fetching state and focus return. On server 401/403 the privileged UI is hidden. Backend must still enforce each route and ownership.
- `/auth/me`: Google mode's server-verified current principal. `admin.js` checks it only for presentation and navigation; **never** for granting authority.
- `web.go`: explicit same-origin, embedded `admin-api.js` route only in Google mode; assets are public, privileged data endpoints are not.

### Contract and restrictions
- Keep `user/admin/super_admin` matrix unchanged. Only Super Admin can mutate roles or see privileged audit. Administrators never download another user's PDF by role alone.
- No remote frontend dependencies, inline scripts, localStorage credentials or relaxation of Content-Security-Policy.
- Preserve existing admin HTML IDs and API paths during extraction.
- Code-only architecture changes are **not** a production role, server, or Google Workspace rollout.

### Acceptance evidence
CI includes Go CSP/embedded assets + RBAC tests and token/Google browser E2E for responsive Admin flows. Manual focus/screen-reader/device and physical HTTPS checks remain required under #97/#101.

## Historical build transition

Original opt-in build integration is retained in [SUI_SVELTE_BUILD_INTEGRATION](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SUI_SVELTE_BUILD_INTEGRATION.md). Reproducible build and same-origin Go embedding, strict CSP, hashed asset allowlisting and mode-specific parity remain requirements; the prior default-legacy decision is superseded by the svelte_only policy above.
