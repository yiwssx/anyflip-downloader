# AnyFlip Downloader — release acceptance checklist

**No public release is approved by this checklist or by GitHub Actions alone.**

This is a reusable technical release procedure, not an execution-status tracker.
Apply gates only to a separately authorized candidate; record actual results,
exceptions and scope in the relevant [GitHub Issue](https://github.com/yiwssx/anyflip-downloader/issues). Dated evidence below does not imply current release readiness or request a repeated deployment.

Release-candidate workflow is explicitly manual and uploads nonpublic CI artifacts. It never creates a Git tag, GitHub Release, deployment, DNS record or public-facing endpoint.

## Automated gates

- [ ] GitHub `build` jobs pass on the exact candidate commit: build, vet, unit/race tests and Docker Compose boot/restart/API smoke
- [ ] Module checksums validate with `go mod verify`
- [ ] Reachability-aware Go vulnerability scan (`govulncheck`) passes; review any scan findings before approval
- [ ] Manual `Release candidate` run passes with an explicit `vX.Y.Z` or `vX.Y.Z-rc.N` identifier
- [ ] Download candidate archive from Actions and verify `SHA256SUMS` for all four target binaries
- [ ] Verify the GitHub-signed SLSA build provenance for each binary against `yiwssx/anyflip-downloader`, the trusted `.github/workflows/release.yml`, exact source SHA, and `refs/heads/main`; checksum text alone is not source provenance

- [ ] CI-only crash-orphan stage test passes after synthetic SIGKILL, and host-preflight shell syntax/read-only runner checks pass; no host proof is implied


## Attested candidate (manual pilot, no public release or host deployment)

The approved pilot reuses the existing **manual** `Release candidate` workflow. It is **not** run on pull requests, does not publish a tag, GitHub Release, GHCR image or deploy an application, and requires `main` for the candidate job. The job builds the four existing CLI components and uses `actions/attest@v4` (SHA-pinned) to issue signed SLSA provenance for the actual bytes. It then verifies all four file hashes from `SHA256SUMS` and each GitHub attestation before publishing a short-retention, unapproved Actions candidate artifact. The job has `contents:read`, `id-token:write`, `attestations:write`, **not** `packages:write` or `contents:write`; an untrusted PR never receives those candidate-job permissions.

The source identity and artifact digest are verified in the candidate job using `gh attestation verify` and the exact `GITHUB_SHA`; a distinct consumer must verify **downloaded bytes** again before using them. For an approved candidate downloaded from Actions, invoke (for each file):

```bash
sha256sum -c SHA256SUMS
gh attestation verify ./anyflip-downloader_vX.Y.Z_linux_amd64 \
  --repo yiwssx/anyflip-downloader \
  --signer-workflow yiwssx/anyflip-downloader/.github/workflows/release.yml \
  --source-ref refs/heads/main \
  --source-digest YOUR_VERIFIED_COMMIT_SHA
```

The candidate archive itself is a transport wrapper; its ZIP hash is not the SHA-256 digest of a packaged binary. A successfully attested **CLI release candidate** is not a signed OCI Web GUI release, an approved Staging deploy, an operator health check, or proof of backup/rollback. Its existence cannot clear RCAT Deployment Control HDA-06 for other apps, HDA-04 staging/host gates or AnyFlip Production acceptance. This workflow must be explicitly dispatched from `main` for a specific candidate version; merging source changes alone does not generate a candidate artifact.

## Reuse signed CLI binary for isolated Web staging (source path only)

The signed `linux-amd64` candidate from [Run #42749720972](https://github.com/yiwssx/anyflip-downloader/actions/runs/42749720972) **also contains the Web GUI**: the same Go program accepts `-web`, and `web.go` embeds all Web assets. This avoids a new Go compilation or artifact-publishing workflow merely to prove Web Mode. A disposable, isolated offline smoke of the **actual downloaded binary** at source `bc72fe9c959ca91c61557b41712ce0ed5b9e1c79` returned HTTP 200 for `/healthz` and `/`, and HTTP 401 for an unauthenticated API request. No RCAT Host was accessed.

For a future **separately authorized Staging executor**, `scripts/prepare-signed-web-staging.sh` accepts only an `anyflip-downloader_v*_linux_amd64` file, a 40-hex source commit and `sha256:<64hex>` file hash. It verifies the actual binary bytes **and** the GitHub signature for this repository, the trusted `.github/workflows/release.yml`, `main`, and that exact commit with `gh attestation verify`; the candidate is first copied into a private temporary context, and the copied bytes are checked before use; failure cleans the context. Successful verification leaves that isolated context and an audit pair for a separately authorized staging executor. It does **not** build or start Docker or read host credentials. `deploy/staging/Dockerfile.signed-web` provides the same Alpine non-root runtime, CA certificates and Web entrypoint as the existing application Dockerfile, but copies only the already-verified executable rather than rebuilding Go source.

The reviewed pilot binary hash is `sha256:dc7378bcb7fbccda147c139d2f0b9f1dfcd6f03f2d5bfa64722e63f493735183` for the above source SHA. These are **historical pinned evidence**, not an instruction to redeploy old code to Production; newer source needs new release evidence.

This is a **preparation recipe, not a signed OCI image**. The Alpine runtime base and built staging image still require their own reviewed immutable identity, an isolated authorized staging service/port/volume, backup/restore policy, rollback plan and post-deploy check before HDA-04 can accept a real deployment. The running Host may have operator-owned Compose/quota overlays, secrets and volumes: never overwrite them or run `docker compose down -v`. No Production, Cloudflare or DNS change is authorized by this source delivery. Maintain the existing main-only manual Release Candidate workflow; do not create a second publisher or an always-on deploy trigger.

## RCAT IOT isolated loopback Staging — host activation pending

**Owner decision (10 November 2026):** use the existing RCAT IOT Host `10.10.1.100` for a separate Staging instance only. No change to Production, Cloudflare, DNS, Google Workspace, quota service, or existing `compose.web.yaml` / `compose.quota.yaml` is allowed.

The operator-owned activation is `deploy/staging/isolated-anyflip.sh` and its dedicated `deploy/staging/compose.yaml`. It refuses any host not owning `10.10.1.100`, any preexisting Staging container/volume/network, a busy Staging port or an unrecognised local image. Its first activation generates a **new private token** under root-owned `/etc/rcat-staging/anyflip.env` (0600; containing no Production credentials). It uses only:

- Docker Compose project: `rcat-anyflip-staging`, with its own dedicated bridge network; external ingress is restricted to host loopback, while outbound networking is **permitted** (unlike the previously broken internal-only bridge)
- Host bind: `127.0.0.1:18094` exclusively; no external ingress/DNS
- Docker volume: `rcat-anyflip-staging-jobs`, never Production `anyflip-downloader_anyflip_quota_jobs`
- Signed Go binary repackaged as a **local-only** staging image, built with the reviewed non-root runtime Dockerfile and source revision label
- Synthetic health/unauthenticated API probes only: 200 for `/healthz`, 401 for protected job API; no real book data
- Fail-closed: stop **only** its own staging service if smoke fails, retain staging data volume, never use `down -v`.

**First-activation network compatibility (10 November 2026):** on Ubuntu 26.04 / newer Docker, using an `internal: true` network with a published `127.0.0.1:18094` port may leave the container running but make the host health probe unreachable. The first real activation on RCAT IOT **failed health and safely stopped only Staging**; its signed image, staging volume and independent token were retained. The repaired Compose uses a separate standard Docker bridge and still binds *only* to host loopback. Because the bridge permits **outbound** network access, treat it as a change of staging network policy; **do not** expose the staging port on `0.0.0.0` or point a public reverse proxy at it. No Production network is changed.

For this exact previously failed pilot, the operator can update only the isolated source checkout then invoke `sudo sh deploy/staging/isolated-anyflip.sh retry rcat-anyflip-staging:sha-bc72fe9c959ca91c61557b41712ce0ed5b9e1c79`. The `retry` action requires the original single **stopped** staging container, exactly matching pinned image, dedicated Compose-owned network and volume, and root-owned secret. It recreates only the stage container/network via `docker compose down` **without `--volumes`**, preserves `rcat-anyflip-staging-jobs` and `/etc/rcat-staging/anyflip.env`, and then applies the same stage health and unauthenticated API checks. This is not a generalized Production redeploy or data migration. If those exact conditions are missing, it refuses and the operator should inspect that difference rather than reset or delete anything.

The staged image is **not created or signed by these source files alone**. A *separately authorized Host executor/operator* must use the signed binary from [Run #42749720972](https://github.com/yiwssx/anyflip-downloader/actions/runs/42749720972) (source SHA `bc72fe9c959ca91c61557b41712ce0ed5b9e1c79` and Linux AMD64 binary SHA-256 `dc7378bcb7fbccda147c139d2f0b9f1dfcd6f03f2d5bfa64722e63f493735183`), run `scripts/prepare-signed-web-staging.sh` to independently verify *those same bytes*, and build the local tag `rcat-anyflip-staging:sha-bc72fe9c959ca91c61557b41712ce0ed5b9e1c79` using `deploy/staging/Dockerfile.signed-web` with `--build-arg SOURCE_COMMIT=bc72fe9c959ca91c61557b41712ce0ed5b9e1c79`. The image's revision label is a local safety check, **not** a cryptographic signature of the complete OCI runtime. Record the exact local image ID before running `isolated-anyflip.sh activate <pinned-tag>` on the Host. `status` is read-only; `stop <pinned-tag>` stops the staging container without deleting volumes.

**Operational gate:** Source delivery and CI alone do not install this stack on the RCAT IOT server. The current ChatGPT GitHub connection has no privileged Host terminal; it must not use the Read-only Diagnostics Agent to run deployment commands. A separate authorized executor identity, host preflight, saved rollback image and live staging/restore proof are still needed for HDA-04. Once the staging pilot is accepted, further deployment authorization must bind to real signed artifact bytes and a fresh approval, not an Issue-supplied tag or unsiged image label. Previous Read-only Diagnostics and existing Production acceptance are not repeated.

## Restricted Staging Hook — explicit local bootstrap (not yet ChatGPT execution)

The owner approved a **separate restricted Staging executor** on RCAT IOT `10.10.1.100`. This phase provides the **host-side root-owned fixed hook**, not a network listener, GitHub request consumer or authorization bypass. The existing Read-only Ops Agent and its GitHub App credentials are unchanged.

The one-time operator bootstrap installs a root-owned `/usr/local/libexec/rcat-staging/anyflip-downloader-stage` plus a reviewed root-owned Compose copy. It also creates a distinct non-login `rcat-stage-exec` OS identity with **no** Docker or sudo group, and a root-only `/etc/rcat-staging/anyflip-approved-image` pin to the **already running, previously signed and approved** AnyFlip staging image. It first requires the existing stage health=200 and unauthenticated API=401, exactly `127.0.0.1:18094`, the existing dedicated project/volume and the expected source SHA. Nothing is pulled, rebuilt, restarted, deployed, deleted or granted a sudo rule during installation.

From the host operator's **already accepted isolated source checkout** after the GitHub PR is merged, use a reviewed exact main commit:

```bash
SRC="$HOME/rcat-anyflip-staging-source"
git -C "$SRC" pull --ff-only origin main
sudo bash "$SRC/scripts/install-restricted-staging-hook.sh" \
  --approve-restricted-staging-hook "$SRC" EXACT_MERGED_MAIN_COMMIT_SHA
```

The expected result is `RESTRICTED_STAGE_HOOK_INSTALLED`. If any precondition fails, do not reset the existing volume or change the Production Compose. This bootstrap is intentionally **one-time and no-clobber**. It does not alter `/opt/anyflip-downloader`, Production, live Staging Container, `/etc/rcat-ops`, DNS, Cloudflare or existing GitHub App credentials.

The fixed hook accepts **only** `deploy <40hex source SHA> sha256:<local Docker image ID>`, and only when both exactly match its root-managed image lock. It refuses an unknown host, different image, additional staging containers or unsafe permission/port/volume conditions; when already healthy, it **does not restart**. It cannot upgrade to an unreviewed version or perform rollback. The hook is not exposed through sudoers or a service, and the dedicated user cannot invoke privileged Docker operations. `run_fixed_staging_hook` in RCAT Deployment Control remains nonexecuting unless invoked by a **separately authorized** trusted caller after independent GitHub approval, signed artifact verification, replay consumption, stage recovery and access review.

**Not yet installed via this ChatGPT session.** No SSH/Host command capability is connected. After operator install, record one redacted `RESTRICTED_STAGE_HOOK_INSTALLED` result; do not repeat CI, source attestation or the previously accepted Staging startup check. Subsequent privileged ChatGPT-triggered deploy/rollback requires a distinct GitHub executor credential, an authenticated short-lived owner approval, a securely bound real artifact/image release and a tested rollback. Never grant the diagnostics service account a Docker socket, general sudo, an arbitrary command interface or access to Production.

## Physical acceptance and operator authorization

- [ ] Publisher-authorized real-book complete PDF page-count/quality, crop, Thai legibility and mixed-orientation checks on at least two PDF viewers
- [ ] Physical browser QA on desktop and mobile, including start, cancel, failure and download flows
- Historical evidence, not a per-candidate checkbox: the operator confirmed the LAN migration into a separate size-bounded ext4 filesystem: active Docker named volume reported **5.8 GiB** at `/data/jobs`, matching the 6 GiB loopback image; systemd mount dependency, container health and HTTP 200 were observed. **Scoped LAN infrastructure task closed 2026-11-01.** See [host acceptance guide](HOST_ACCEPTANCE.md).
- [ ] Controlled ENOSPC/low-space, simultaneous downloads, real interruption/retention, mount-loss fail-closed behavior, and recovery/rollback drill remain **unverified release gates**. This checkbox is not satisfied by `df` capacity or healthy startup alone.
- [ ] Run token-free `scripts/verify-host-readiness.sh` from the actual Ubuntu deployment directory; inspect logs privately for redaction. Optional `scripts/verify-web-deployment.sh` authenticated probes require loopback/HTTPS, never plain LAN HTTP.
- [ ] Review LAN port `10.10.1.100:8094` and token handling. Do not enable public access without an independently reviewed HTTPS proxy, access control, trusted-client rate limiting, firewall and monitoring
- [ ] Obtain explicit operator approval to publish a specific version and record approval date, commit SHA, CI run IDs and redacted acceptance evidence

## Rollback

1. Preserve the existing private `.env` and the job volume before changing binaries or Compose.
2. Record the deployed Git commit and container digest (if applicable).
3. Build/deploy a previously accepted commit and rerun health, auth and file checks; do not execute `docker compose down -v`.
4. Check for new/old binary state incompatibility; never assume in-memory Web jobs survive restart.

See [P1 verification](P1_VERIFICATION.md), [deployment runbook](WEB_DEPLOYMENT.md) and [GitHub Issues](https://github.com/yiwssx/anyflip-downloader/issues) for authorized release scope and live status. Historical closeout evidence is preserved in [the retired development ledger](https://github.com/yiwssx/anyflip-downloader/blob/8a9855ac3513fa8d122b35e3171be86ab2c441ef/docs/DEVELOPMENT_TRACKER.md).

## Manual signed Staging Docker archive — source-only release path (11 Nov 2026)

The existing `.github/workflows/release.yml` **remains manual and main-only**. When the owner intentionally dispatches a NEW candidate, its existing four signed Go binaries are verified first, then the already-reviewed Staging Dockerfile packages the signed Linux AMD64 executable into a **Docker image archive**. The workflow records the archive SHA-256 and Docker image ID, signs the actual `.docker.tar` bytes via the existing GitHub attestation mechanism, independently verifies the signature/source SHA before uploading to the **same 14-day Actions candidate artifact**. No GHCR, GitHub Release, tag, package-write token, Production action, host deployment or automatic runner is added.

This change is **source readiness only**: it does NOT retroactively sign the previously deployed local-only AnyFlip Staging image, and it does not prove a second candidate exists. The old signed executable evidence and existing Stage resume/health acceptance remain unchanged.

To independently validate a **downloaded** candidate without Docker or privileged Host access, the operator supplies the exact reviewed source SHA, downloaded archive SHA-256 and expected image ID from the candidate receipt:

```bash
python3 scripts/verify-attested-staging-archive.py \
  anyflip-web_vX.Y.Z_linux_amd64.docker.tar \
  EXACT_40_HEX_MAIN_SHA \
  sha256:REVIEWED_ARCHIVE_SHA256 \
  sha256:REVIEWED_DOCKER_IMAGE_ID
```

This verifier freezes the input bytes before checking them; requires a GitHub attestation for the **same archive** from the trusted `main` manual release workflow and exact source commit, validates Docker `manifest.json`, the config's content-addressed image ID, platform `linux/amd64`, exact staged tag and source label. It outputs only sanitized identity details; does not call Docker or modify any container. Companion `.image-id`/`.sha256` files are **metadata to cross-check, not signatures**.

**Version-to-version deployment and rollback are NOT enabled by this evidence alone.** The minimal subsequent gate is TWO independently attested, byte-verified Staging image archives at distinct reviewed source commits, both available and pinned on the isolated Host. Before any switch, obtain owner approval, a verified untouched rollback image, a protected backup/snapshot of the **dedicated** Staging jobs volume and a completed restore proof, enforce no active job/data-migration incompatibility, and define a deterministic failure rollback + health 200/unauthenticated API 401. Never reuse a previous GitHub release approval, never repoint the existing v1 `resume` Executor to a new image by altering its root lock, never delete volume or affect Production. A versioned operation requires its own reviewed fixed-hook and separate approval protocol before any execution.

Keep the Stage timer disabled, the current image lock unchanged, and HDA-04/HDA-06 scoped acceptance open until independently observable new artifacts and a successful authorized cross-version transaction exist.


## Svelte-only Staging candidate compatibility (30 Nov 2026; source proposal)

A newly approved release candidate must match the current Svelte-only Web runtime rather than reuse the plain CLI binary's embedded legacy UI. The existing main-only, manual candidate workflow retains the four signed CLI outputs; it builds the separate `dist/staging/*.docker.tar` from the exact commit's tracked `Dockerfile.svelte` (the same compile-time `svelte_only` build). Before signing, a disposable CI-only token-mode instance verifies loopback health, functional token UI, served Svelte assets, authenticated empty job list and anonymous 401. No real token, host volume or deployment is used. The same exact archive bytes are attested and verified against the repository, workflow, branch and source SHA; the independent archive audit additionally requires the signed OCI source and `svelte-only` frontend labels:

```bash
python3 scripts/verify-attested-staging-archive.py ARCHIVE SOURCE_SHA sha256:ARCHIVE_BYTES sha256:IMAGE_ID --require-svelte-only
```

The historical verifier invocation and fixed A/B evidence remain valid within their historical scope, not proof of Svelte. The new strict label check supplements byte integrity and signature verification; it is not on its own a live build/host attestation. No new workflow, public release, registry push, permission, dispatch or isolated Stage switch is authorized by these source changes. A new immutable admission/rollback transaction still requires independent owner approval, protected baseline evidence, a compatible reusable Stage executor and a real candidate.


### Reusable signed Stage rotation input gate (source-only)

For a future protected executor, the separate `rcat.anyflip.stage.rotation_inputs` declaration retains the version-pair shape and exact before/after archive identities. Its canonical SHA-256 is domain-separated from the old A/B pair by the kind; it must be supplied independently of the candidate input. On Linux with procfs, in a private canonical directory (0700, caller-owned) with manifest and both signed archives (0600 regular files, no links), the read-only gate verifies through the opened directory identity, not a replaceable ancestor path:

```bash
python3 scripts/verify-stage-version-pair.py --rotation-inputs ROTATION_MANIFEST EXPECTED_ROTATION_SHA256
```

The target always requires independently verified exact Svelte-only signed archive bytes. The starting archive also requires Svelte-only, except for either exact previously accepted historical A/B archive identity (matched against the preserved historical manifest fingerprint); that exception never allows A/B as a new incoming target. All four identity fields must differ. No production, Docker load, snapshot, current-runner proof, authorization, or mutation is performed. A matching input hash is not proof that the owner approved it. A future root-protected admission transaction must independently authenticate the current running image and isolated volume/data recovery, bind those facts to the exact rotation input digest and consume a fresh scoped owner approval before any switch. The immutable A/B hook, old verifier invocation, previous proof, and live target remain untouched.


### Protected reusable Stage rotation adapter (source-only)

Scope: Deployment Control [#75/A06](https://github.com/yiwssx/rcat-deployment-control/issues/75).
This is a standalone future **root-caller interface for the fixed AnyFlip Stage**
(`10.10.1.100`, isolated project, one local jobs volume, loopback port 18094),
not a CLI, installer, systemd unit, generic bundle runner, release or Host
admission. Existing fixed L/A/B hook, historical snapshot and acceptance are
unchanged. No Production/8094, tunnel, DNS, permission, registry pull,
image import or destructive data restore path exists.

Before deployment of this source, a separate reviewed operator procedure must:

- Install the exact reviewed source tree in canonical root-owned non-group/world-writable
  ancestors, verify its source hashes, and load the adapter from exact checked
  source bytes in an isolated Python environment (no untrusted paths/bytecode).
  Review root-installed system Docker/Compose and a compatible official GitHub
  CLI at `/usr/bin/gh`; keep existing `DOCKER_CONFIG` absent and use only the
  local Docker socket. No credentials are inherited by the verifier. GitHub CLI
  verifies local bundles with **official default Sigstore TUF trust**; obtaining
  that trust metadata may require approved network access. Refuse if unavailable.
- Ensure exclusive maintenance (no inbound Stage job requests, other Host
  operators, legacy runner/timer, volume writers or slot provisioning during
  the transaction). The adapter locks the root `/etc/rcat-staging` directory;
  future provisioning and the runner must respect the same lock. Existing
  callers are **not** wired or interlocked by this change.
- Independently prepare root-only canonical rotation inputs under
  `/etc/rcat-staging/anyflip-rotation/inputs`, including both exact signed
  Docker archive files, their corresponding `.attestation.jsonl` sidecars
  and `rotation.json` using the existing read-only version-pair schema.
  Root-owned private intent (`intent.json`, schema 1,
  `rcat.anyflip.stage.rotation_intent`) binds the canonical rotation and
  backup receipt SHA-256 digests, app/environment and independently approved
  compatibility and exclusive maintenance assertions. No Issue-supplied
  file paths, trust roots, commands or identities. Only `verify_local_artifacts()`
  may create the exclusive artifact-verification receipt after both actual
  archives and exact signer/source/immutable repository/owner certificate
  identities verify. Independent cryptographic verification of the candidate
  elsewhere does not replace this Host-local verification.
- Separately import the exact two signed images using a reviewed,
  protected import procedure which freezes verified bytes through Docker load,
  rejects unintended OCI/Docker tags/other images and conflicting existing
  tags, and checks actual local exact ID/source/profile. This adapter **does
  not import**; both images must already be present and exact. The old
  accepted historical A/B identity is allowed only as a starting point.
- Produce and protect a **new** stopped current-baseline snapshot and independent
  scratch-volume restore proof under
  `/var/lib/rcat-staging-snapshots/anyflip-rotation`. The standalone
  source-only producer below requires separate provisioning; the historical
  Legacy snapshot receipt is not valid
  here. The schema 2 `rcat.anyflip.stage.rotation_snapshot` receipt binds
  app/environment, exact previous source/image ID, deterministic
  `data_sha256`, total `bytes`, and operator-proved `scratch_restored: true`.
  The protected copy at `data` must match the FD-relative bounded manifest
  from the **stopped** original and scratch restore, including root and
  descendant uid/gid/mode/mtime and file content, with no symlink, hard link,
  extended attribute, special entry, nested mount or device boundary.
  The producer must preserve and prove these supported fields; unsupported
  filesystem metadata is a refusal, never an authorization to discard data.
- `preflight()` then returns read-only facts (no execution authority), proving
  the exact previous running image, candidate local image and isolated idle
  health, protected intent, artifacts and recovery. `approval_plan()` binds
  the real issue number and immutable before/after/archive/backup operation.
  Its v2 `artifact_set_digest` is a **domain-separated rotation operation
  envelope**, **not** the generic five-component release bundle. Therefore
  it is incompatible with the existing generic runner as-is.
- A separately reviewed protected runner must independently authenticate the
  owner GitHub comment with fresh expiry, separate executor ID, exact canonical
  plan hash and operation digest, consume its durable replay ledger once, and
  pass the resulting sanitized values to `switch_with_authenticated_approval`.
  Existing control audit results must carry authenticated comment expiry and
  exact rotation binding through that future integration; never fabricate an
  audit dictionary or treat preflight/a bare boolean as approval.

The transaction rechecks intent/approval/idle, durably writes an exclusive
attempt journal before any Compose command, stops the exact previous image,
proves the isolated stopped volume still matches the verified recovery digest,
then starts only the defined candidate without pull/build. Success rechecks
running identity and health/unauthenticated access/idle, not mutable live
volume data. A non-ready immediate health check is a conservative failure;
a future operator may separately review a bounded startup grace. On failure,
only when the dedicated Stage is known stopped and its supported data tree is
unchanged may the exact previous image be restarted. Changed data, ambiguous
runtime, partial journal or failed recovery requires operator reconciliation;
never automatic data overwrite, retry or slot recycling. A result-publication
failure leaves the attempt blocked, without rolling back solely for bookkeeping.

**No deployment/Host readiness claim**: source and CI exercise synthetic
interfaces only. Protected current snapshot production/proof, safe image import,
reviewed runner wiring/exclusive maintenance, actual Host preflight,
independent one-use approval, real transition and rollback acceptance are
separate future prerequisites. The adapter is not installed or invoked by
any existing runner. No new owner approvals or Host receipts are created.


### Current-baseline v2 checkpoint producer (source-only)

This is the **standalone, not installed or wired** producer for the exact v2
receipt consumed by the rotation adapter above. It is separate from the
historical Legacy snapshot script and never stops/starts Stage, invokes
Compose, creates/deletes a Docker volume, writes original Stage file content,
imports an image or restores real Stage data. It creates a protected backup
and copies that backup into an independently provisioned empty scratch volume.
There is no CLI, installer, service, permission or Host change in this source.

For the normal schema-v2 path, a separately approved root operator must first
establish exclusive Stage maintenance (including no competing
operator/legacy runner/volume writer), confirm the exact current idle baseline
and safely stop it, then provision the following fixed protected inputs.
For an already exited exact baseline where prior idle evidence is unavailable,
use the **different stopped-data preservation intent and receipt** below;
do not manufacture a normal v2 receipt or restart to establish historical idle. A future reviewed caller must verify the
exact root-owned source tree and use isolated Python, loading the reviewed
checkpoint module source rather than a bytecode cache. No issue-supplied
paths, commands, volume names or authority; no new credentials.

- Canonical protected rotation declaration `/etc/rcat-staging/anyflip-rotation/inputs/rotation.json`
  and separate root-owned mode-0600 `checkpoint-intent.json` in that slot.
  Its exact schema is integer `schema_version: 1`, kind
  `rcat.anyflip.stage.checkpoint_intent`, application `anyflip-downloader`,
  environment `staging`, `rotation_inputs_sha256` matching the canonical
  rotation declaration, `scratch_volume: rcat-anyflip-stage-rotation-scratch`,
  `scratch_created_at` matching actual Docker inspection, and
  `maintenance: operator-confirmed-exclusive-stage-maintenance`.
  The independent operator establishes this authorization; shape/digest
  checking cannot authenticate arbitrary Issue JSON. The final rotation intent,
  artifact-verification and any rotation attempt/result must not exist yet.
- Newly provisioned empty root-only canonical recovery directory at
  `/var/lib/rcat-staging-snapshots/anyflip-rotation`, mode 0700, no nested or
  separate mount. Independently pre-provision the fixed scratch local volume
  above with empty driver options, canonical root-controlled/private 0700
  volume parent (custody no broader than the original Stage volume), empty
  root-owned non-group/world-writable data directory, no users (including
  stopped container mounters), and exactly these labels:
  `rcat.stage.scratch=rcat.anyflip.stage.rotation-snapshot-v2` and
  `rcat.stage.rotation_inputs_sha256=<canonical rotation input digest>`.
  No automatic volume create/delete or permission adjustment. Unknown or
  insufficient filesystem capacity (including two-copy block/inode overhead),
  unsupported metadata and identity drift must fail closed.

The future trusted caller invokes `produce_stopped_checkpoint()` only under
that separately authorized maintenance. The module loads the reviewed
rotation adapter source, acquires its global lock, confirms the real known
STOPPED previous image, sole Stage mounter, fixed local jobs volume and
scratch identity before and after each data walk, and commits an exclusive
fsynced `checkpoint-attempt.json` before any backup/scratch content write.
It copies original → new backup → empty scratch using FD-relative no-follow
operations and verifies the existing v2 manifest digest for all three trees.
The metadata contract includes root and descendants' uid/gid/mode/mtime,
regular-file bytes, and rejects hard links, symlinks, xattrs, special entries,
device boundaries and nested mounts. It does not explicitly write original
data; filesystem reads can update access times, which are not bound by the
consumer digest. Scratch restoration is real file-tree verification when
performed on an actual authorized Host, **not** a live application restore
test. CI uses temporary directories and mocked Docker inspection only.

The immutable v2 `receipt.json` is published last, after the final triple
digest/current stopped identity and journal verification. The separate
attempt records the exact intent/input/source/image/digest and scratch
identity; the receipt itself has exactly the existing consumer fields.
Any partial attempt or mismatch requires operator reconciliation; no
automatic cleanup, retry, overwrite, live restore, or receipt regeneration.
Retain scratch data; an independently authorized operator must later handle
its disposition. Bind the produced canonical receipt digest into the later
root-protected rotation intent and repeat the independent artifact gate.

The real Stage remains stopped. For the normal schema-v2 path a separate
approved operator would need to restart precisely the old image for the
adapter's running/idle preflight.
The subsequent stop must still reproduce the checkpoint digest (including
root metadata); if the intervening restart/operation changes even supported
tree metadata, the existing rotation refuses rather than silently
regenerating the checkpoint. No actual Host preparation, root setup, live
snapshot/restore, data receipt or acceptance is evidenced by this source.

### Preservation of an already exited exact baseline (source-only exception)

The observed HDA-08 Stage A is stopped; previous idle at its actual stop is
**unknown**. Persisted history cannot establish vanished in-memory work.
Restarting the original just to test health or idle is unsafe: the deployed A
startup loads history and removes expired job artifacts before health.
See [Control #75 evidence](https://github.com/yiwssx/rcat-deployment-control/issues/75#issuecomment-7287548050).
No offline history inference, application restart, or v2 receipt can fix this.

The minimal alternative reuses the exact same fixed-site checkpoint producer
and FD-relative original → new protected backup → empty scratch restore proof,
but with independently acknowledged unknown prior in-memory work. During
separately approved exclusive maintenance, the local root operator must
understand that only actual stopped persisted data can be saved and any prior
in-memory work is unknown (not restored or declared idle). The **existing**
checkpoint-intent file uses its normal schema-1 fields except kind
`rcat.anyflip.stage.stopped_data_preservation_intent` and the single additional
field `prior_work_acknowledgement` set exactly to
`acknowledge-unknown-prior-in-memory-work-no-idle-claim`. This record cannot be
sourced from arbitrary Issue text or inferred from an old health result.
Require the same exact root-protected inputs, signed source pair, independent
scratch identity, storage capacity and exclusive maintenance.

In this mode the checkpoint producer refuses a baseline that is merely
created, running, paused, restarting, dead or ambiguous. It observes and
rechecks the exact exited container ID, nonzero StartedAt/FinishedAt strings,
zero PID, no automatic restart policy and stop epoch throughout the copy and digest checks; even a restart/re-stop
with the same container ID invalidates this observation. The original Stage
volume is never written by the producer. The one-use checkpoint-attempt and
receipt use different kinds. The **schema-1**
`rcat.anyflip.stage.stopped_data_preservation` receipt is committed after
the same triple equality and scratch restore proof; it adds canonical
checkpoint intent/rotation input digests, `stopped_epoch`,
`prior_idle_verified: false`, and `prior_in_memory_work: unknown`.
It is not a schema-v2 rotation snapshot, does not claim recovery of previous
in-memory work, and establishes no historical idle, health or deployment.
The matching request, attempt, protected recovered data and retained
unused scratch volume identity and exact restored bytes are validated by
the adapter on preflight and at switch.

A future separately reviewed trusted runner must carry the new protected
preflight/operation/result facts (preserved-stopped, prior idle false, prior
in-memory work unknown) rather than convert the receipt to v2. Its exact
operation digest and fresh authenticated one-use approval must include these
facts, binding the preservation receipt and specific signed candidate as well
as the existing compatibility/exclusive maintenance policy. Actual local
image import remains a separate missing prerequisite. For this mode the
read-only preflight requires the exact same exited epoch and original data
digest; it never calls the old application's idle endpoint. If everything
passes, the approval/replay-consuming switch rechecks the exact same stopped
baseline and data, then starts only the signed candidate, without restarting
or stopping A first. Candidate identity, health and current idle remain
required. Candidate startup may naturally change live data; the immutable
protected pre-start backup and scratch are preserved independently. Failure
does **not** autonomously restart the previous application or restore data:
only a positively identified failed candidate may be stopped, provided
protected context is unchanged; otherwise leave the attempt and state for
explicit operator reconciliation. No automatic cleanup, retry, replay,
slot recycling, or claim of recovered/delivered data from an unknown prior job.

Existing v2 running/idle behavior, exact artifact verification, approved
historical fixed-hook acceptance, all permission and target boundaries
remain unchanged. These tests are synthetic and the modules are not yet
installed or wired. Host checkpoint/import, actual exclusive maintenance,
independent authenticated runner and acceptance remain separate gates.

### Protected candidate import preparation (source-only, no importer)

The standalone preparation library closes only the **signed-byte custody and
metadata profile** boundary. It has no Docker client, load/tag command, CLI,
service, installation, Host/permission change, new credential, or deployment
authority. It cannot attest the local daemon's loaded image identity or
prevent another daemon actor creating tags. The current rotation adapter still
requires the actual imported image. Its local inspect Id must equal the approved OCI index
digest; the Linux manifest or config digest must never be substituted. A separately reviewed and explicitly
authorized import path must establish the exact trusted local daemon version,
image store/parser semantics, exclusive mutation interlock, positive tag absence
(or refuse), no unrelated tags/overwrite, exact consumed archive bytes, and
post-import image/namespace identity before attempting any import.

Only **after** the checkpoint, final rotation intent, and existing protected
two-archive attestation receipt, a separately approved root operator prepares
these fixed inputs. The future trusted caller must verify installed source
identity and use isolated Python, never Issue-supplied paths or commands.

- Existing root-only canonical slot and inputs at
  `/etc/rcat-staging/anyflip-rotation`; its `import-intent.json` is an independent
  mode-0600 root file, exact fields: integer `schema_version: 1`,
  `kind: rcat.anyflip.stage.import_preparation_intent`,
  `application: anyflip-downloader`, `environment: staging`,
  `rotation_inputs_sha256`, `intent_sha256`, `artifact_verification_sha256`
  (canonical digests of the corresponding existing objects),
  `candidate_archive_digest` (exact to-entry archive digest),
  `candidate_bundle_digest` (independently computed nonzero SHA-256 of the
  candidate's local attestation bundle bytes), and
  `maintenance: operator-confirmed-exclusive-stage-maintenance`.
  A shape-valid root record is not independently authenticated GitHub approval.
- A separately provisioned empty mode-0700 root-only canonical subdirectory
  `import-preparation` inside the slot, not a separate mount. No recovery or
  scratch data writes, no mutation of a previous prepared directory.
- Both exact source archives/bundles and pair verification remain as before.
  Only the candidate archive and its bundle are copied into the private
  preparation directory. A conservative disk/inode capacity check includes
  both copies and shared verifier's trusted temporary location; competing disk
  users can still cause a fail-closed partial attempt.

Under the existing global lock, `prepare_protected_candidate()` checks that
the root intent, pair, protected existing artifact receipt and new preparation
intent agree; refuses any prior rotation or preparation attempt; writes and
fsyncs a write-once `attempt.json`; copies the exact bounded archive and bundle
via no-follow FD checks and exclusive destination creation; re-verifies the
existing trusted GitHub bundle/certificate/subject and OCI graph on those private
copies. Official Sigstore trust metadata may require network. Closed-world
metadata inspection accepts only the reviewed rc.117-compatible canonical USTAR
Docker/OCI format: fixed top-level tag aliases, single Linux AMD64 manifest,
at most one constrained BuildKit attestation, no unknown entries, unused blobs,
duplicate JSON keys, noncanonical name or raw header, unsupported extensions,
nonzero padding or trailing content. The strict profile deliberately refuses
unknown future archive layouts pending separate review. Layer payloads are
hashed, not unpacked or tested against a Docker parser. Internal BuildKit
metadata is not the external GitHub signature.

The immutable mode-0600 `plan.json` is written last after rechecking exact
candidate/bundle SHA-256, journal/slot identity and directory contents. It
distinguishes OCI index, Linux manifest and config digests and declares
`docker_image_loaded`, `host_image_import_verified`, `staging_execution_enabled`
and `production_execution_enabled` all false. It is **not** import authority,
not an operator receipt, and is not read by the existing rotation adapter.
An independently approved future importer must recheck protected bytes and
state on handoff, use exactly the verified bytes, and establish safe local
daemon behavior; the preparation alone is not permission to run Docker load.
Partial failure preserves evidence, requiring explicit reconciliation; no
automatic cleanup/retry or overwrite. Synthetic local tests/CI do not establish
actual Host custody or import success.
