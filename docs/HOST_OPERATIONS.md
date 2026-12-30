# Ubuntu host operations, quota and pinned Svelte release

Use the original quota-managed systemd service as the sole production start/stop authority. Preserve the existing project, exact immutable image, mount, Google configuration and RBAC store; no competing boot service, force-recreate, Docker engine restart or volume deletion. Host-only commands require separate operator authority.

Work status and accepted closure are governed by [GitHub Issues](https://github.com/yiwssx/anyflip-downloader/issues), not by this technical document. Historical evidence is not new authorization.

## Permanent quota-owner boot and configuration

Historical installer reference (18 November 2026). The subsequent exact boot recovery is tracked in Control #156; do not replay the installer or force a test reboot when the accepted runtime is already healthy. Future changes must use the appropriate current approved revision.

### Confirmed root cause (host evidence, 2026-11-18)

The production operator shared the exact `/etc/systemd/system/anyflip-quota.service`:

```ini
[Unit]
Description=AnyFlip Downloader (quota filesystem required)
Requires=docker.service
BindsTo=mnt-anyflip\x2dquota\x2dstage.mount
After=docker.service mnt-anyflip\x2dquota\x2dstage.mount
RequiresMountsFor=/mnt/anyflip-quota-stage

[Service]
Type=simple
WorkingDirectory=/opt/anyflip-downloader
ExecStartPre=/usr/local/sbin/anyflip-quota-ready
ExecStart=/usr/bin/docker compose -f compose.web.yaml -f compose.quota.yaml up --no-build --no-color anyflip-web
ExecStop=/usr/bin/docker compose -f compose.web.yaml -f compose.quota.yaml stop anyflip-web
Restart=on-failure
RestartSec=10s
TimeoutStopSec=70s

[Install]
WantedBy=multi-user.target
```

The runtime Docker image ID matched the previously approved Svelte image
`sha256:80056ad0eb1908fedd70eb5f86857b583dc2385a6e2e1f91e2d19f93bc9223d3`
(source `36b2539f1aaaf1eb0acb8fe04d800577a9a3a81d`), but the current
container did not set `ANYFLIP_WEB_UI=svelte` (nor `=legacy`).
The Go server defaults to legacy mode when the environment variable is
missing. Thus **the image is already correct**, but the operator-owned
quota-managed startup is missing the Svelte Compose overlay. Recreating
the service after reboot can select the old frontend despite the correct
image. This is a verified Host configuration issue, not a browser cache or
a GitHub source rollback.

The previous separate `rcat-anyflip-svelte-boot.service` tried
`docker compose up --force-recreate` during Docker container restoration,
resulting in a name conflict. It was disabled. Do **not** re-enable it to
solve this problem.

### Permanent design

Use the **existing** quota-owned systemd service as the only authority
that starts and stops production AnyFlip. Keep its
`ExecStartPre=/usr/local/sbin/anyflip-quota-ready`, hard quota mount
`BindsTo`, `After`, `RequiresMountsFor`, original `.env`, original
`compose.web.yaml` and host-private `compose.quota.yaml`.
A narrow, reversible drop-in changes only the Compose invocation and the
local Svelte image selection:

```text
/etc/systemd/system/anyflip-quota.service
└── anyflip-quota.service.d/90-svelte-pinned.conf
       Environment=RCAT_SVELTE_IMAGE=rcat-anyflip-svelte:boot-<sha>-<image>
       ExecStart= (reset original command)
       ExecStart=/usr/bin/docker compose --project-directory ... -p ...
         --env-file /opt/anyflip-downloader/.env
         -f /opt/anyflip-downloader/compose.web.yaml
         -f /opt/anyflip-downloader/compose.quota.yaml
         -f /etc/rcat-anyflip-svelte/compose.pinned.yaml
         up --no-build --no-color anyflip-web
       ExecStop= (reset original command)
       ExecStop=<matching Compose set> stop anyflip-web
```

The existing operator-approved
`/etc/rcat-anyflip-svelte/compose.pinned.yaml` sets:
`image: ${RCAT_SVELTE_IMAGE:?...}`,
`build: !reset null`, `restart: "no"`, and
`ANYFLIP_WEB_UI=svelte`. Docker Compose does **not** rebuild,
download, switch Google Workspace authentication, change ports, unmount
the quota filesystem, delete jobs or modify RBAC.

The drop-in is the **single source of truth for both boot and normal
service restart**. No additional reconciliation service, polling task or
forced-recreate step exists on the boot path.

### Installation: two explicit phases

Run the verified release on the authorized Ubuntu host.

**Phase A — configure only; no downtime**:

```bash
sudo git -C /opt/anyflip-downloader fetch --no-tags origin main
RELEASE_SHA=REPLACE_WITH_APPROVED_MERGE_SHA
RELEASE="/opt/anyflip-quota-svelte-$(date -u +%Y%m%dT%H%M%SZ)"
sudo git -C /opt/anyflip-downloader worktree add --detach "$RELEASE" "$RELEASE_SHA"

# Ensure previously unsafe boot-time re-creation is disabled; this
# does not stop the running application.
sudo systemctl disable --now rcat-anyflip-svelte-boot.service
sudo systemctl reset-failed rcat-anyflip-svelte-boot.service

sudo bash "$RELEASE/scripts/install-svelte-quota-startup.sh" /opt/anyflip-downloader
```

Expected `QUOTA_SVELTE_STARTUP=CONFIGURED`,
`QUOTA_SVELTE_COMPOSE=PASS`,
`DOCKER_CONTAINERS_CHANGED=no`,
`APPLY=OPERATOR_CONTROLLED_SINGLE_SERVICE_RESTART_PENDING`.

The installer fails closed if the quota mount is not ext4, the
existing unit is not precisely the operator-provided quota manager,
an unexpected drop-in exists, the Svelte image is missing, the active
Google auth/port/mount/project differs, or the separate boot guard is
enabled. It does not overwrite the original unit, secret files or
private Compose files.

**Phase B — one explicit controlled service restart, after all downloads
finish**:

```bash
sudo bash "$RELEASE/scripts/apply-svelte-quota-startup.sh" \
  /opt/anyflip-downloader --apply
```

Expected `QUOTA_SVELTE_APPLY=PASS`,
`SUI05_SVELTE_PRIMARY=PASS`,
`QUOTA_SVELTE_REBOOT_PROOF=PENDING_NORMAL_REBOOT`.

The existing quota service retains its normal behavior. Its own
`ExecStop` stops **only** `anyflip-web` (not PDF HUB/POS/Radio); the
same service restarts it with **base + quota + pinned Svelte**.
This is a single operator-authorized cutover; no automatic rollback or
concurrent Compose repair is attempted.

If phase B fails, **do not** repeatedly restart or delete container
names. Inspect `journalctl -u anyflip-quota.service -b` and
`docker ps -a` before an authorized manual rollback.

### Reversible change

The original quota unit and all host-owned files remain unchanged.
The new drop-in is
`/etc/systemd/system/anyflip-quota.service.d/90-svelte-pinned.conf`.
If rollback is explicitly authorized, first save that file in a
private root-owned evidence folder, then remove only this exact
verified drop-in, run `systemctl daemon-reload` and perform **one**
controlled `systemctl restart anyflip-quota.service`. This returns
the original base+quota command and therefore the legacy fallback UI.
This is an emergency rollback path, **not** recommended as the steady
state.

### Subsequent reboot and future releases

No immediate production reboot is necessary to validate this change:
the actual one-service systemd restart and Svelte HTTP/CSP/Google entry
smoke prove the selected release works via the same Compose command.
At the **next normally scheduled reboot**, verify
`systemctl is-active anyflip-quota.service`, current
`ANYFLIP_WEB_UI=svelte`, pinned image ID and health. Record boot
evidence; reboot persistence cannot be inferred from the installation alone.

For any future approved Svelte image update, explicitly re-pin the
image/source and update the managed drop-in through a reviewed
maintenance procedure. The installer deliberately refuses to overwrite
an existing drop-in with a different image to avoid silently
reverting or upgrading production.

**Separate server-wide incident:** `containerd.service` timed out
during the 2026-11-18 boot and Docker required several minutes to
recover. This Svelte startup correction does **not** fix or claim to fix
containerd startup timeouts affecting PDF HUB, POS or Radio. Handle that
issue separately after inspecting the exact initial containerd log,
slow restoration of old drill containers and systemd startup policy.
Do not increase global daemon timeouts or delete containers without
evidence.

## Controlled immutable Svelte image upgrade

Historical release example: the literal pre-policy image ID and source in the receipt are evidence, not the current production target. For a future release use only its approved exact digest.

### Entry conditions

The operator has already completed the **permanent source-of-truth repair** in PRs #140–#141 and shown real Host output:

```text
SVELTE_BOOT_SAFETY=PASS
SVELTE_BOOT_UNIT=disabled
QUOTA_SVELTE_COMPOSE=PASS
QUOTA_SVELTE_STARTUP=CONFIGURED
QUOTA_SVELTE_APPLY=PASS
SUI05_SVELTE_PRIMARY=PASS
PINNED_SOURCE=36b2539f1aaaf1eb0acb8fe04d800577a9a3a81d
QUOTA_SVELTE_REBOOT_PROOF=PENDING_NORMAL_REBOOT
```

Production is **already visibly Svelte**. At the original checkpoint, this optional release step replaces the pre-policy image with a binary built from PR #142 that cannot load or serve the retired HTML/JS/CSS frontend even if `ANYFLIP_WEB_UI` were unset.

Use the existing `anyflip-quota.service` as the **only owner of application stop/start**. Leave `rcat-anyflip-svelte-boot.service` **disabled** permanently. Do not run `scripts/deploy-svelte-ui.sh` while the quota unit owns the runtime: that older cutover script uses a separate Compose overlay and automatic force-recreate/rollback that can race the systemd quota owner.

### Phase 1 — prepare immutable new image without service interruption

Create one clean detached worktree at the **accepted main merge SHA** containing this procedure; do not reset the existing Host checkout or copy over its private `.env` and quota overlay.

```bash
sudo git -C /opt/anyflip-downloader fetch --no-tags origin main
RELEASE="/opt/anyflip-svelte-only-release-$(date -u +%Y%m%dT%H%M%SZ)"
SOURCE_SHA=REPLACE_WITH_THIS_PR_ACCEPTED_MERGE_SHA
sudo git -C /opt/anyflip-downloader worktree add --detach "$RELEASE" "$SOURCE_SHA"
sudo bash "$RELEASE/scripts/upgrade-svelte-only-image.sh" \
  /opt/anyflip-downloader --prepare
```

The script verifies the production container is currently healthy, with approved Google auth, correct source-pinned image, quota mount identity, LAN bind and disabled competing boot recovery; then builds the **new** Svelte-only Docker image from the approved source with `Dockerfile.svelte`. It checks OCI revision and the `th.ac.rcat.anyflip.frontend=svelte-only` label, pins a local immutable `rcat-anyflip-svelte:boot-<source>-<image>` tag and stores a private candidate receipt under `/etc/rcat-anyflip-svelte`.

Expected: `SVELTE_ONLY_PREPARE=PASS`, `DOCKER_CONTAINERS_CHANGED=no`. **No running container, systemd unit or persistent volume changes in Phase 1**. Source build outputs and image tag exist only locally on Host. GitHub CI proves code behavior, not Host build success.

### Phase 2 — one controlled cutover, only after all downloads finish

```bash
sudo bash "$RELEASE/scripts/upgrade-svelte-only-image.sh" \
  /opt/anyflip-downloader --apply --jobs-idle
```

The `--jobs-idle` flag is the operator's **explicit acknowledgment** that there are no active downloads; the script does not have Google user credentials to inspect private jobs.

The script checks the candidate tag/immutable ID/revision/frontend label and verifies effective merged Compose preserves Google auth, LAN port and jobs volume. It then:

1. Makes a private **root-only backup** of the exact old `active.env` and `90-svelte-pinned.conf`.
2. Updates only `BOOT_IMAGE_ID`, `BOOT_IMAGE_TAG`, `BOOT_SOURCE_SHA` in the pinned receipt, and the existing quota unit's `RCAT_SVELTE_IMAGE` drop-in environment.
3. Calls `systemctl daemon-reload` and performs **exactly one** `systemctl restart anyflip-quota.service`. That service handles the existing mounted-quota lifecycle; `docker compose up --no-build` detects the changed tagged image.
4. Checks actual container image identity, Docker health, `ANYFLIP_WEB_UI=svelte`, Google auth, exact prior mount and port, and HTTP/CSP/anonymous API denial using the accepted smoke checks.

Expected: `SVELTE_ONLY_UPGRADE=PASS`, `SVELTE_ONLY_PRODUCTION_BINARY=PASS`, new source SHA, and `REBOOT_PROOF=PENDING_NEXT_NORMAL_REBOOT`.

**No** docker engine restart, name-force-recreate, `docker compose down`, volume delete, use of alternative project or re-enabling the competing boot service. The previous image remains available, and its root-only configuration backup path is reported. If the cutover fails, stop; review `journalctl -u anyflip-quota.service -b` and `docker ps -a` before any explicit manual rollback. Never repeat cutover blindly while container names or running jobs may be in transition.

### Important exclusions

- Does **not** delete legacy frontend historical files in Git or erase history. Those remain for plain Go/CLI tests, while the production image excludes and refuses them.
- Does **not** establish successful reboot behavior until the next **normally scheduled** server reboot. The separate `containerd.service` timeout that delayed all RCAT Docker services on 2026-11-18 is unrelated and was a separate incident, not evidence of a frontend fix.
- Does **not** change PDF HUB, POS, Radio, production Tunnel/DNS, Google OAuth secrets, RBAC, or AnyFlip mount/volume.

## Host acceptance and disk quota contract

Historical evidence and host checks must be interpreted in the approved scope and against current runtime identity. Do not reopen older closure.

**Status: LAN storage infrastructure cutover closed by operator (2026-11-01); remaining physical release acceptance required.** GitHub CI cannot certify controlled ENOSPC behavior, authorized content, browser/device fidelity, public HTTPS or multi-user security. This runbook does not change the running server.

### Operator-confirmed LAN storage cutover — 2026-11-01

This is a **record of terminal evidence provided by the operator**, not a remote action by GitHub CI or an independent audit. The original Compose and volume were preserved for rollback while a host-local `compose.quota.yaml` and `anyflip-quota.service` were configured outside the repository.

| Item | Operator-reported evidence |
| --- | --- |
| Deployed source revision | `b5333b9` |
| Bounded storage | 6 GiB ext4 loopback image; inside container `/data/jobs` reported `/dev/loop0`, approx. **5.8 GiB** |
| Active named volume | `anyflip-downloader_anyflip_quota_jobs`; original `anyflip-downloader_anyflip_jobs` retained |
| Mount | `/mnt/anyflip-quota-stage`, ext4, UUID `57833a9b-e768-4755-ab7c-89cbe3f0b549`, mounted and active |
| Startup ordering | `anyflip-quota.service` enabled and active, mount `Requires`/`BindsTo`/`After` resolved; Docker restart policy `no` |
| LAN | `10.10.1.100:8094`, container healthy and HTTP 200; token-free `HOST_PREFLIGHT_PASS` |
| Cutover result | `QUOTA_CUTOVER_PASS`, backup retained; operator declared this scoped work closed |

**Scope of closure:** LAN data-path migration and size-bounded filesystem are complete. A container-visible filesystem size is not an actual fill-to-limit/ENOSPC behavior test; abrupt mount loss, controlled full host reboot proof, rollback rehearsal, authorized-book checks and public security acceptance are separate deferred milestones. Do not erase the legacy volume or backup automatically. Do not run bare `docker compose -f compose.web.yaml up` in place of the operator's quota-aware systemd workflow.

### 1. Inspect the existing deployment

The operator-confirmed LAN URL is http://10.10.1.100:8094 and the host has a customized compose.web.yaml, private .env and a persistent Docker named volume. The repository template instead binds 127.0.0.1:8094. **Never overwrite the host-local Compose, .env, port bindings or volume.** Do not run docker compose down -v. Do not enable public routing as part of acceptance.

From /opt/anyflip-downloader on the actual Ubuntu host:

    cd /opt/anyflip-downloader
    git status --short
    git rev-parse HEAD
    docker compose -f compose.web.yaml ps
    docker compose -f compose.web.yaml config --quiet

Protect host-local modifications and data before any update. Do not force-reset or overwrite the customized Compose.

### 2. Read-only host preflight (no token required)

Run from the deployment directory on the host:

    BASE_URL=http://10.10.1.100:8094 ALLOW_LAN_HTTP_READONLY=1 sh scripts/verify-host-readiness.sh

This explicit LAN HTTP exception sends **no authorization credential** and creates **no download job**. It checks Compose syntax, nonroot/read-only container, named volume, bind interface, HTTP health, missing-token denial and strict CSP. Expected final message:

    HOST_PREFLIGHT_PASS — read-only checks passed; release/production acceptance still OPEN

Use loopback when the host actually binds 127.0.0.1. Never pass a real token over plain LAN HTTP. The existing verify-web-deployment.sh intentionally refuses authenticated non-loopback HTTP.

This preflight neither enforces nor certifies an OS hard quota.

### 3. Identify and enforce actual disk hard quota

Read-only inspection commands. Host filesystem paths must remain private:

    container_id=$(docker compose -f compose.web.yaml ps -q anyflip-web)
    volume_name=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data/jobs"}}{{.Name}}{{end}}{{end}}' "$container_id")
    test -n "$volume_name" || exit 1
    docker volume inspect --format '{{.Mountpoint}}' "$volume_name"

Review the filesystem, mount options and quota support at the resulting path using findmnt -T and df -h as an administrator. The volume name, application-level 4 GiB soft ceiling, 512 MiB job budget and Docker memory limit are **not** OS disk-quota evidence.

Enforce a hard limit only on an operator-approved dedicated filesystem or filesystem/project quota after confirming platform support. If migration is required, use a verified backup, data-preserving migration and rollback. Never format a live filesystem, remount over a named volume, or fill a shared root filesystem to provoke ENOSPC.

Before checking off this gate, record the exact filesystem/quota configuration and a controlled enforcement test **on that host in an approved maintenance window** with data-integrity and rollback proof. Allow for staging bursts and reserved free space.

### 4. Docker crash and retention acceptance

CI tests the disposable runner's synthetic stale PDF staging cleanup after a forced SIGKILL, fresh-data preservation, restart, health and authorization. This is not a test of the real host.

On the target Ubuntu host, after backup and confirming no valuable job is running, use an operator-approved disposable job. Record a redacted job ID, size before/after, cleanup after the documented one-hour retention, restart recovery, failure codes and rollback. Avoid creating symlinks or large synthetic files in production. Do not delete or reset the named volume.

### 5. Authorized book and browser checks

- Process one *publisher-authorized complete book*; verify source and PDF page counts, first/middle/last pages, Thai legibility, image clarity, crop and orientation in **two independent PDF viewers**. Privately record counts and SHA-256, not access tokens, internal paths or copyrighted source pages in GitHub.
- Check desktop and mobile browsers: authentication, create, progress, cancel, failure, batch, retry, history after restart, PDF download and CSP console warnings. GitHub Chromium E2E uses mock API responses and does not replace these physical checks.
- Prefer SSH tunneling or a private HTTPS endpoint for authenticated access. A Bearer token sent over ordinary LAN HTTP is not encrypted.

### 6. Physical acceptance record

| Evidence | Status |
| --- | --- |
| Deployed commit SHA, container/Compose identity | Verified by operator: b5333b9, active quota named volume |
| Token-free read-only host preflight | Operator reported HOST_PREFLIGHT_PASS |
| Dedicated size-bounded ext4 filesystem | Operator verified 5.8 GiB /data/jobs; LAN cutover CLOSED |
| Controlled ENOSPC / full-disk behavior proof | Deferred, NOT VERIFIED |
| systemd/mount and container startup health | Operator verified active/healthy, HTTP 200 |
| Interruption during real conversion, low-space, retention, rollback drill | Deferred, NOT VERIFIED |
| Complete authorized book, page counts and two viewers | Pending |
| Desktop/mobile browser/token/CSP walkthrough | Pending |
| Operator signature, date and release decision | Pending |

**Public release decision at the 1 November 2026 checkpoint: NOT APPROVED.** Operator closure applies only to LAN storage infrastructure, not the remaining physical release acceptance. OCR, desktop packaging and tuning to host specs remain separate optional milestones.

## Retired boot and pre-quota-owner cutover methods

The separate reconciler raced Docker restoration; **do not re-enable it**. Earlier standalone `deploy-svelte-ui.sh`/force-recreate or UIH-only Compose deployment is not an approved current procedure. Preserve exact commands and recovery history only as evidence: [SUI_SVELTE_REBOOT_PERSISTENCE](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SUI_SVELTE_REBOOT_PERSISTENCE.md), [SUI_SVELTE_PRODUCTION_CUTOVER](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SUI_SVELTE_PRODUCTION_CUTOVER.md), [UIH_DEPLOY_OPERATOR](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/UIH_DEPLOY_OPERATOR.md). The current quota-owner path retains safe preflight, source verification, same image/mount/port, health, anonymous denial, legitimate login, user/Admin isolation, authorized jobs and physical-device checks and explicit rollback evidence. Historical acceptance closure resides in #93/#101/#130; these links are not fresh authorization.
