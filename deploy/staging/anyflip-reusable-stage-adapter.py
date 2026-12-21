#!/usr/bin/env python3
"""Protected AnyFlip-only Stage rotation adapter; NOT installed or wired.

No CLI, registry pull, image import, backup creation, timer, or Production
authority. A separately reviewed root runner must authenticate an independent
GitHub owner approval and durably consume its issue-specific plan first.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import types
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import urllib.error
import urllib.request

APP = "anyflip-downloader"
REPO = "yiwssx/anyflip-downloader"
SLOT = Path("/etc/rcat-staging/anyflip-rotation")
RECOVERY = Path("/var/lib/rcat-staging-snapshots/anyflip-rotation")
COMPOSE_DIGEST = "sha256:18d634be291336c5c077fe55ffdab0fb67b9378e524e21deaf8a60345be31aff"
HANDOFF_COMPOSE_DIGEST = "sha256:dac92e9ab2ae7858829a479b832435a7e0fc3b958a6c270cb15bd64c2eea7fd9"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
NETWORK = "rcat-anyflip-staging_stage_private"
COMPATIBILITY = "operator-reviewed-forward-image-only-no-data-migration"
MAINTENANCE = "operator-confirmed-exclusive-stage-maintenance"
PRESERVATION_KIND = "rcat.anyflip.stage.stopped_data_preservation"
PRESERVATION_INTENT_KIND = "rcat.anyflip.stage.stopped_data_preservation_intent"
PRESERVATION_ACK = "acknowledge-unknown-prior-in-memory-work-no-idle-claim"
PRESERVATION_ATTEMPT_KIND = "rcat.anyflip.stage.stopped_data_preservation_attempt"
SCRATCH_VOLUME = "rcat-anyflip-stage-rotation-scratch"
SCRATCH_LABEL = "rcat.anyflip.stage.rotation-snapshot-v2"
STOP_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z\Z")
CODE = Path(__file__).absolute().parents[2]
LOCK_DIR = Path("/etc/rcat-staging")
# POS owns the shared docker-client path; keep AnyFlip isolated.
DOCKER_CONFIG = Path("/etc/rcat-stage-exec/anyflip-docker-client")
MAX_ENTRIES = 100000
DATA_LIMIT = 4 * 1024 ** 3


class RotationRefused(ValueError):
    pass


def _digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _protected_dir(path, *, private=False):
    if not path.is_absolute() or path != path.resolve(strict=True):
        raise RotationRefused("protected Stage directory must be canonical")
    for directory in (path, *path.parents):
        s = directory.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != 0 or s.st_mode & 0o022:
            raise RotationRefused("untrusted Stage directory ancestor")
    if private and stat.S_IMODE(path.stat().st_mode) != 0o700:
        raise RotationRefused("private Stage directory permissions invalid")


def _protected_file(path, mode):
    _protected_dir(path.parent)
    s = path.lstat()
    if (not stat.S_ISREG(s.st_mode) or s.st_uid != 0 or s.st_nlink != 1
            or stat.S_IMODE(s.st_mode) != mode or s.st_size <= 0):
        raise RotationRefused("protected Stage input file invalid")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RotationRefused("duplicate protected Stage JSON member")
        result[key] = value
    return result


def _read(path):
    _protected_file(path, 0o600)
    with path.open("rb") as stream:
        raw = stream.read(16385)
    if not 0 < len(raw) <= 16384:
        raise RotationRefused("protected Stage JSON oversized")
    try:
        obj = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, UnicodeError):
        raise RotationRefused("protected Stage JSON unreadable") from None
    if not isinstance(obj, dict):
        raise RotationRefused("protected Stage object required")
    return obj


def _write_once(path, obj):
    # A partial journal is intentionally left in place on I/O failure.
    # Never unlink, overwrite, or silently recycle an unresolved attempt.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                 | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        json.dump(obj, stream, sort_keys=True, separators=(",", ":"))
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@contextmanager
def _rotation_lock():
    # Outside the rotatable slot. All future slot provisioning and privileged
    # Stage callers MUST respect this same lock; no existing caller is wired.
    _protected_dir(LOCK_DIR, private=True)
    fd = os.open(LOCK_DIR, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _load(path, name):
    _protected_file(path, 0o644)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1
                or stat.S_IMODE(st.st_mode) != 0o644 or not 0 < st.st_size <= 1024 * 1024):
            raise RotationRefused("reviewed Stage helper unavailable")
        source = stream.read(1024 * 1024 + 1)
        if len(source) != st.st_size:
            raise RotationRefused("reviewed Stage source changed")
    module = types.ModuleType(name)
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


def _helpers():
    # Future installation must use a reviewed root-owned source tree with
    # its existing layout. Never import helpers from Issue-supplied paths.
    if os.geteuid() != 0:
        raise RotationRefused("separate protected root Stage caller required")
    _protected_dir(CODE)
    for path in (CODE / "scripts/verify-attested-staging-archive.py",
                 CODE / "deploy/staging/verified-version-pair-rc115-rc116.json"):
        _protected_file(path, 0o644)
    fixed = _load(CODE / "deploy/staging/anyflip-versioned-fixed-hook.py", "rotation_fixed")
    pair = _load(CODE / "scripts/verify-stage-version-pair.py", "rotation_input_verifier")
    return fixed, None, pair


def _intent(pair_verifier):
    _protected_dir(SLOT, private=True)
    _protected_dir(SLOT / "inputs", private=True)
    intent = _read(SLOT / "intent.json")
    required = {"schema_version", "kind", "application", "environment",
                "rotation_inputs_sha256", "backup_receipt_sha256", "compatibility", "maintenance"}
    if (set(intent) not in (required, required | {"publication_events"})
            or type(intent["schema_version"]) is not int or intent["schema_version"] != 1
            or intent["kind"] != "rcat.anyflip.stage.rotation_intent"
            or intent["application"] != APP or intent["environment"] != "staging"
            or intent["compatibility"] != COMPATIBILITY or intent["maintenance"] != MAINTENANCE
            or any(not isinstance(intent[k], str) or not DIGEST.fullmatch(intent[k])
                   or intent[k] == "sha256:" + "0" * 64
                   for k in ("rotation_inputs_sha256", "backup_receipt_sha256"))):
        raise RotationRefused("independent root compatibility/maintenance intent required")
    if "publication_events" in intent:
        events = intent["publication_events"]
        if (type(events) is not dict or set(events) != {"from", "to"}
                or any(x not in ("workflow_dispatch", "push") for x in events.values())):
            raise RotationRefused("invalid protected publication event pins")
    pair = _read(SLOT / "inputs/rotation.json")
    if (_digest(pair) != intent["rotation_inputs_sha256"]
            or set(pair) != pair_verifier.ROOT_KEYS
            or type(pair["schema_version"]) is not int or pair["schema_version"] != 1
            or pair["kind"] != pair_verifier.ROTATION_KIND
            or pair["application"] != APP or pair["environment"] != "staging"):
        raise RotationRefused("rotation input differs from protected intent")
    before, after = pair_verifier._archive_entry(pair["from"]), pair_verifier._archive_entry(pair["to"])
    if (any(before[key] == after[key] for key in pair_verifier.ARTIFACT_KEYS)
            or pair_verifier._historical_baseline(after)):
        raise RotationRefused("distinct forward Stage rotation required")
    return intent, pair


def _receipt_for(intent, pair):
    # The actual separate admission function creates this receipt ONLY after
    # the two downloaded archives and certificates passed the strict verifier.
    return {"schema_version": 1, "kind": "rcat.anyflip.stage.rotation_artifacts",
            "application": APP, "environment": "staging",
            "intent_sha256": _digest(intent), "rotation_inputs_sha256": _digest(pair),
            "from": pair["from"], "to": pair["to"],
            "provenance": "protected-local-bundle-github-cli-verified-both-archives"}


def verify_local_artifacts():
    """Future root operator-only admission step. No load/activation/CLI command."""
    _, _, verifier = _helpers()
    with _rotation_lock():
        return _verify_local_artifacts(verifier)


def _verify_local_artifacts(verifier):
    intent, pair = _intent(verifier)
    if any(p.exists() or p.is_symlink() for p in
           (SLOT / "attempt.json", SLOT / "result.json", SLOT / "artifact-verification.json")):
        raise RotationRefused("existing admission or transaction must be reconciled first")
    result = verifier.verify_rotation_inputs(SLOT / "inputs/rotation.json",
                                              intent["rotation_inputs_sha256"],
                                              protected_offline=True,
                                              **({"expected_events": intent["publication_events"]}
                                                 if "publication_events" in intent else {}))
    expected = {"status": "signed_stage_rotation_inputs_verified",
                "application": APP, "environment": "staging",
                "rotation_inputs_sha256": _digest(pair),
                "from_profile": ("historical-ab" if verifier._historical_baseline(pair["from"])
                                 else "svelte-only"),
                "to_profile": "svelte-only",
                "independent_owner_authority_verified": False,
                "protected_current_runtime_verified": False,
                "host_image_import_verified": False,
                "host_volume_backup_restore_verified": False,
                "versioned_switch_authorized": False,
                "rollback_execution_enabled": False,
                "production_execution_enabled": False}
    for side in ("from", "to"):
        mapping = pair[side]
        for key in ("source_commit", "image_id", "archive_digest"):
            expected[f"{side}_{key}"] = mapping[key]
    if any(result.get(key) != value for key, value in expected.items()):
        raise RotationRefused("strict verified rotation identity differs")
    if _intent(verifier) != (intent, pair):
        raise RotationRefused("protected intent changed during artifact verification")
    receipt = _receipt_for(intent, pair)
    _write_once(SLOT / "artifact-verification.json", receipt)
    return receipt


def _tag(entry):
    return "rcat-anyflip-staging:sha-" + entry["source_commit"]


def _docker(fixed, args, *, image=None):
    # No ambient Docker context, config, credentials, CLI plugin directories,
    # cwd .env or API host. Existing control policy keeps this path absent.
    _protected_dir(DOCKER_CONFIG.parent, private=True)
    if DOCKER_CONFIG.exists() or DOCKER_CONFIG.is_symlink():
        raise RotationRefused("isolated Docker CLI config must be absent")
    if args[0] == "compose":
        plugins = [Path(d) / "docker-compose" for d in (
            "/usr/local/lib/docker/cli-plugins", "/usr/local/libexec/docker/cli-plugins",
            "/usr/lib/docker/cli-plugins", "/usr/libexec/docker/cli-plugins")]
        present = [p for p in plugins if p.exists() or p.is_symlink()]
        if not present:
            raise RotationRefused("reviewed system Compose plugin required")
        for p in present:
            _protected_file(p, 0o755)
    _protected_file(Path("/usr/bin/docker"), 0o755)
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C",
           "HOME": str(DOCKER_CONFIG), "DOCKER_CONFIG": str(DOCKER_CONFIG)}
    if image:
        env["RCAT_STAGE_IMAGE"] = image
    try:
        return subprocess.run(["/usr/bin/docker", "--host", "unix:///var/run/docker.sock", *args],
                              shell=False, env=env, cwd="/", stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, timeout=90, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise RotationRefused("isolated Stage Docker command failed") from None


def _bounded_enable_handoff_compose(fixed, *, digest):
    """Select only the exact reviewed variant in a fresh native module.

    The Control runner validates the root-owned exact selector and live signed
    authority before calling this. Its default and every other caller stay on
    the original profile.
    """
    if digest != HANDOFF_COMPOSE_DIGEST:
        raise RotationRefused("different running handoff Compose")
    _protected_file(fixed.COMPOSE, 0o644)
    with fixed.COMPOSE.open("rb") as stream:
        if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise RotationRefused("reviewed running handoff Compose not installed")
    global COMPOSE_DIGEST
    COMPOSE_DIGEST = digest


def _host(fixed):
    result = subprocess.run(["/usr/sbin/ip", "-o", "-4", "addr", "show"],
                            shell=False, env=fixed._ENV, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, timeout=10, check=False)
    if result.returncode != 0 or not re.search(r"\binet 10\.10\.1\.100/[0-9]+\b", result.stdout):
        raise RotationRefused("not approved RCAT IOT Stage host")
    _protected_dir(fixed.LOCK.parent, private=True)
    for path, mode in ((fixed.LOCK, 0o600), (fixed.SECRET, 0o600), (fixed.COMPOSE, 0o644)):
        _protected_file(path, mode)
    if fixed.LOCK.read_text("ascii").strip().split() != [
            fixed.LEGACY[0], fixed.LEGACY[1], "rcat-anyflip-staging:sha-" + fixed.LEGACY[0]]:
        raise RotationRefused("historical Legacy lock changed")
    with fixed.COMPOSE.open("rb") as stream:
        if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != COMPOSE_DIGEST:
            raise RotationRefused("reviewed isolated Stage Compose changed")


def _image(fixed, entry, *, strict):
    tag = _tag(entry)
    info = json.loads(_docker(fixed, ["image", "inspect", tag]))
    if not isinstance(info, list) or len(info) != 1:
        raise RotationRefused("exact local signed Stage image unavailable")
    image = info[0]
    labels = image.get("Config", {}).get("Labels", {})
    if (image.get("Id") != entry["image_id"] or image.get("Os") != "linux"
            or image.get("Architecture") != "amd64"
            or labels.get("org.opencontainers.image.revision") != entry["source_commit"]
            or (strict and (labels.get("org.opencontainers.image.source") != f"https://github.com/{REPO}"
                            or labels.get("th.ac.rcat.anyflip.frontend") != "svelte-only"))):
        raise RotationRefused("local image differs from signed Stage identity")


def _stage(fixed, allowed, *, running=True, missing=False):
    ids = _docker(fixed, ["ps", "-aq", "--no-trunc", "--filter",
                         "label=com.docker.compose.project=" + fixed.PROJECT]).splitlines()
    members = _docker(fixed, ["ps", "-aq", "--no-trunc", "--filter", "volume=" + fixed.VOLUME]).splitlines()
    if not ids and missing and not members:
        # Refuse recovery if the remaining isolated bridge has any peer.
        net = json.loads(_docker(fixed, ["network", "inspect", NETWORK]))
        if (not isinstance(net, list) or len(net) != 1
                or net[0].get("Name") != NETWORK or net[0].get("Driver") != "bridge"
                or net[0].get("Labels", {}).get("com.docker.compose.project") != fixed.PROJECT
                or net[0].get("Labels", {}).get("com.docker.compose.network") != "stage_private"
                or net[0].get("Containers")):
            raise RotationRefused("remaining Stage bridge unavailable or ambiguous")
        return None
    if len(ids) != 1 or members != ids or not re.fullmatch(r"[0-9a-f]{64}", ids[0]):
        raise RotationRefused("one and only one dedicated Stage container/volume user required")
    rows = json.loads(_docker(fixed, ["inspect", ids[0]]))
    if not isinstance(rows, list) or len(rows) != 1:
        raise RotationRefused("invalid Stage container inspect")
    item = rows[0]
    config, host = item.get("Config", {}), item.get("HostConfig", {})
    networks = item.get("NetworkSettings", {}).get("Networks", {})
    labels = config.get("Labels", {})
    mounts = item.get("Mounts", [])
    state = item.get("State", {}).get("Running")
    if (item.get("Name") != "/rcat-anyflip-staging-anyflip-web-1"
            or type(state) is not bool or (running and state is not True)
            or labels.get("com.docker.compose.project") != fixed.PROJECT
            or labels.get("com.docker.compose.service") != "anyflip-web"
            or config.get("User") != "10001:10001"
            or host.get("Privileged") is not False or host.get("ReadonlyRootfs") is not True
            or host.get("CapDrop") != ["ALL"] or host.get("CapAdd") not in (None, [])
            or not any(x in (host.get("SecurityOpt") or [])
                       for x in ("no-new-privileges", "no-new-privileges:true"))
            or host.get("PortBindings", {}).get("8080/tcp") != [
                {"HostIp": "127.0.0.1", "HostPort": "18094"}]
            or set(host.get("PortBindings", {})) != {"8080/tcp"}
            or not isinstance(mounts, list) or len(mounts) != 1
            or mounts[0].get("Name") != fixed.VOLUME
            or mounts[0].get("Destination") != "/data/jobs"
            or mounts[0].get("Type") != "volume"
            or mounts[0].get("RW") is not True
            or set(networks) != {NETWORK}):
        raise RotationRefused("Stage runtime isolation differs from reviewed configuration")
    if state is True and item.get("NetworkSettings", {}).get("Ports") != {
            "8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18094"}]}:
        raise RotationRefused("running Stage port not loopback-only")
    if not any(item.get("Image") == e["image_id"] and config.get("Image") == _tag(e)
               for e in allowed):
        raise RotationRefused("actual running Stage image is not an approved input")
    net = json.loads(_docker(fixed, ["network", "inspect", NETWORK]))
    if not isinstance(net, list) or len(net) != 1:
        raise RotationRefused("dedicated Stage network unavailable")
    net = net[0]
    if (net.get("Name") != NETWORK or net.get("Driver") != "bridge"
            or net.get("Labels", {}).get("com.docker.compose.project") != fixed.PROJECT
            or net.get("Labels", {}).get("com.docker.compose.network") != "stage_private"
            or set(net.get("Containers") or {}) != ({ids[0]} if state else set())):
        raise RotationRefused("unexpected Stage bridge members or identity")
    return ids[0], state


def _stop_marker(fixed, before):
    """Identify the known exited baseline, including its last start/stop epoch.

    This is intentionally NOT a claim of the application's idle state at stop.
    """
    state = _stage(fixed, [before], running=False)
    if state is None or state[1] is not False:
        raise RotationRefused("exact exited baseline required")
    rows = json.loads(_docker(fixed, ["inspect", state[0]]))
    if not isinstance(rows, list) or len(rows) != 1:
        raise RotationRefused("exact stopped container identity unavailable")
    item = rows[0]
    details = item.get("State", {})
    marker = {"container_id": item.get("Id"), "started_at": details.get("StartedAt"),
              "finished_at": details.get("FinishedAt")}
    policy = item.get("HostConfig", {}).get("RestartPolicy", {})
    if (marker["container_id"] != state[0] or details.get("Status") != "exited"
            or type(details.get("Pid")) is not int or details["Pid"] != 0
            or policy.get("Name") != "no"
            or type(policy.get("MaximumRetryCount")) is not int or policy["MaximumRetryCount"] != 0
            or any(details.get(name) is not False for name in
                   ("Running", "Paused", "Restarting", "Dead"))
            or not _valid_stop_marker(marker)
            or _stage(fixed, [before], running=False) != state):
        raise RotationRefused("exited baseline stop epoch unavailable or changed")
    return marker


def _valid_stop_marker(marker):
    if (not isinstance(marker, dict) or set(marker) != {"container_id", "started_at", "finished_at"}
            or not isinstance(marker["container_id"], str) or not HEX.fullmatch(marker["container_id"])):
        return False
    try:
        start, finish = marker["started_at"], marker["finished_at"]
        if any(not isinstance(value, str) or not STOP_TIME.fullmatch(value) for value in (start, finish)):
            return False
        started, finished = (datetime.fromisoformat(value.replace("Z", "+00:00"))
                             for value in (start, finish))
        return started.year > 1 and finished >= started
    except (ValueError, TypeError):
        return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _status(path, bearer=None):
    request = urllib.request.Request("http://127.0.0.1:18094" + path)
    if bearer is not None:
        request.add_header("Authorization", "Bearer " + bearer)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=4) as response:
            return response.status, response.read(65537)
    except urllib.error.HTTPError as error:
        return error.code, b""
    except (OSError, TimeoutError, urllib.error.URLError):
        return 0, b""


def _idle(fixed):
    # Same accepted target/idle policy; no redirect can transmit the token.
    if _status("/healthz")[0] != 200 or _status("/api/jobs/" + "0" * 32)[0] != 401:
        raise RotationRefused("Stage health or unauthenticated API policy changed")
    raw = fixed.SECRET.read_text("ascii")
    if not re.fullmatch(r"ANYFLIP_WEB_TOKEN=[A-Za-z0-9_-]{32,128}\n?", raw):
        raise RotationRefused("protected isolated Stage token layout changed")
    status, body = _status("/api/jobs", raw.split("=", 1)[1].strip())
    if status != 200 or len(body) > 65536:
        raise RotationRefused("Stage job list unavailable")
    try:
        jobs = json.loads(body)["jobs"]
    except (ValueError, KeyError, TypeError):
        raise RotationRefused("Stage job list invalid") from None
    # A cap can hide older active jobs. Reject it and all nonterminal states.
    if (not isinstance(jobs, list) or len(jobs) >= 50
            or any(not isinstance(j, dict) or j.get("stage") not in
                   {"completed", "failed", "cancelled"} for j in jobs)):
        raise RotationRefused("Stage jobs not proven idle")


def _no_mount_below(path):
    # Even same-device bind mounts are not a supported recovery tree.
    prefix = str(path) + "/"
    for line in Path("/proc/self/mountinfo").read_text("utf-8").splitlines():
        fields = line.split()
        if len(fields) < 10:
            raise RotationRefused("mount topology unavailable")
        target = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
        if target == str(path) or target.startswith(prefix):
            raise RotationRefused("separate Stage data mount unsupported")


def _data_receipt(path):
    """Quiescent ordinary local tree only. Include root mode/owner and bytes.

    FD-relative no-follow opens; reject hard links, xattrs, device changes
    and concurrent modifications. Do not run against a live app tree.
    """
    records, total = [], 0

    def signature(st):
        return (st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid,
                st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    def descend(fd, name, st, device, depth):
        nonlocal total
        if (len(records) >= MAX_ENTRIES or depth > 64 or st.st_dev != device
                or st.st_mode & (stat.S_ISUID | stat.S_ISGID) or os.listxattr(fd)):
            raise RotationRefused("unsupported Stage data metadata")
        directory = stat.S_ISDIR(st.st_mode)
        data = None
        if not directory:
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise RotationRefused("Stage data must be single-link regular files")
            total += st.st_size
            if total > DATA_LIMIT:
                raise RotationRefused("Stage data exceeds bounded recovery limit")
            h = hashlib.sha256()
            remaining = st.st_size
            while remaining:
                chunk = os.read(fd, min(remaining, 1024 * 1024))
                if not chunk:
                    raise RotationRefused("Stage data changed while hashing")
                remaining -= len(chunk)
                h.update(chunk)
            if os.read(fd, 1):
                raise RotationRefused("Stage data grew while hashing")
            data = h.hexdigest()
        records.append([name, "d" if directory else "f", stat.S_IMODE(st.st_mode),
                        st.st_uid, st.st_gid, st.st_mtime_ns, 0 if directory else st.st_size, data])
        if directory:
            # Read through an FD, never a caller-controlled pathname.
            names = os.listdir(fd)
            if len(names) > MAX_ENTRIES - len(records):
                raise RotationRefused("Stage data exceeds manifest entry bound")
            for child in sorted(names):
                before = os.stat(child, dir_fd=fd, follow_symlinks=False)
                if not (stat.S_ISDIR(before.st_mode) or stat.S_ISREG(before.st_mode)):
                    raise RotationRefused("special Stage data entry")
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
                cfd = os.open(child, flags | (os.O_DIRECTORY if stat.S_ISDIR(before.st_mode) else 0),
                              dir_fd=fd)
                try:
                    actual = os.fstat(cfd)
                    if signature(before) != signature(actual):
                        raise RotationRefused("Stage data entry replaced")
                    descend(cfd, name + "/" + child, actual, device, depth + 1)
                    if signature(os.stat(child, dir_fd=fd, follow_symlinks=False)) != signature(actual):
                        raise RotationRefused("Stage data changed")
                finally:
                    os.close(cfd)
        if signature(os.fstat(fd)) != signature(st):
            raise RotationRefused("Stage data changed during verification")

    # Docker canonical local path and protected snapshot path are independently
    # checked by the caller. No symlink at the root.
    _no_mount_below(path)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        descend(fd, ".", st, st.st_dev, 0)
        if signature(path.lstat()) != signature(st):
            raise RotationRefused("Stage data root changed")
    finally:
        os.close(fd)
    _no_mount_below(path)
    return _digest(records), total


def _volume(fixed):
    volumes = json.loads(_docker(fixed, ["volume", "inspect", fixed.VOLUME]))
    if not isinstance(volumes, list) or len(volumes) != 1:
        raise RotationRefused("dedicated local Stage volume unavailable")
    meta = volumes[0]
    root = Path(_docker(fixed, ["info", "--format", "{{.DockerRootDir}}"]))
    path = root / "volumes" / fixed.VOLUME / "_data"
    _protected_dir(path.parent)
    if (meta.get("Name") != fixed.VOLUME or meta.get("Driver") != "local"
            or meta.get("Options") not in (None, {})
            or meta.get("Mountpoint") != str(path)
            or meta.get("Labels", {}).get("com.docker.compose.project") != fixed.PROJECT
            or meta.get("Labels", {}).get("com.docker.compose.volume") != "stage_jobs"
            or path != path.resolve(strict=True) or not path.is_dir()):
        raise RotationRefused("dedicated Stage volume identity differs")
    return path


# Guard IDs are fixed source literals, not exception text or host data.
_SCRATCH_GUARDS = frozenset((
    "generation", "inspect", "inspect_shape", "docker_root", "ancestry",
    "volume_name", "volume_driver", "volume_options", "volume_scope",
    "volume_created_at", "volume_mountpoint", "volume_labels",
    "volume_canonical_path", "volume_in_use", "data_mount_topology",
    "parent_mount_topology", "open_parent", "open_data", "owner",
    "parent_mode", "data_mode", "parent_inode", "data_inode", "not_empty",
    "unchanged_path", "private_mode_transition", "strict_private_mode",
    "recheck_original", "recheck_recovery1", "recheck_recovery2", "recheck_history",
    "recheck_authority", "recheck_baseline", "recheck_grant_identity",
    "recheck_grant", "recheck_journal", "recheck_stopped_epoch",
))


@contextmanager
def _scratch_guard(code):
    """Tag the first failure without changing its type or the refusal."""
    try:
        yield
    except Exception as exc:
        if code in _SCRATCH_GUARDS and getattr(exc, "_scratch_guard_id", None) is None:
            exc._scratch_guard_id = code
        raise


def _scratch_require(ok, code, *, reason="bounded AnyFlip policy or custody differs"):
    with _scratch_guard(code):
        if not ok:
            raise RotationRefused(reason)


def _scratch_volume_inspect(fixed, volume):
    with _scratch_guard("inspect"):
        rows = json.loads(_docker(fixed, ["volume", "inspect", volume]))
    _scratch_require(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict, "inspect_shape",
                     reason="separately provisioned scratch volume unavailable")
    return rows[0]


def _scratch_volume_path(fixed, request, *, volume=None, metadata_seen=None):
    """Verify Docker identity, containment and non-use before private-mode checks."""
    volume = SCRATCH_VOLUME if volume is None else volume
    meta = _scratch_volume_inspect(fixed, volume)
    with _scratch_guard("docker_root"):
        path = Path(_docker(fixed, ["info", "--format", "{{.DockerRootDir}}"])) / "volumes" / volume / "_data"
    with _scratch_guard("ancestry"):
        _protected_dir(path.parent)
    reason = "unapproved or in-use scratch volume"
    _scratch_require(meta.get("Name") == volume, "volume_name", reason=reason)
    _scratch_require(meta.get("Driver") == "local", "volume_driver", reason=reason)
    _scratch_require(meta.get("Options") in (None, {}), "volume_options", reason=reason)
    _scratch_require(meta.get("Scope") == "local", "volume_scope", reason=reason)
    _scratch_require(meta.get("CreatedAt") == request["scratch_created_at"], "volume_created_at", reason=reason)
    _scratch_require(meta.get("Mountpoint") == str(path), "volume_mountpoint", reason=reason)
    _scratch_require(meta.get("Labels") == {"rcat.stage.scratch": SCRATCH_LABEL,
                                           "rcat.stage.rotation_inputs_sha256": request["rotation_inputs_sha256"]},
                     "volume_labels", reason=reason)
    with _scratch_guard("volume_canonical_path"):
        _scratch_require(path == path.resolve(strict=True), "volume_canonical_path", reason=reason)
    with _scratch_guard("volume_in_use"):
        _scratch_require(not _docker(fixed, ["ps", "-aq", "--no-trunc", "--filter", "volume=" + volume]),
                         "volume_in_use", reason=reason)
    with _scratch_guard("data_mount_topology"):
        _no_mount_below(path)
    if metadata_seen is not None:
        metadata_seen.append(meta)
    return path


def _scratch_volume(fixed, request, *, volume=None):
    path = (_scratch_volume_path(fixed, request) if volume is None else
            _scratch_volume_path(fixed, request, volume=volume))
    with _scratch_guard("strict_private_mode"):
        _protected_dir(path.parent, private=True)
    return path


def _prepare_bounded_scratch(fixed, request, source, recheck, *, recovery=False, forward=False):
    """Tighten only a newly created, candidate-bound empty local volume.

    Called once after the durable reservation and successful Docker create.
    The legacy/manual path and all subsequent checks still require 0700.
    Never use on a consumed generation or as an operator repair command.
    """
    _scratch_require(type(source) is str and re.fullmatch(r"[0-9a-f]{40}", source)
                     and (not (recovery or forward) or source == RECOVERY_SOURCE)
                     and (not forward or recovery)
                     and SCRATCH_VOLUME == "rcat-anyflip-stage-bounded-" + source + _recovery_suffix(recovery, forward)
                     and request["scratch_volume"] == SCRATCH_VOLUME
                     and SCRATCH_VOLUME != fixed.VOLUME, "generation")
    return _secure_new_scratch(fixed, request, volume=None, recheck=recheck)


def _bind_scratch_mode_transition(request, before, after, p0, p1, d0, d1):
    """Prove Moby local CreatedAt drift only from our descriptor-bound chmod."""
    def stable(st):
        return (st.st_dev, st.st_ino, st.st_uid, st.st_gid, st.st_nlink,
                st.st_size, st.st_mtime_ns)
    _scratch_require(stat.S_IMODE(p0.st_mode) == 0o701 and stat.S_IMODE(p1.st_mode) == 0o700
                     and stable(p0) == stable(p1) and p1.st_ctime_ns >= p0.st_ctime_ns
                     and (stable(d0), d0.st_mode, d0.st_ctime_ns) ==
                         (stable(d1), d1.st_mode, d1.st_ctime_ns), "private_mode_transition")
    old, new = before.get("CreatedAt"), after.get("CreatedAt")
    _scratch_require(type(old) is str and type(new) is str
                     and old == request["scratch_created_at"], "volume_created_at")
    _scratch_require({**before, "CreatedAt": new} == after, "unchanged_path")
    if new == old:
        return
    stamp = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:[0-9]{2})\Z")
    m0, m1 = stamp.fullmatch(old), stamp.fullmatch(new)
    _scratch_require(m0 is not None and m1 is not None and m0[1] == m1[1], "volume_created_at")
    with _scratch_guard("volume_created_at"):
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        def seconds(raw):
            delta = datetime.fromisoformat(raw) - epoch
            return delta.days * 86400 + delta.seconds
        _scratch_require(seconds(old) == p0.st_ctime_ns // 1_000_000_000
                         and seconds(new) == p1.st_ctime_ns // 1_000_000_000, "volume_created_at")
    request["scratch_created_at"] = new


def _secure_new_scratch(fixed, request, *, volume, recheck):
    """Shared ordered scratch gates; callers separately bind volume and authority."""
    def path_read():
        return (_scratch_volume_path(fixed, request) if volume is None else
                _scratch_volume_path(fixed, request, volume=volume))

    def private_read():
        return (_scratch_volume(fixed, request) if volume is None else
                _scratch_volume(fixed, request, volume=volume))

    recheck()
    path = path_read()
    with _scratch_guard("parent_mount_topology"):
        _no_mount_below(path.parent)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

    def identity(st):
        return (st.st_dev, st.st_ino)

    def fresh(parent_fd, data_fd):
        with _scratch_guard("open_parent"):
            parent = os.fstat(parent_fd)
        with _scratch_guard("open_data"):
            data = os.fstat(data_fd)
        _scratch_require(parent.st_uid == parent.st_gid == data.st_uid == data.st_gid == 0, "owner")
        _scratch_require(stat.S_IMODE(parent.st_mode) in (0o700, 0o701), "parent_mode")
        _scratch_require(not data.st_mode & 0o022, "data_mode")
        with _scratch_guard("parent_inode"):
            _scratch_require(identity(parent) == identity(path.parent.lstat()), "parent_inode")
        with _scratch_guard("data_inode"):
            _scratch_require(identity(data) == identity(path.lstat()), "data_inode")
        with _scratch_guard("not_empty"):
            _scratch_require(not os.listdir(data_fd), "not_empty")
        return parent

    with _scratch_guard("open_parent"):
        parent_fd = os.open(path.parent, flags)
    try:
        with _scratch_guard("open_data"):
            data_fd = os.open("_data", flags, dir_fd=parent_fd)
        try:
            fresh(parent_fd, data_fd)
            recheck()
            _scratch_require(path_read() == path, "unchanged_path")
            with _scratch_guard("parent_mount_topology"):
                _no_mount_below(path.parent)
            parent = fresh(parent_fd, data_fd)
            with _scratch_guard("private_mode_transition"):
                if stat.S_IMODE(parent.st_mode) == 0o701:
                    selected = SCRATCH_VOLUME if volume is None else volume
                    before = []
                    _scratch_require(_scratch_volume_path(fixed, request, volume=selected,
                                     metadata_seen=before) == path, "unchanged_path")
                    p0 = fresh(parent_fd, data_fd)
                    d0 = os.fstat(data_fd)
                    _scratch_require(stat.S_IMODE(p0.st_mode) == 0o701, "private_mode_transition")
                    os.fchmod(parent_fd, 0o700)
                    os.fsync(parent_fd)
                    p1 = fresh(parent_fd, data_fd)
                    d1 = os.fstat(data_fd)
                    after = _scratch_volume_inspect(fixed, selected)
                    _bind_scratch_mode_transition(request, before[0], after, p0, p1, d0, d1)
                _scratch_require(stat.S_IMODE(fresh(parent_fd, data_fd).st_mode) == 0o700,
                                 "private_mode_transition")
            _scratch_require(private_read() == path, "unchanged_path")
            recheck()
        finally:
            os.close(data_fd)
    finally:
        os.close(parent_fd)
    return path


def _backup(fixed, snap, intent, before):
    _protected_dir(RECOVERY, private=True)
    receipt = _read(RECOVERY / "receipt.json")
    common = {"schema_version", "kind", "application", "environment", "source_commit",
              "image_id", "data_sha256", "bytes", "scratch_restored"}
    preservation = receipt.get("kind") == PRESERVATION_KIND
    expected = common | {"prior_idle_verified", "prior_in_memory_work", "checkpoint_intent_sha256",
                         "rotation_inputs_sha256", "stopped_epoch"} if preservation else common
    if (_digest(receipt) != intent["backup_receipt_sha256"]
            or set(receipt) != expected
            or type(receipt["schema_version"]) is not int
            or receipt["schema_version"] != (1 if preservation else 2)
            or receipt["kind"] != (PRESERVATION_KIND if preservation else "rcat.anyflip.stage.rotation_snapshot")
            or receipt["application"] != APP or receipt["environment"] != "staging"
            or receipt["source_commit"] != before["source_commit"]
            or receipt["image_id"] != before["image_id"] or receipt["scratch_restored"] is not True
            or type(receipt["bytes"]) is not int or not 0 <= receipt["bytes"] <= DATA_LIMIT
            or not isinstance(receipt["data_sha256"], str)
            or not DIGEST.fullmatch(receipt["data_sha256"])):
        raise RotationRefused("exact current-baseline scratch-restore receipt required")
    if preservation:
        request = _read(SLOT / "checkpoint-intent.json")
        attempt = _read(RECOVERY / "checkpoint-attempt.json")
        if (receipt["prior_idle_verified"] is not False or receipt["prior_in_memory_work"] != "unknown"
                or not _valid_stop_marker(receipt["stopped_epoch"])
                or receipt["rotation_inputs_sha256"] != intent["rotation_inputs_sha256"]
                or receipt["checkpoint_intent_sha256"] != _digest(request)
                or set(request) != {"schema_version", "kind", "application", "environment",
                                    "rotation_inputs_sha256", "scratch_volume", "scratch_created_at",
                                    "maintenance", "prior_work_acknowledgement"}
                or request.get("kind") != PRESERVATION_INTENT_KIND
                or request.get("scratch_volume") != SCRATCH_VOLUME
                or not isinstance(request.get("scratch_created_at"), str)
                or not 1 <= len(request["scratch_created_at"]) <= 64
                or type(request.get("schema_version")) is not int or request["schema_version"] != 1
                or request.get("prior_work_acknowledgement") != PRESERVATION_ACK
                or request.get("rotation_inputs_sha256") != intent["rotation_inputs_sha256"]
                or request.get("maintenance") != MAINTENANCE
                or request.get("application") != APP or request.get("environment") != "staging"
                or _digest(attempt) != _digest({
                    "kind": PRESERVATION_ATTEMPT_KIND, "schema_version": 1,
                    "checkpoint_intent_sha256": receipt["checkpoint_intent_sha256"],
                    "rotation_inputs_sha256": receipt["rotation_inputs_sha256"],
                    "source_commit": receipt["source_commit"], "image_id": receipt["image_id"],
                    "data_sha256": receipt["data_sha256"], "bytes": receipt["bytes"],
                    "scratch_volume": request.get("scratch_volume"),
                    "scratch_created_at": request.get("scratch_created_at"),
                    "prior_idle_verified": False, "prior_in_memory_work": "unknown",
                    "stopped_epoch": receipt["stopped_epoch"]})):
            raise RotationRefused("unknown-work preservation custody differs")
    if _data_receipt(RECOVERY / "data") != (receipt["data_sha256"], receipt["bytes"]):
        raise RotationRefused("protected recovery bytes differ from restored receipt")
    return receipt


def _preserved_scratch_ready(fixed, receipt):
    # Recheck through the fixed independently provisioned local scratch volume.
    # Must never read a scratch tree mounted by any other container.
    request = _read(SLOT / "checkpoint-intent.json")
    if _digest(request) != receipt["checkpoint_intent_sha256"]:
        raise RotationRefused("protected preservation scratch intent changed")
    scratch = _scratch_volume(fixed, request)
    identity = scratch.stat()
    if (_data_receipt(scratch) != (receipt["data_sha256"], receipt["bytes"])
            or _scratch_volume(fixed, request) != scratch
            or (identity.st_dev, identity.st_ino) != (scratch.stat().st_dev, scratch.stat().st_ino)):
        raise RotationRefused("protected scratch restoration changed")


def _unchanged_data(fixed, allowed, receipt):
    # Must be called only on a stopped, uniquely identified volume mounter
    # (or none if Compose failed partway through recreation).
    state = _stage(fixed, allowed, running=False, missing=True)
    if state is not None and state[1] is not False:
        raise RotationRefused("refuse to read live Stage volume for recovery")
    volume = _volume(fixed)
    if _data_receipt(volume) != (receipt["data_sha256"], receipt["bytes"]):
        raise RotationRefused("Stage volume changed; data restore requires operator")
    if _stage(fixed, allowed, running=False, missing=True) != state:
        raise RotationRefused("Stage volume mounter changed during verification")

def _context(helpers):
    fixed, snap, pair_verifier = helpers
    intent, pair = _intent(pair_verifier)
    if _read(SLOT / "artifact-verification.json") != _receipt_for(intent, pair):
        raise RotationRefused("strict local artifact-verification receipt missing or stale")
    _host(fixed)
    before, after = pair["from"], pair["to"]
    receipt = _backup(fixed, snap, intent, before)
    facts = ({"baseline_state": "preserved-stopped", "prior_idle_verified": False,
              "prior_in_memory_work": "unknown"} if receipt.get("kind") == PRESERVATION_KIND else {})
    operation = {**facts, "schema_version": 1, "kind": "rcat.anyflip.stage.rotation_operation",
                 "application": APP, "environment": "staging",
                 "intent_sha256": _digest(intent), "rotation_inputs_sha256": _digest(pair),
                 "compose_sha256": COMPOSE_DIGEST, "backup_receipt_sha256": _digest(receipt),
                 "backup_data_sha256": receipt["data_sha256"],
                 "from": before, "to": after}
    return operation, receipt


def _no_attempt():
    if any(p.exists() or p.is_symlink() for p in (SLOT / "attempt.json", SLOT / "result.json")):
        raise RotationRefused("prior Stage attempt requires explicit reconciliation and slot rotation")


def _ready(helpers, context):
    fixed, snap, verifier = helpers
    op, receipt = context
    preservation = receipt.get("kind") == PRESERVATION_KIND
    if preservation:
        _preserved_scratch_ready(fixed, receipt)
        _stopped_ready(fixed, op["from"], receipt)
    else:
        _stage(fixed, [op["from"]])
    _image(fixed, op["from"], strict=not verifier._historical_baseline(op["from"]))
    _image(fixed, op["to"], strict=True)
    if not preservation:
        _idle(fixed)
    _volume(fixed)


def _stopped_ready(fixed, before, receipt):
    if _stop_marker(fixed, before) != receipt["stopped_epoch"]:
        raise RotationRefused("preserved stopped baseline epoch changed; operator reconciliation required")
    _unchanged_data(fixed, [before], receipt)
    if _stop_marker(fixed, before) != receipt["stopped_epoch"]:
        raise RotationRefused("preserved stopped baseline restarted during verification")


def preflight():
    """Trusted root caller: read-only result; not an approval or import."""
    helpers = _helpers()
    with _rotation_lock():
        return _preflight(helpers)


def _preflight(helpers):
    _no_attempt()
    context = _context(helpers)
    _ready(helpers, context)
    if _context(helpers) != context:
        raise RotationRefused("protected Stage slot changed during preflight")
    _no_attempt()
    op, receipt = context
    facts = ({"baseline_state": "preserved-stopped", "prior_idle_verified": False,
              "prior_in_memory_work": "unknown"} if receipt.get("kind") == PRESERVATION_KIND else {})
    return {**facts, "kind": "rcat.anyflip.stage.rotation_preflight", "status": "ready",
            "application": APP, "environment": "staging", "operation": op,
            "rotation_operation_digest": _digest(op), "production_execution_enabled": False,
            "staging_execution_enabled": False}


def approval_plan(preflight_result, issue_number):
    """Future trusted runner binds real Issue ID using existing v2 plan schema."""
    if (type(issue_number) is not int or issue_number <= 0
            or preflight_result != preflight()):
        raise RotationRefused("exact current root preflight required")
    operation = preflight_result["operation"]
    envelope = {"kind": "rcat.anyflip.stage.rotation_approval", "schema_version": 1,
                "rotation_operation_digest": _digest(operation),
                "request_issue_number": issue_number}
    return {"schema_version": 2, "application": APP, "repository": REPO,
            "environment": "staging", "source_commit": operation["to"]["source_commit"],
            "artifact_set_digest": _digest(envelope), "requested_by_id": 48784420,
            "execution_enabled": False}


def _approval(op, approval, replay):
    if not isinstance(approval, dict) or not isinstance(replay, dict):
        raise RotationRefused("independently audited one-use approval required")
    issue, comment = approval.get("github_issue_number"), approval.get("github_comment_id")
    plan_hash = approval.get("plan_sha256")
    envelope = {"kind": "rcat.anyflip.stage.rotation_approval", "schema_version": 1,
                "rotation_operation_digest": _digest(op), "request_issue_number": issue}
    plan = {"application": APP, "repository": REPO, "environment": "staging",
            "source_commit": op["to"]["source_commit"], "artifact_set_digest": _digest(envelope),
            "requested_by_id": 48784420, "schema_version": 2}
    try:
        expires = datetime.fromisoformat(approval["expires_at_utc"].replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        live = expires.tzinfo is not None and now < expires <= now + timedelta(minutes=30)
    except (ValueError, KeyError, AttributeError, TypeError):
        live = False
    if (not live or approval.get("provenance") != "fetched_via_authenticated_private_github_api"
            or approval.get("approval_evidence_status") != "structurally_valid"
            or approval.get("identity_separated") is not True
            or approval.get("approver_actor_id") != 48784420
            or approval.get("executor_actor_id") != 354878936
            or type(issue) is not int or issue <= 0 or type(comment) is not int or comment <= 0
            or not isinstance(plan_hash, str) or not HEX.fullmatch(plan_hash)
            or plan_hash != _digest(plan)[7:]
            or approval.get("rotation_operation_digest") != _digest(op)
            or replay.get("approval_recorded_once") is not True
            or replay.get("github_comment_id") != comment or replay.get("plan_sha256") != plan_hash
            or replay.get("rotation_operation_digest") != _digest(op)):
        raise RotationRefused("fresh independently authenticated issue-bound replay evidence required")
    return {"github_issue_number": issue, "github_comment_id": comment, "plan_sha256": plan_hash}


def _compose(fixed, action, entry):
    prefix = ["compose", "--project-name", fixed.PROJECT, "--project-directory",
              str(fixed.COMPOSE.parent), "--env-file", "/dev/null", "-f", str(fixed.COMPOSE)]
    if action == "start":
        args = ["up", "--detach", "--no-build", "--no-deps", "--pull", "never",
                "--force-recreate", "anyflip-web"]
    elif action == "stop":
        args = ["stop", "anyflip-web"]
    else:
        raise RotationRefused("unreviewed Stage action")
    _docker(fixed, prefix + args, image=_tag(entry))


def _stop_known(helpers, op):
    fixed, _, _ = helpers
    _host(fixed)
    known = _stage(fixed, [op["from"], op["to"]], running=False, missing=True)
    if known is not None and known[1] is True:
        _compose(fixed, "stop", op["from"])
        stopped = _stage(fixed, [op["from"], op["to"]], running=False, missing=True)
        if stopped is not None and stopped[1] is not False:
            raise RotationRefused("could not prove isolated Stage stopped")


def _stop_preservation_candidate(helpers, op):
    fixed, _, _ = helpers
    _host(fixed)
    known = _stage(fixed, [op["to"]], running=False, missing=True)
    if known is not None and known[1] is True:
        _compose(fixed, "stop", op["to"])
        stopped = _stage(fixed, [op["to"]], running=False, missing=True)
        if stopped is not None and stopped[1] is not False:
            raise RotationRefused("could not prove failed candidate stopped")


def _recover(helpers, context):
    fixed, snap, verifier = helpers
    op, previous = context
    # If the protected lock changed, never use a changed plan for recovery.
    if _context(helpers) != context:
        raise RotationRefused("protected Stage slot changed; operator recovery required")
    _stop_known(helpers, op)
    # Once frozen, prove no mutation of data before allowing old-image restart.
    _unchanged_data(fixed, [op["from"], op["to"]], previous)
    _image(fixed, op["from"], strict=not verifier._historical_baseline(op["from"]))
    _compose(fixed, "start", op["from"])
    _stage(fixed, [op["from"]])
    _idle(fixed)


def switch_with_authenticated_approval(*, approval, replay):
    """Internal, not a CLI. Only future trusted independently audited runner.

    Caller owns authenticated GitHub and durable ledger consumption and must
    carry the audited expiry. This module does NOT authenticate arbitrary JSON.
    """
    helpers = _helpers()
    with _rotation_lock():
        return _switch_locked(helpers, approval, replay)


def _switch_locked(helpers, approval, replay):
    fixed, snap, verifier = helpers
    _no_attempt()
    context = _context(helpers)
    op, previous = context
    preservation = previous.get("kind") == PRESERVATION_KIND
    auth = _approval(op, approval, replay)
    _ready(helpers, context)
    if _context(helpers) != context:
        raise RotationRefused("protected Stage slot changed before attempt")
    _no_attempt()
    attempt = {"kind": "rcat.anyflip.stage.rotation_attempt", "schema_version": 1,
               "rotation_operation_digest": _digest(op), **auth}
    _write_once(SLOT / "attempt.json", attempt)
    # Close the preflight/consume gap; a failed check leaves the consumed
    # attempt intact and never invokes any Compose operation.
    if _context(helpers) != context or _approval(op, approval, replay) != auth:
        raise RotationRefused("protected Stage operation or approval changed")
    _ready(helpers, context)
    if _approval(op, approval, replay) != auth:
        raise RotationRefused("approval expired before activation transaction")
    facts = ({"baseline_state": "preserved-stopped", "prior_idle_verified": False,
              "prior_in_memory_work": "unknown"} if preservation else {})
    base_result = {**facts, "kind": "rcat.anyflip.stage.rotation_result", "schema_version": 1,
                   "application": APP, "environment": "staging",
                   "rotation_operation_digest": _digest(op), **auth,
                   "from_image_id": op["from"]["image_id"], "to_image_id": op["to"]["image_id"],
                   "production_execution_enabled": False}
    activation_attempted = False
    try:
        if preservation:
            _stopped_ready(fixed, op["from"], previous)
        else:
            _compose(fixed, "stop", op["from"])
            stopped = _stage(fixed, [op["from"]], running=False)
            if stopped[1] is not False:
                raise RotationRefused("could not prove original Stage stopped")
            _unchanged_data(fixed, [op["from"]], previous)
        if _context(helpers) != context or _approval(op, approval, replay) != auth:
            raise RotationRefused("protected operation changed before activation")
        _image(fixed, op["to"], strict=True)
        if preservation:
            _preserved_scratch_ready(fixed, previous)
            _stopped_ready(fixed, op["from"], previous)
        if _approval(op, approval, replay) != auth:
            raise RotationRefused("approval expired before activation")
        activation_attempted = True
        _compose(fixed, "start", op["to"])
        _stage(fixed, [op["to"]])
        _idle(fixed)
        if _context(helpers) != context:
            raise RotationRefused("protected Stage operation changed during switch")
        result = {**base_result, "status": "stage_rotation_passed",
                  "running_identity_verified": True, "health_verified": True}
    except Exception:
        # Never touch data or a foreign/ambiguous container. A failed restore
        # leaves an operator-visible attempt; no auto retry or slot rotation.
        if preservation:
            # Before this candidate activation no Compose action is needed.
            # After an attempted cold start only stop an exactly identified
            # candidate. Never restart the old application or overwrite data.
            if activation_attempted:
                try:
                    if _context(helpers) == context:
                        _stop_preservation_candidate(helpers, op)
                except Exception:
                    pass
            status = "failed_operator_recovery_required"
        else:
            try:
                _recover(helpers, context)
                status = "failed_previous_image_restored"
            except Exception:
                try:
                    _stop_known(helpers, op)
                except Exception:
                    pass
                status = "failed_operator_recovery_required"
        try:
            _write_once(SLOT / "result.json", {**base_result, "status": status,
                                                "running_identity_verified": False,
                                                "health_verified": False})
        except (OSError, ValueError):
            pass
        raise RotationRefused("Stage rotation failed; do not replay; review protected attempt") from None
    # A result-publication failure is not a reason to restart a known healthy
    # candidate. Keep the consumed attempt blocked for operator reconciliation.
    _write_once(SLOT / "result.json", result)
    return result



# Separate future one-candidate authority. No manual approval is manufactured.
# These paths are fixed; no Issue, caller JSON or environment selects them.
BOUNDED_BASELINE = {
    "filename": "anyflip-web_v0.2.0-rc.117_linux_amd64.docker.tar",
    "source_commit": "51f7a5df819e3345680a5c3815eb1fd7ac25dcea",
    "archive_digest": "sha256:9356447885cb7a417dbdfa4df2dc622857f93fd4f49128391370ef1cd95bbcee",
    "image_id": "sha256:75055eb5adfe2ed91e9a035de50f7ea5dda48844b20aa866e8c01a389dc52597",
}
BOUNDED_POLICY = Path("/etc/rcat-staging/anyflip-bounded-rotation.json")
L3_PARENT = Path("/etc/rcat-stage-exec/l3-intake.json")
L3_COMPANION = L3_PARENT.with_name("l3-discovery-window.json")
L3_ROOT = Path("/var/lib/rcat-stage-intake")
BOUNDED_PREFIX = "anyflip-bounded-" + BOUNDED_BASELINE["source_commit"]
BOUNDED_COLD_KIND = "rcat.anyflip.stage.bounded-stopped-rotation.v2"


SUCCESSOR_CONTRACT = True
ANCHOR = dict(BOUNDED_BASELINE)
ANCHOR_SLOT = SLOT
RECOVERY_CONTRACT = True
RECOVERY_SOURCE = "d668eec2e5c148fb71b2a1de827b999c6b7aefe3"
RECOVERY_TREE = "a3f4dd47ded0dd46f5c6f9f17485141471e572c8"
RECOVERY_BRIDGE = "febd8fce1154f71be3b7612ac755c402f9e03a11"
RECOVERY_BRIDGE_TREE = "df47f3ab8d2a5d8a0864247064d9d7734437dd22"
RECOVERY_ARCHIVE = "sha256:3f29d77670ab83e9fbc9fdee7882e07a318e10931c94a30da539df426eed5043"
RECOVERY_IMAGE = "sha256:cdc4aa190e13f6c5ea04dbac47edfccb36d65060f5bedca30f2e3b79dc50b5ae"
RECOVERY_WRAPPER = "sha256:35e46b9eec7ef4dfde5f533476b3811117e5c628eef048dc8732fbb7b77695d7"
RECOVERY_KIND = "rcat.anyflip.stage.bounded-precheckpoint-recovery.v1"
FORWARD_RECOVERY_CONTRACT = True
FORWARD_REISSUE_CONTRACT = True
TERMINAL_RECOVERY_CONTRACT = True
TERMINAL_RECOVERY = "recovery3"
RC119_CONTINUATION_CONTRACT = True
RC119_CONTINUATION = "rc119-continuation"
RC119_CONTINUATION_KIND = "rcat.anyflip.stage.rc119-continuation.v1"
RC119_DIAGNOSTIC_ATTEMPT = "sha256:b2806c4036091e37a3bb44872d0b7f1fed637f8cf5bad007a3316439712ca2ef"
RC119_R3_GRANT = "sha256:36d8eb69d1208c6206281da5fdb2e96df5a7442fd6a8d23a79411338637eadca"
TERMINAL_RECOVERY_KIND = "rcat.anyflip.stage.bounded-terminal-recovery.v1"
FORWARD_REISSUE_KIND = "rcat.anyflip.stage.recovery2-reissue.v1"
FORWARD_RECOVERY_KIND = "rcat.anyflip.stage.bounded-precheckpoint-forward-recovery.v1"


def _recovery_suffix(recovery, forward=False):
    if forward == RC119_CONTINUATION:
        _bounded_require(recovery is True)
        return "-rc119-continuation"
    if forward == TERMINAL_RECOVERY:
        _bounded_require(recovery is True)
        return "-recovery3"
    _bounded_require(type(forward) is bool and (not forward or recovery))
    return "-recovery2" if forward else ("-recovery1" if recovery else "")


def _recovery_journal(recovery, forward=False):
    return _recovery_suffix(recovery, forward).replace("-", ".", 1)
RECOVERY_SCRATCH_CREATED = "2026-12-17T19:40:42+07:00"


def _rc_number(entry):
    version = re.fullmatch(r"anyflip-web_v0[.]2[.]0-rc[.]([1-9][0-9]{0,8})_linux_amd64[.]docker[.]tar",
                           entry["filename"])
    _bounded_require(version is not None)
    return int(version[1])


def _accepted_baseline(*, handoff_lineage=None):
    """Follow protected, independently reported results only. Never infer success from a slot."""
    entry, slot = ANCHOR, ANCHOR_SLOT
    seen, reports = {entry["source_commit"]}, set()
    _protected_dir(BOUNDED_POLICY.parent, private=True)
    while True:
        prefix = "anyflip-bounded-" + entry["source_commit"]
        accepted = BOUNDED_POLICY.with_name(prefix + ".accepted.json")
        settled_recoveries = ([(choice, bounded_recovery_paths(forward=choice)[3])
                               for choice in (False, True, TERMINAL_RECOVERY, RC119_CONTINUATION)
                               if os.path.lexists(bounded_recovery_paths(forward=choice)[3])]
                              if entry == ANCHOR else [])
        recovery = bool(settled_recoveries)
        forward = settled_recoveries[0][0] if recovery else False
        if recovery:
            _bounded_require(len(settled_recoveries) == 1 and not os.path.lexists(accepted))
            accepted = settled_recoveries[0][1]
        if not os.path.lexists(accepted):
            return entry, slot, prefix
        journal_prefix = prefix + _recovery_journal(recovery, forward)
        marker = accepted.with_name(journal_prefix + ".native-attempt.json")
        reservation = _read(marker)
        result = _read(accepted.with_name(journal_prefix + ".native-result.json"))
        if recovery:
            _recovery_history(reservation, result, forward=forward)
        else:
            _bounded_require("recovery" not in reservation and "recovery" not in result)
        ack = _read(accepted)
        candidate = reservation["candidate"]
        source = candidate["source_commit"]
        _bounded_require(reservation["kind"] == "rcat.anyflip.stage.bounded-native-attempt.v1"
                         and candidate["execution_authorized"] is True
                         and re.fullmatch(r"[0-9a-f]{40}", source)
                         and source != "0"*40 and source not in seen
                         and result["kind"] == "rcat.anyflip.stage.bounded-native-result.v1"
                         and result["reservation_sha256"] == _digest(reservation)
                         and result["status"] == "stage_rotation_passed"
                         and result["source_commit"] == source and result["image_id"] == candidate["image_id"]
                         and result["running_identity_verified"] is True and result["health_verified"] is True
                         and result["production_execution_enabled"] is False
                         and result["independent_runtime_verification"] is False
                         and result["prior_idle_verified"] is False and result["prior_in_memory_work"] == "unknown"
                         and set(ack) == {"comment_id", "receipt"} and type(ack["comment_id"]) is int
                         and ack["comment_id"] > 0 and ack["comment_id"] not in reports
                         and _digest(ack["receipt"]) == _digest(dict(result, independent_runtime_verification=True,
                             stage_app_actor_id=354878936, target="anyflip-downloader")))
        slot = ANCHOR_SLOT.parent / (prefix + "-" + source + _recovery_suffix(recovery, forward))
        gen = reservation["generation"]
        _bounded_require(gen["slot"] == str(slot) and gen["reservation"] == str(marker))
        _protected_dir(slot, private=True)
        _protected_dir(slot / "inputs", private=True)
        pair = _read(slot / "inputs/rotation.json")
        after = {"filename": "anyflip-web_" + candidate["version"] + "_linux_amd64.docker.tar",
                 "source_commit": source, "archive_digest": candidate["archive_digest"],
                 "image_id": candidate["image_id"]}
        _bounded_require(_rc_number(after) > _rc_number(entry)
                         and all(re.fullmatch(r"sha256:[0-9a-f]{64}", after[k]) and after[k] != entry[k]
                                 for k in ("archive_digest","image_id"))
                         and pair == {"schema_version": 1, "kind": "rcat.anyflip.stage.rotation_inputs",
                                      "application": APP, "environment": "staging", "from": entry, "to": after}
                         and _digest(pair) == reservation["rotation_inputs_sha256"] == gen["rotation_inputs_sha256"])
        if handoff_lineage is not None:
            _bounded_require(type(handoff_lineage) is list and len(handoff_lineage) < 32)
            handoff_lineage.append({"from": entry, "to": after, "candidate": candidate, "recovery": recovery})
        reports.add(ack["comment_id"])
        seen.add(source)
        entry = after


def _bounded_require(condition):
    if not condition:
        raise RotationRefused("bounded AnyFlip policy or custody differs")


def _bounded_utc(value):
    _bounded_require(type(value) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value))
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise RotationRefused("invalid bounded timestamp") from None


def _bounded_raw(path, *, mode=0o600, limit=16384):
    _protected_dir(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        _bounded_require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
                         and stat.S_IMODE(st.st_mode) in (mode if isinstance(mode, tuple) else (mode,))
                         and 0 < st.st_size <= limit)
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        _bounded_require(len(raw) == st.st_size and
                         (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) ==
                         (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns))
    return raw


def _bounded_json(raw):
    obj = json.loads(raw, object_pairs_hook=_unique,
                     parse_constant=lambda _: (_ for _ in ()).throw(RotationRefused("non-JSON value")))
    _bounded_require(type(obj) is dict)
    return obj


def _bounded_hash(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


# Private, in-process only. The hash-checked Control caller independently
# verifies protected authority, the exact Git edge and signed custody.
REVIEWED_WEB_BOOTSTRAP_BASE = "c68efef0ca3a21ab929803ebab2e3d69f717c1e1"


def _reviewed_web_cold_binding(policy, companion, binding):
    if (type(binding) is not tuple or len(binding) != 5
            or COMPOSE_DIGEST != HANDOFF_COMPOSE_DIGEST
            or BOUNDED_BASELINE == ANCHOR
            or BOUNDED_BASELINE["source_commit"] != REVIEWED_WEB_BOOTSTRAP_BASE
            or policy.get("kind") != BOUNDED_COLD_KIND
            or policy.get("execution_authorized") is not True
            or not _valid_stop_marker(policy.get("stopped_epoch"))):
        return False
    pending = companion.get("pending")
    enrollment = pending.get("anyflip") if type(pending) is dict else None
    return type(enrollment) is dict and binding == (
        REVIEWED_WEB_BOOTSTRAP_BASE, policy.get("bridge"), enrollment.get("source"),
        enrollment.get("tree"), policy.get("authority_digest"))


def _bounded_candidate(policy_raw, parent_raw, companion_raw, attempt_raw, resolved_raw,
                       receipt_raw, machine_id, now, *, reviewed_web_bootstrap=None):
    """Pure validation of the independently enrolled policy and existing L3 receipt.

    Not an execution or import grant. The artifact bytes and native slot must
    be independently checked before any future one-use transaction.
    """
    p, parent, comp, attempt, resolved, receipt = map(_bounded_json, (
        policy_raw, parent_raw, companion_raw, attempt_raw, resolved_raw, receipt_raw))
    keys = {"kind", "enabled", "machine_id", "baseline", "bridge", "version",
            "authority_digest", "issued_at", "expires_at", "maintenance"}
    cold = p.get("kind") == BOUNDED_COLD_KIND
    if cold:
        keys |= {"stopped_epoch", "prior_work_acknowledgement"}
        # Existing v2 preflight policies remain read-only. Only an explicitly
        # enrolled root-local grant can authorize the native transaction.
        if "execution_authorized" in p:
            keys.add("execution_authorized")
            _bounded_require(p["execution_authorized"] is True)
        _bounded_require(_valid_stop_marker(p.get("stopped_epoch"))
                         and p.get("prior_work_acknowledgement") == PRESERVATION_ACK)
    _bounded_require(set(p) == keys and p["kind"] in (
                         "rcat.anyflip.stage.bounded-rotation.v1", BOUNDED_COLD_KIND)
                     and p["enabled"] is True and p["machine_id"] == machine_id
                     and type(machine_id) is str and re.fullmatch(r"[0-9a-f]{32}", machine_id)
                     and machine_id != "0" * 32 and p["baseline"] == BOUNDED_BASELINE
                     and p["maintenance"] == MAINTENANCE
                     and type(p["bridge"]) is str and re.fullmatch(r"[0-9a-f]{40}", p["bridge"])
                     and p["bridge"] != "0" * 40
                     and ((p["bridge"] == BOUNDED_BASELINE["source_commit"]) == (BOUNDED_BASELINE != ANCHOR)
                          or (BOUNDED_BASELINE["source_commit"] == RECOVERY_SOURCE
                              and BOUNDED_BASELINE != ANCHOR
                              and _recovery_accepted())
                          or _reviewed_web_cold_binding(p, comp, reviewed_web_bootstrap))
                     and type(p["version"]) is str
                     and re.fullmatch(r"v0[.]2[.]0-rc[.][1-9][0-9]{0,8}", p["version"])
                     and int(p["version"].rsplit(".", 1)[1]) > _rc_number(BOUNDED_BASELINE)
                     and p["authority_digest"] == _bounded_hash(companion_raw))
    _bounded_require(set(parent) == {"kind", "enabled", "issued_at", "expires_at", "pending"}
                     and parent["kind"] == "rcat.stage.l3.intake.v1" and parent["enabled"] is True
                     and type(parent["pending"]) is dict and set(parent["pending"]) <= {"radio", "anyflip"}
                     and "anyflip" not in parent["pending"]
                     and set(comp) == {"kind", "intake_policy_digest", "issued_at", "expires_at", "pending"}
                     and comp["kind"] == "rcat.stage.l3.bounded-pilot.v1"
                     and comp["intake_policy_digest"] == _bounded_hash(parent_raw)
                     and type(comp["pending"]) is dict and set(comp["pending"]) <= {"radio", "anyflip"}
                     and not set(comp["pending"]) & set(parent["pending"]))
    start, end = _bounded_utc(p["issued_at"]), _bounded_utc(p["expires_at"])
    ps, pe = _bounded_utc(parent["issued_at"]), _bounded_utc(parent["expires_at"])
    cs, ce = _bounded_utc(comp["issued_at"]), _bounded_utc(comp["expires_at"])
    _bounded_require(ps <= cs <= start <= now < end <= ce <= pe
                     and pe <= ps + timedelta(days=30)
                     and ce <= cs + timedelta(days=30) and end <= start + timedelta(days=30))
    enrollment = comp["pending"].get("anyflip")
    required = {"baseline", "bridge", "version", "anyflip_verifier"}
    _bounded_require(type(enrollment) is dict
                     and set(enrollment) in (required, required | {"source", "tree"})
                     and enrollment["baseline"] == BOUNDED_BASELINE["source_commit"]
                     and enrollment["bridge"] == p["bridge"] and enrollment["version"] == p["version"]
                     and type(enrollment["anyflip_verifier"]) is str
                     and 0 < len(enrollment["anyflip_verifier"]) <= 512
                     and Path(enrollment["anyflip_verifier"]).is_absolute()
                     and ".." not in Path(enrollment["anyflip_verifier"]).parts)
    # The shared intake verifies the complete tree against main before recording
    # custody. Bind that root-owned enrollment through authority_digest and
    # require the same source in custody, receipt and the native archive.
    if BOUNDED_BASELINE != ANCHOR:
        _bounded_require("source" in enrollment and p["kind"] == BOUNDED_COLD_KIND
                         and p.get("execution_authorized") is True)
    exact_source = enrollment.get("source")
    if "source" in enrollment:
        _bounded_require(all(type(enrollment[k]) is str
                             and re.fullmatch(r"[0-9a-f]{40}", enrollment[k])
                             and enrollment[k] != "0" * 40 for k in ("source", "tree")))
    _bounded_require(set(resolved) == {"kind", "authority_digest", "pins", "deployment_executed"}
                     and resolved["kind"] == "rcat.stage.l3.bounded-custody.v1"
                     and resolved["authority_digest"] == p["authority_digest"]
                     and resolved["deployment_executed"] is False)
    pin = resolved["pins"]
    _bounded_require(type(pin) is dict and set(pin) == {"source", "run_id", "artifact_id",
                     "wrapper_digest", "subject_digest", "event", "version", "image_id", "anyflip_verifier"}
                     and pin["event"] == "push" and pin["version"] == p["version"]
                     and pin["anyflip_verifier"] == enrollment["anyflip_verifier"]
                     and type(pin["source"]) is str and re.fullmatch(r"[0-9a-f]{40}", pin["source"])
                     and pin["source"] not in ("0" * 40, p["bridge"], BOUNDED_BASELINE["source_commit"])
                     and (exact_source is None or pin["source"] == exact_source)
                     and all(type(pin[k]) is int and pin[k] > 0 for k in ("run_id", "artifact_id"))
                     and all(type(pin[k]) is str and DIGEST.fullmatch(pin[k])
                             and pin[k] != "sha256:" + "0" * 64
                             for k in ("wrapper_digest", "subject_digest", "image_id"))
                     and pin["subject_digest"] != BOUNDED_BASELINE["archive_digest"]
                     and pin["image_id"] != BOUNDED_BASELINE["image_id"]
                     and attempt == {"authority_digest": p["authority_digest"], "source": pin["source"]})
    _bounded_require(set(receipt) == {"kind", "target", "pins_digest", "source", "run_id",
                     "artifact_id", "subject_digest", "bundle_digest", "deployment_executed"}
                     and receipt == {"kind": "rcat.stage.l3.custody.v1", "target": "anyflip",
                                     "pins_digest": _digest(pin), "source": pin["source"],
                                     "run_id": pin["run_id"], "artifact_id": pin["artifact_id"],
                                     "subject_digest": pin["subject_digest"],
                                     "bundle_digest": receipt["bundle_digest"], "deployment_executed": False}
                     and receipt["deployment_executed"] is False
                     and type(receipt["run_id"]) is int and type(receipt["artifact_id"]) is int
                     and type(receipt["bundle_digest"]) is str and DIGEST.fullmatch(receipt["bundle_digest"])
                     and receipt["bundle_digest"] != "sha256:" + "0" * 64)
    cold_facts = ({"stopped_epoch": p["stopped_epoch"], "prior_idle_verified": False,
                   "prior_in_memory_work": "unknown"} if cold else {})
    if cold and p.get("execution_authorized") is True:
        cold_facts["execution_authorized"] = True
    return {**cold_facts, "policy_digest": _bounded_hash(policy_raw), "authority_digest": p["authority_digest"],
            "pins_digest": _digest(pin), "source_commit": pin["source"],
            "archive_digest": pin["subject_digest"], "image_id": pin["image_id"],
            "version": pin["version"], "bundle_digest": receipt["bundle_digest"]}


def _bounded_verified_archive(custody, candidate, verifier):
    # Existing L3 custody is immutable/root-protected; the existing native
    # verifier freezes the archive bytes and checks GitHub's signed subject,
    # push certificate identity, OCI graph and exact image ID again.
    _protected_dir(custody, private=True)
    name = "anyflip-web_" + candidate["version"] + "_linux_amd64.docker.tar"
    archive, bundle = custody / name, custody / "bundle.jsonl"
    _bounded_require({p.name for p in custody.iterdir()} == {name, "bundle.jsonl", "receipt.json"})
    _protected_file(archive, 0o600)
    before = archive.lstat()
    _bounded_require(0 < before.st_size <= 1024 ** 3)
    bundle_raw = _bounded_raw(bundle, limit=1024 ** 2)
    _bounded_require(_bounded_hash(bundle_raw) == candidate["bundle_digest"])
    result = verifier.archive_verifier.verify_archive(
        archive, candidate["source_commit"], candidate["archive_digest"], candidate["image_id"],
        require_svelte_only=True, protected_offline_bundle=bundle, expected_event="push")
    _bounded_require(result == {"status": "signed_staging_archive_verified",
        "source_commit": candidate["source_commit"], "archive_digest": candidate["archive_digest"],
        "image_id": candidate["image_id"], "production_execution_enabled": False,
        "docker_image_loaded": False}
        and result["production_execution_enabled"] is False and result["docker_image_loaded"] is False)
    after = archive.lstat()
    _bounded_require((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                     == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                     and _bounded_raw(bundle, limit=1024 ** 2) == bundle_raw)
    return result


def _bounded_signed_pair(candidate, verifier):
    """Read exact old signed bytes, never reuse its consumed authority or receipt.

    The fixed historical slot is a read-only input location. No provisioning,
    movement, deletion, import, or runtime permission is performed here.
    """
    _protected_dir(SLOT, private=True)
    inputs = SLOT / "inputs"
    _protected_dir(inputs, private=True)
    before = dict(BOUNDED_BASELINE)
    prior_event = "workflow_dispatch" if before == ANCHOR else "push"
    after = {"filename": "anyflip-web_" + candidate["version"] + "_linux_amd64.docker.tar",
             "source_commit": candidate["source_commit"], "archive_digest": candidate["archive_digest"],
             "image_id": candidate["image_id"]}
    _bounded_require(all(before[k] != after[k] for k in verifier.ARTIFACT_KEYS)
                     and verifier._archive_entry(before) == before
                     and verifier._archive_entry(after) == after
                     and not verifier._historical_baseline(after))
    archive = inputs / before["filename"]
    bundle = inputs / (before["filename"] + ".attestation.jsonl")
    _protected_file(archive, 0o600)
    st = archive.lstat()
    _bounded_require(0 < st.st_size <= 1024 ** 3)
    raw = _bounded_raw(bundle, limit=1024 ** 2)
    result = verifier.archive_verifier.verify_archive(
        archive, before["source_commit"], before["archive_digest"], before["image_id"],
        require_svelte_only=True, protected_offline_bundle=bundle, expected_event=prior_event)
    _bounded_require(result == {"status": "signed_staging_archive_verified",
        "source_commit": before["source_commit"], "archive_digest": before["archive_digest"],
        "image_id": before["image_id"], "production_execution_enabled": False,
        "docker_image_loaded": False}
        and result["production_execution_enabled"] is False and result["docker_image_loaded"] is False)
    end = archive.lstat()
    _bounded_require((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                     == (end.st_dev, end.st_ino, end.st_size, end.st_mtime_ns, end.st_ctime_ns)
                     and _bounded_raw(bundle, limit=1024 ** 2) == raw)
    pair = {"schema_version": 1, "kind": verifier.ROTATION_KIND, "application": APP,
            "environment": "staging", "from": before, "to": after}
    return {"rotation_inputs": pair, "rotation_inputs_sha256": _digest(pair),
            "baseline_bundle_digest": _bounded_hash(raw),
            "publication_events": {"from": prior_event, "to": "push"}}


def _bounded_cold_snapshot(fixed, candidate):
    """Observe the exact stopped container and Docker volume boundary.

    No worker/idle claim and no data-tree traversal here. Docker inventory and
    local mount topology cannot rule out every privileged host-side writer.
    """
    expected = candidate.get("stopped_epoch")
    _bounded_require(_valid_stop_marker(expected))
    _bounded_require(_stop_marker(fixed, BOUNDED_BASELINE) == expected)
    source = _volume(fixed)
    _no_mount_below(source)
    st = source.lstat()
    _bounded_require(stat.S_ISDIR(st.st_mode))
    _bounded_require(_stop_marker(fixed, BOUNDED_BASELINE) == expected
                     and _volume(fixed) == source)
    end = source.lstat()
    _bounded_require((st.st_dev, st.st_ino) == (end.st_dev, end.st_ino))
    return {"stopped_epoch": expected, "source_volume": str(source),
            "source_device": st.st_dev, "source_inode": st.st_ino,
            "prior_idle_verified": False, "prior_in_memory_work": "unknown",
            "docker_volume_boundary_observed": True, "exclusive_maintenance_verified": False}


def _bounded_generation(fixed, candidate, pair, *, recovery=False, forward=False):
    """Plan a new candidate-bound generation without provisioning anything.

    The fixed baseline marker is shared by ALL candidate generations, so a
    future transaction cannot reset the one-use limit by changing candidate.
    Historical manual slot/recovery/scratch paths are never selected here.
    """
    source = candidate["source_commit"]
    _bounded_require(type(source) is str and re.fullmatch(r"[0-9a-f]{40}", source)
                     and source not in ("0" * 40, BOUNDED_BASELINE["source_commit"]))
    _bounded_require(pair["rotation_inputs"]["from"] == BOUNDED_BASELINE
                     and pair["rotation_inputs"]["to"]["source_commit"] == source
                     and pair["rotation_inputs_sha256"] == _digest(pair["rotation_inputs"]))
    if recovery or forward:
        _bounded_require(recovery and BOUNDED_BASELINE == ANCHOR and source == RECOVERY_SOURCE)
    suffix = _recovery_suffix(recovery, forward)
    journal = BOUNDED_PREFIX + _recovery_journal(recovery, forward)
    name = BOUNDED_PREFIX + "-" + source + suffix
    slot, snapshot = SLOT.parent / name, RECOVERY.parent / name
    scratch = "rcat-anyflip-stage-bounded-" + source + suffix
    marker = BOUNDED_POLICY.with_name(journal + ".native-attempt.json")
    for parent in (slot.parent, snapshot.parent):
        _protected_dir(parent)
    result = marker.with_name(journal + ".native-result.json")
    _bounded_require(slot != SLOT and snapshot != RECOVERY and scratch != SCRATCH_VOLUME
                     and not any(os.path.lexists(p) for p in (slot, snapshot, marker, result)))
    names = _docker(fixed, ["volume", "ls", "--format", "{{.Name}}"]).splitlines()
    _bounded_require(len(names) == len(set(names)) and scratch not in names)
    return {"slot": str(slot), "recovery": str(snapshot), "scratch_volume": scratch,
            "reservation": str(marker), "rotation_inputs_sha256": pair["rotation_inputs_sha256"],
            "stopped_epoch": candidate["stopped_epoch"], "provisioned": False,
            "checkpoint_executed": False, "staging_execution_enabled": False}



def bounded_preflight():
    """Read-only native preflight. No write, import or activation authority."""
    helpers = _helpers()
    with _rotation_lock():
        report, _ = _bounded_preflight_locked(helpers)
        return report


def _bounded_preflight_locked(helpers, *, reviewed_web_bootstrap=None):
    """Return verified facts and a recheck of the actual enrolled authority.

    Only called while holding the existing outer rotation lock.
    """
    fixed, _, verifier = helpers
    _protected_dir(BOUNDED_POLICY.parent, private=True)
    _protected_dir(L3_PARENT.parent, private=True)
    _protected_dir(L3_ROOT, private=True)
    marker = BOUNDED_POLICY.with_name(BOUNDED_PREFIX + ".native-attempt.json")
    result_path = marker.with_name(BOUNDED_PREFIX + ".native-result.json")
    _bounded_require(not os.path.lexists(marker) and not os.path.lexists(result_path))
    machine = _bounded_raw(Path("/etc/machine-id"), mode=(0o444, 0o644), limit=64).decode("ascii").strip()
    paths = (BOUNDED_POLICY, L3_PARENT, L3_COMPANION, L3_ROOT / (BOUNDED_PREFIX + ".attempt"),
             L3_ROOT / (BOUNDED_PREFIX + ".resolved.json"))
    raws = tuple(_bounded_raw(path) for path in paths)
    pin = _bounded_json(raws[-1])["pins"]
    custody = L3_ROOT / ("anyflip-" + _digest(pin)[7:])
    _protected_dir(custody, private=True)
    receipt = custody / "receipt.json"
    receipt_raw = _bounded_raw(receipt)
    candidate = _bounded_candidate(*raws, receipt_raw, machine, datetime.now(timezone.utc),
                                   reviewed_web_bootstrap=reviewed_web_bootstrap)
    _host(fixed)
    _image(fixed, BOUNDED_BASELINE, strict=True)
    cold = "stopped_epoch" in candidate
    if cold:
        snapshot = _bounded_cold_snapshot(fixed, candidate)
    else:
        stage = _stage(fixed, [BOUNDED_BASELINE])
        _idle(fixed)
        _volume(fixed)
    _bounded_verified_archive(custody, candidate, verifier)
    pair = _bounded_signed_pair(candidate, verifier)
    if cold:
        generation = _bounded_generation(fixed, candidate, pair)
        _bounded_require(_bounded_cold_snapshot(fixed, candidate) == snapshot
                         and _bounded_generation(fixed, candidate, pair) == generation)
    else:
        _idle(fixed)
        _bounded_require(_stage(fixed, [BOUNDED_BASELINE]) == stage)
    def recheck(reservation=None, *, stopped=True):
        _bounded_require(_accepted_baseline() == (BOUNDED_BASELINE, SLOT, BOUNDED_PREFIX))
        _bounded_require((not os.path.lexists(marker) if reservation is None
                          else _read(marker) == reservation)
                         and not os.path.lexists(result_path)
                         and tuple(_bounded_raw(path) for path in paths) == raws
                         and _bounded_raw(receipt) == receipt_raw
                         and _bounded_raw(Path("/etc/machine-id"), mode=(0o444, 0o644), limit=64).decode("ascii").strip() == machine
                         and _bounded_candidate(*raws, receipt_raw, machine,
                                                datetime.now(timezone.utc),
                                                reviewed_web_bootstrap=reviewed_web_bootstrap) == candidate)
        if cold and stopped:
            _bounded_require(_bounded_cold_snapshot(fixed, candidate) == snapshot)

    recheck()
    cold_facts = ({"stopped_snapshot": snapshot, "fresh_generation": generation,
                   "prior_idle_verified": False, "prior_in_memory_work": "unknown"} if cold else {})
    report = {**cold_facts, "kind": "rcat.anyflip.stage.bounded_preflight.v1",
            "status": ("custody_and_stopped_baseline_verified" if cold else
                       "custody_and_current_idle_verified"),
            "candidate": candidate, "signed_pair": pair, "exclusive_maintenance_verified": False,
            "artifact_bytes_verified": True, "staging_execution_enabled": False,
            "production_execution_enabled": False}
    return report, recheck


def _bounded_new_dir(path):
    _protected_dir(path.parent)
    path.mkdir(mode=0o700, exist_ok=False)
    _protected_dir(path, private=True)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _bounded_execute_locked(helpers, report, recheck, *, recovery=None):
    """One stopped-baseline transaction using existing native implementations.

    Caller holds the fixed rotation lock. Root enrollment explicitly attests
    continuing exclusive maintenance/no competing host writers; observation
    of the stopped container cannot establish that external obligation.
    No synthetic issue approval, no historical slot reuse, no automatic retry.
    """
    fixed, _, verifier = helpers
    candidate = report["candidate"]
    _bounded_require(candidate.get("execution_authorized") is True
                     and "stopped_epoch" in candidate
                     and report.get("status") == "custody_and_stopped_baseline_verified")
    signed = report["signed_pair"]
    pair = signed["rotation_inputs"]
    generation = (recovery or {}).get("generation")
    forward = generation if generation in (TERMINAL_RECOVERY, RC119_CONTINUATION) else generation == "recovery2"
    gen = (_bounded_generation(fixed, candidate, signed, recovery=True, forward=forward) if forward else
           _bounded_generation(fixed, candidate, signed, recovery=True) if recovery else
           _bounded_generation(fixed, candidate, signed))
    _bounded_require(gen == report["fresh_generation"])
    marker = Path(gen["reservation"])
    result_path = marker.with_name(BOUNDED_PREFIX + _recovery_journal(bool(recovery), forward) + ".native-result.json")
    reservation = {"kind": "rcat.anyflip.stage.bounded-native-attempt.v1",
                   "candidate": candidate, "rotation_inputs_sha256": _digest(pair),
                   "generation": gen, "prior_idle_verified": False,
                   "prior_in_memory_work": "unknown"}
    if recovery:
        reservation["recovery"] = recovery
    # Load the reviewed native modules into a private module instance; its
    # derived fixed paths never alter the manual caller's module or globals.
    a = _load(CODE / "deploy/staging/anyflip-reusable-stage-adapter.py", "bounded_rotation_generation")
    if COMPOSE_DIGEST == HANDOFF_COMPOSE_DIGEST:
        a._bounded_enable_handoff_compose(fixed, digest=HANDOFF_COMPOSE_DIGEST)
    checkpoint = _load(CODE / "deploy/staging/anyflip-stopped-rotation-checkpoint.py", "bounded_checkpoint")
    importer = _load(CODE / "deploy/staging/anyflip-protected-import-preparation.py", "bounded_import")
    a.SLOT, a.RECOVERY = Path(gen["slot"]), Path(gen["recovery"])
    a.SCRATCH_VOLUME = gen["scratch_volume"]
    recheck()
    _write_once(marker, reservation)
    facts = {"kind": "rcat.anyflip.stage.bounded-native-result.v1",
             "reservation_sha256": _digest(reservation),
             "source_commit": candidate["source_commit"],
             "image_id": candidate["image_id"],
             "prior_idle_verified": False, "prior_in_memory_work": "unknown",
             "independent_runtime_verification": False,
             "production_execution_enabled": False}
    if recovery:
        facts["recovery"] = recovery
    activated = False
    context = None
    phase = "provision_directories"
    try:
        recheck(reservation)
        for directory in (a.SLOT, a.RECOVERY, a.SLOT / "inputs", a.SLOT / "import-preparation"):
            recheck(reservation)
            _bounded_new_dir(directory)
        phase = "copy_signed_inputs"
        custody = L3_ROOT / ("anyflip-" + candidate["pins_digest"][7:])
        for side, source_dir, bundle_name, bundle_digest in (
                ("from", SLOT / "inputs", pair["from"]["filename"] + ".attestation.jsonl",
                 signed["baseline_bundle_digest"]),
                ("to", custody, "bundle.jsonl", candidate["bundle_digest"])):
            entry = pair[side]
            recheck(reservation)
            _protected_dir(source_dir, private=True)
            importer._file(source_dir / entry["filename"], entry["archive_digest"],
                           importer.LIMIT, destination=a.SLOT / "inputs" / entry["filename"])
            importer._file(source_dir / bundle_name, bundle_digest, importer.BUNDLE_LIMIT,
                           destination=a.SLOT / "inputs" / (entry["filename"] + ".attestation.jsonl"))
        a._write_once(a.SLOT / "inputs/rotation.json", pair)
        recheck(reservation)
        phase = "create_scratch"
        scratch = a.SCRATCH_VOLUME
        _bounded_require(scratch not in _docker(fixed, ["volume", "ls", "--format", "{{.Name}}"]).splitlines())
        _bounded_require(_docker(fixed, ["volume", "create", "--driver", "local",
            "--label", "rcat.stage.scratch=" + SCRATCH_LABEL,
            "--label", "rcat.stage.rotation_inputs_sha256=" + _digest(pair), scratch]) == scratch)
        rows = json.loads(_docker(fixed, ["volume", "inspect", scratch]))
        _bounded_require(type(rows) is list and len(rows) == 1
                         and type(rows[0].get("CreatedAt")) is str
                         and 0 < len(rows[0]["CreatedAt"]) <= 64)
        request = {"schema_version": 1, "kind": PRESERVATION_INTENT_KIND,
                   "application": APP, "environment": "staging",
                   "rotation_inputs_sha256": _digest(pair),
                   "scratch_volume": scratch, "scratch_created_at": rows[0]["CreatedAt"],
                   "maintenance": MAINTENANCE, "prior_work_acknowledgement": PRESERVATION_ACK}
        phase = "secure_scratch"
        a._prepare_bounded_scratch(fixed, request, candidate["source_commit"],
                                   lambda: recheck(reservation), recovery=bool(recovery),
                                   **({"forward": forward} if forward else {}))
        phase = "checkpoint_intent"
        a._write_once(a.SLOT / "checkpoint-intent.json", request)
        recheck(reservation)
        phase = "preserve_stopped_data"
        receipt = checkpoint._produce(a, helpers, expected_stopped_epoch=candidate["stopped_epoch"])
        if recovery:
            _bounded_require((receipt["data_sha256"], receipt["bytes"]) ==
                             (recovery["data_sha256"], recovery["data_bytes"]))
        recheck(reservation)
        phase = "prepare_verified_import"
        intent = {"schema_version": 1, "kind": "rcat.anyflip.stage.rotation_intent",
                  "application": APP, "environment": "staging",
                  "rotation_inputs_sha256": _digest(pair), "backup_receipt_sha256": _digest(receipt),
                  "compatibility": COMPATIBILITY, "maintenance": MAINTENANCE,
                  "publication_events": signed["publication_events"]}
        a._write_once(a.SLOT / "intent.json", intent)
        artifact = a._verify_local_artifacts(verifier)
        recheck(reservation)
        a._write_once(a.SLOT / "import-intent.json", {
            "schema_version": 1, "kind": "rcat.anyflip.stage.import_preparation_intent",
            "application": APP, "environment": "staging",
            "rotation_inputs_sha256": _digest(pair), "intent_sha256": _digest(intent),
            "artifact_verification_sha256": _digest(artifact),
            "candidate_archive_digest": candidate["archive_digest"],
            "candidate_bundle_digest": candidate["bundle_digest"], "maintenance": MAINTENANCE})
        plan = importer._prepare(a, verifier)
        recheck(reservation)
        imported = importer._load_prepared(a, helpers, _digest(plan))
        _bounded_require(imported.get("host_image_import_verified") is True)
        recheck(reservation)
        context = a._context(helpers)
        _bounded_require(context[0]["from"] == pair["from"] and context[0]["to"] == pair["to"]
                         and context[1] == receipt and receipt["stopped_epoch"] == candidate["stopped_epoch"])
        a._ready(helpers, context)
        _bounded_require(a._context(helpers) == context)
        recheck(reservation)
        phase = "start_and_verify_candidate"
        activated = True
        a._compose(fixed, "start", pair["to"])
        a._stage(fixed, [pair["to"]])
        a._idle(fixed)
        _bounded_require(a._context(helpers) == context)
        recheck(reservation, stopped=False)
    except Exception as exc:
        # Preserve every partial generation. Only stop a positively identified
        # failed candidate; never restart the old baseline or restore live data.
        if activated and context is not None:
            try:
                if a._context(helpers) == context:
                    a._stop_preservation_candidate(helpers, context[0])
            except Exception:
                pass
        # Fixed identifiers only; exception strings can contain host data or credentials.
        if forward:
            loaded_refusal = getattr(a, "RotationRefused", None)
            policy_refused = isinstance(exc, RotationRefused) or (
                isinstance(loaded_refusal, type) and isinstance(exc, loaded_refusal))
            failure = ("policy_refused" if policy_refused else
                       "local_io" if isinstance(exc, OSError) else
                       "command_failed" if isinstance(exc, subprocess.SubprocessError) else "unexpected")
            facts.update(failure_phase=phase, failure_class=failure)
            if forward in (TERMINAL_RECOVERY, RC119_CONTINUATION) and phase == "secure_scratch":
                guard = getattr(exc, "_scratch_guard_id", None)
                if type(guard) is str and guard in _SCRATCH_GUARDS:
                    facts["failure_guard"] = guard
        _write_once(result_path, {**facts, "status": "failed_operator_recovery_required",
                                  "running_identity_verified": False, "health_verified": False})
        raise RotationRefused("bounded stopped rotation failed; preserve native attempt") from None
    result = {**facts, "status": "stage_rotation_passed",
              "running_identity_verified": True, "health_verified": True}
    if forward:
        result["checkpoint_receipt_sha256"] = _digest(receipt)
    # Publication failure never causes a second native execution.
    _write_once(result_path, result)
    return result


def bounded_recovery_paths(*, forward=False):
    prefix = "anyflip-bounded-" + ANCHOR["source_commit"] + _recovery_journal(True, forward)
    return tuple(BOUNDED_POLICY.with_name(prefix + suffix) for suffix in
                 ("-grant.json", ".native-attempt.json", ".native-result.json", ".accepted.json"))


def _recovery_accepted():
    return any(os.path.lexists(bounded_recovery_paths(forward=forward)[3]) for forward in (False, True, TERMINAL_RECOVERY, RC119_CONTINUATION))


def _failed_recovery_evidence():
    """Read only the exact pre-checkpoint failure; never adopt it as runtime."""
    prefix = "anyflip-bounded-" + ANCHOR["source_commit"]
    marker = BOUNDED_POLICY.with_name(prefix + ".native-attempt.json")
    native_result = marker.with_name(prefix + ".native-result.json")
    attempt, resolved = (L3_ROOT / (prefix + suffix)
                         for suffix in (".attempt", ".resolved.json"))
    start = Path("/var/lib/rcat-staging-approvals") / (
        "hda08-native-anyflip-web-" + RECOVERY_SOURCE + "-start.json")
    records = {k: _bounded_raw(path) for k, path in (
        ("failed_attempt", marker), ("failed_result", native_result),
        ("custody_attempt", attempt), ("custody_resolved", resolved),
        ("native_start", start))}
    reservation, result, intake, stored, admission = (
        _bounded_json(records[k]) for k in
        ("failed_attempt", "failed_result", "custody_attempt", "custody_resolved", "native_start"))
    candidate = reservation["candidate"]
    pair = {"schema_version": 1, "kind": "rcat.anyflip.stage.rotation_inputs",
            "application": APP, "environment": "staging", "from": ANCHOR,
            "to": {"filename": "anyflip-web_v0.2.0-rc.119_linux_amd64.docker.tar",
                   "source_commit": RECOVERY_SOURCE, "archive_digest": RECOVERY_ARCHIVE,
                   "image_id": RECOVERY_IMAGE}}
    name = prefix + "-" + RECOVERY_SOURCE
    gen = {"slot": str(ANCHOR_SLOT.parent / name),
           "recovery": str(RECOVERY.parent / name),
           "scratch_volume": "rcat-anyflip-stage-bounded-" + RECOVERY_SOURCE,
           "reservation": str(marker), "rotation_inputs_sha256": _digest(pair),
           "stopped_epoch": candidate["stopped_epoch"], "provisioned": False,
           "checkpoint_executed": False, "staging_execution_enabled": False}
    _bounded_require(reservation == {
        "kind": "rcat.anyflip.stage.bounded-native-attempt.v1",
        "candidate": candidate, "rotation_inputs_sha256": _digest(pair),
        "generation": gen, "prior_idle_verified": False, "prior_in_memory_work": "unknown"}
        and candidate["source_commit"] == RECOVERY_SOURCE
        and candidate["version"] == "v0.2.0-rc.119"
        and candidate["archive_digest"] == RECOVERY_ARCHIVE
        and candidate["image_id"] == RECOVERY_IMAGE
        and candidate["execution_authorized"] is True
        and candidate["prior_idle_verified"] is False and candidate["prior_in_memory_work"] == "unknown"
        and _valid_stop_marker(candidate["stopped_epoch"])
        and result == {"kind": "rcat.anyflip.stage.bounded-native-result.v1",
            "reservation_sha256": _digest(reservation), "source_commit": RECOVERY_SOURCE,
            "image_id": RECOVERY_IMAGE, "prior_idle_verified": False, "prior_in_memory_work": "unknown",
            "independent_runtime_verification": False, "production_execution_enabled": False,
            "status": "failed_operator_recovery_required", "running_identity_verified": False,
            "health_verified": False})
    pin = stored["pins"]
    _bounded_require(stored == {"kind": "rcat.stage.l3.bounded-custody.v1",
                         "authority_digest": candidate["authority_digest"], "pins": pin,
                         "deployment_executed": False}
        and intake == {"authority_digest": candidate["authority_digest"], "source": RECOVERY_SOURCE}
        and _digest(pin) == candidate["pins_digest"]
        and pin["source"] == RECOVERY_SOURCE and pin["event"] == "push"
        and pin["version"] == candidate["version"] and pin["image_id"] == RECOVERY_IMAGE
        and pin["subject_digest"] == RECOVERY_ARCHIVE and pin["wrapper_digest"] == RECOVERY_WRAPPER
        and pin["run_id"] == 50039737478 and pin["artifact_id"] == 17108982043)
    custody = L3_ROOT / ("anyflip-" + candidate["pins_digest"][7:])
    _protected_dir(custody, private=True)
    records["custody_receipt"] = _bounded_raw(custody / "receipt.json")
    receipt = _bounded_json(records["custody_receipt"])
    _bounded_require(receipt == {"kind": "rcat.stage.l3.custody.v1", "target": "anyflip",
        "pins_digest": candidate["pins_digest"], "source": RECOVERY_SOURCE,
        "run_id": pin["run_id"], "artifact_id": pin["artifact_id"], "subject_digest": RECOVERY_ARCHIVE,
        "bundle_digest": candidate["bundle_digest"], "deployment_executed": False})
    measured = {"target": "rcat-anyflip-stage", "runtime_base": ANCHOR["source_commit"],
                "bridge": RECOVERY_BRIDGE, "bridge_tree": RECOVERY_BRIDGE_TREE,
                "source": RECOVERY_SOURCE, "source_tree": RECOVERY_TREE,
                "receipt_digest": _bounded_hash(records["custody_receipt"])}
    exact = {"kind": "rcat.hda08.exact-native-stage.v1", "issued": admission["issued"],
             "expires": admission["expires"], "lanes": {"anyflip-web": measured}}
    issued, expires = _bounded_utc(exact["issued"]), _bounded_utc(exact["expires"])
    _bounded_require(issued < expires <= issued + timedelta(minutes=30)
        and DIGEST.fullmatch(admission["authority_digest"])
        and admission == {**exact, "kind": "rcat.hda08.standing-reservation.v1",
            "authority_digest": admission["authority_digest"], "release_digest": _digest(exact),
            "deployment_executed": False})
    return candidate, gen, pair, custody, {key + "_sha256": _bounded_hash(raw)
                                          for key, raw in records.items()}


def _recovery_grant(raw, candidate, evidence, machine, now, *, forward=False):
    """Separate exact root-local approval; a failed attempt/expired grant is not authority."""
    grant = _bounded_json(raw)
    expected = {"kind": FORWARD_RECOVERY_KIND if forward else RECOVERY_KIND,
                "target": "rcat-anyflip-stage", "enabled": True,
                "revoked": False, "execution_authorized": True, "machine_id": machine,
                "baseline": ANCHOR["source_commit"], "source": RECOVERY_SOURCE,
                "stopped_epoch": candidate["stopped_epoch"], "maintenance": MAINTENANCE,
                "prior_work_acknowledgement": PRESERVATION_ACK, **evidence}
    start, end = _bounded_utc(grant["issued_at"]), _bounded_utc(grant["expires_at"])
    _bounded_require(type(machine) is str and re.fullmatch(r"[0-9a-f]{32}", machine)
                     and machine != "0"*32
                     and start < end <= start + timedelta(minutes=30)
                     and (now is None or start <= now < end)
                     and type(grant["data_bytes"]) is int and 0 <= grant["data_bytes"] <= DATA_LIMIT
                     and type(grant["data_sha256"]) is str and DIGEST.fullmatch(grant["data_sha256"])
                     and grant["data_sha256"] != "sha256:"+"0"*64
                     and grant == {**expected, "issued_at": grant["issued_at"], "expires_at": grant["expires_at"],
                                   "data_sha256": grant["data_sha256"], "data_bytes": grant["data_bytes"]}
                     and grant["enabled"] is True and grant["revoked"] is False
                     and grant["execution_authorized"] is True)
    return {"grant_sha256": _bounded_hash(raw), **evidence,
            **({"generation": "recovery2"} if forward else {}),
            "data_sha256": grant["data_sha256"], "data_bytes": grant["data_bytes"]}


def forward_reissue_path():
    """The only successor grant location; native attempt/result paths are unchanged."""
    original = bounded_recovery_paths(forward=True)[0]
    return original.with_name(original.name.removesuffix("-grant.json") + "-reissue.json")


def _forward_reissued_grant(raw, original, candidate, evidence, machine, now, *, authority=None):
    envelope = _bounded_json(raw)
    _bounded_require(type(envelope) is dict and set(envelope) == {
        "kind", "previous_grant_sha256", "authority", "grant"
    } and envelope["kind"] == FORWARD_REISSUE_KIND
        and envelope["previous_grant_sha256"] == _bounded_hash(original))
    binding = envelope["authority"]
    _bounded_require(type(binding) is dict and set(binding) == {
        "standing_sha256", "continuity_sha256", "standing_expires"
    } and all(type(binding[k]) is str and DIGEST.fullmatch(binding[k])
              and binding[k] != "sha256:" + "0"*64
              for k in ("standing_sha256", "continuity_sha256"))
        and (now is None or (authority is not None and binding == authority)))
    prior = _recovery_grant(original, candidate, evidence, machine, None, forward=True)
    previous_end = _bounded_utc(_bounded_json(original)["expires_at"])
    grant = envelope["grant"]
    _bounded_require(type(grant) is dict and _bounded_utc(grant["issued_at"]) >= previous_end
                     and _bounded_utc(grant["expires_at"]) <= _bounded_utc(binding["standing_expires"]))
    approved = _recovery_grant(json.dumps(grant, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii"), candidate, evidence, machine, now, forward=True)
    _bounded_require((approved["data_sha256"], approved["data_bytes"])
                     == (prior["data_sha256"], prior["data_bytes"]))
    return {**approved, "grant_sha256": _bounded_hash(raw), "reissue": {
        "previous_grant_sha256": _bounded_hash(original), **binding,
    }}


def _recovery_machine():
    return _bounded_raw(Path("/etc/machine-id"), mode=(0o444, 0o644), limit=64).decode("ascii").strip()


def _recovery_history(reservation, result, *, forward=False):
    """Verify the retained generations when following a settled recovery."""
    candidate, old, _, _, evidence = _failed_recovery_evidence()
    machine = _recovery_machine()
    if forward:
        _, prior = _forward_history(candidate, old, evidence, machine)
        evidence = {**evidence, **prior}
    grant = _bounded_raw(bounded_recovery_paths(forward=forward)[0])
    if forward == RC119_CONTINUATION:
        r2, prior_evidence, r2_expiry = _terminal_history(candidate, old, evidence, machine)
        prior = {**evidence, **prior_evidence}
        _, extra, prior_end, prior_binding = _continuation_history(candidate, old, prior, machine, r2, r2_expiry)
        binding = _continuation_grant(grant, candidate, {**prior, **extra}, machine, prior_end, prior_binding, None)
    elif forward == TERMINAL_RECOVERY:
        previous, prior_evidence, previous_expiry = _terminal_history(candidate, old, evidence, machine)
        binding = _terminal_grant(grant, candidate, {**evidence, **prior_evidence}, machine,
                                  previous, previous_expiry, None)
    elif forward and "reissue" in reservation.get("recovery", {}):
        binding = _forward_reissued_grant(
            _bounded_raw(forward_reissue_path()), grant, candidate, evidence, machine, None)
    else:
        binding = _recovery_grant(grant, candidate, evidence, machine, None, forward=forward)
    _bounded_require(reservation["candidate"] == candidate
                     and reservation.get("recovery") == result.get("recovery") == binding
                     and result.get("reservation_sha256") == _digest(reservation))


def _verify_precheckpoint_workspace(generation, pair, signed, candidate):
    old_slot, old_snapshot = Path(generation["slot"]), Path(generation["recovery"])
    for path in (old_slot, old_slot/"inputs", old_slot/"import-preparation", old_snapshot):
        _protected_dir(path, private=True)
        _no_mount_below(path)
    _bounded_require({p.name for p in old_slot.iterdir()} == {"inputs", "import-preparation"}
                     and not any((old_slot/"import-preparation").iterdir())
                     and not any(old_snapshot.iterdir())
                     and _read(old_slot/"inputs/rotation.json") == pair
                     and {p.name for p in (old_slot/"inputs").iterdir()} == {
                         "rotation.json", pair["from"]["filename"], pair["to"]["filename"],
                         pair["from"]["filename"]+".attestation.jsonl", pair["to"]["filename"]+".attestation.jsonl"})
    importer = _load(CODE / "deploy/staging/anyflip-protected-import-preparation.py", "recovery_verify_inputs")
    for side, bundle_digest in (("from", signed["baseline_bundle_digest"]), ("to", candidate["bundle_digest"])):
        entry = pair[side]
        importer._file(old_slot/"inputs"/entry["filename"], entry["archive_digest"], importer.LIMIT)
        importer._file(old_slot/"inputs"/(entry["filename"]+".attestation.jsonl"), bundle_digest, importer.BUNDLE_LIMIT)


def _forward_history(candidate, original, evidence, machine):
    """Preserve Recovery1 exactly; its grant is historical, never reusable."""
    grant_path, attempt_path, result_path, accepted = bounded_recovery_paths()
    _bounded_require(not os.path.lexists(accepted))
    grant_raw, attempt_raw, result_raw = (
        _bounded_raw(path) for path in (grant_path, attempt_path, result_path))
    prior_binding = _recovery_grant(grant_raw, candidate, evidence, machine, None)
    prior = {**original, "slot": original["slot"] + "-recovery1",
             "recovery": original["recovery"] + "-recovery1",
             "scratch_volume": original["scratch_volume"] + "-recovery1",
             "reservation": str(attempt_path)}
    reservation, result = _bounded_json(attempt_raw), _bounded_json(result_raw)
    _bounded_require(reservation == {
        "kind": "rcat.anyflip.stage.bounded-native-attempt.v1",
        "candidate": candidate, "rotation_inputs_sha256": prior["rotation_inputs_sha256"],
        "generation": prior, "prior_idle_verified": False, "prior_in_memory_work": "unknown",
        "recovery": prior_binding,
    } and result == {
        "kind": "rcat.anyflip.stage.bounded-native-result.v1",
        "reservation_sha256": _digest(reservation), "source_commit": RECOVERY_SOURCE,
        "image_id": RECOVERY_IMAGE, "prior_idle_verified": False, "prior_in_memory_work": "unknown",
        "independent_runtime_verification": False, "production_execution_enabled": False,
        "recovery": prior_binding, "status": "failed_operator_recovery_required",
        "running_identity_verified": False, "health_verified": False,
    })
    return prior, {
        "recovery1_grant_sha256": _bounded_hash(grant_raw),
        "recovery1_attempt_sha256": _bounded_hash(attempt_raw),
        "recovery1_result_sha256": _bounded_hash(result_raw),
    }


def _terminal_history(candidate, original, evidence, machine):
    """Only the exact failed, pre-checkpoint *reissued* Recovery2 is eligible."""
    _, marker, result, accepted = bounded_recovery_paths(forward=True)
    _bounded_require(not os.path.lexists(accepted))
    old_grant = _bounded_raw(bounded_recovery_paths(forward=True)[0])
    reissue, attempt_raw, result_raw = map(_bounded_raw, (forward_reissue_path(), marker, result))
    prior = _forward_reissued_grant(reissue, old_grant, candidate, evidence, machine, None)
    old = _bounded_json(attempt_raw)
    failed = _bounded_json(result_raw)
    g = {**original, "slot": original["slot"]+"-recovery2", "recovery": original["recovery"]+"-recovery2",
         "scratch_volume": original["scratch_volume"]+"-recovery2", "reservation": str(marker)}
    _bounded_require(old == {
        "kind": "rcat.anyflip.stage.bounded-native-attempt.v1", "candidate": candidate,
        "rotation_inputs_sha256": g["rotation_inputs_sha256"], "generation": g,
        "prior_idle_verified": False, "prior_in_memory_work": "unknown", "recovery": prior,
    } and failed == {
        "kind": "rcat.anyflip.stage.bounded-native-result.v1", "reservation_sha256": _digest(old),
        "source_commit": RECOVERY_SOURCE, "image_id": RECOVERY_IMAGE, "prior_idle_verified": False,
        "prior_in_memory_work": "unknown", "independent_runtime_verification": False,
        "production_execution_enabled": False, "recovery": prior,
        "status": "failed_operator_recovery_required", "running_identity_verified": False,
        "health_verified": False, "failure_phase": "secure_scratch", "failure_class": "unexpected",
    })
    return (g, {"recovery2_grant_sha256": _bounded_hash(old_grant),
                "recovery2_reissue_sha256": _bounded_hash(reissue),
                "recovery2_attempt_sha256": _bounded_hash(attempt_raw),
                "recovery2_result_sha256": _bounded_hash(result_raw)},
            _bounded_utc(_bounded_json(reissue)["grant"]["expires_at"]))


def _terminal_grant(raw, candidate, evidence, machine, previous, previous_expiry, now, *, authority=None):
    """Exact separately issued authorization; never derive a grant from a failure."""
    envelope = _bounded_json(raw)
    _bounded_require(type(envelope) is dict and set(envelope) == {"kind", "authority", "grant"}
                     and envelope["kind"] == TERMINAL_RECOVERY_KIND)
    selected = envelope["authority"]
    _bounded_require(type(selected) is dict and set(selected) == {
        "standing_sha256", "continuity_sha256", "standing_expires"
    } and all(type(selected[k]) is str and DIGEST.fullmatch(selected[k])
              and selected[k] != "sha256:"+"0"*64 for k in ("standing_sha256", "continuity_sha256"))
        and (now is None or (authority is not None and authority == selected)))
    grant = envelope["grant"]
    _bounded_require(type(grant) is dict and _bounded_utc(grant["issued_at"]) >= previous_expiry
                     and _bounded_utc(grant["expires_at"]) <= _bounded_utc(selected["standing_expires"]))
    binding = _recovery_grant(json.dumps(grant, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii"),
                              candidate, evidence, machine, now, forward=True)
    prior_raw = _bounded_raw(forward_reissue_path())
    old = _bounded_json(prior_raw)
    _bounded_require(_bounded_hash(prior_raw) == evidence["recovery2_reissue_sha256"]
                     and old["authority"] == selected
                     and (binding["data_sha256"], binding["data_bytes"]) ==
                         (old["grant"]["data_sha256"], old["grant"]["data_bytes"])
                     and previous["scratch_volume"].endswith("-recovery2"))
    return {**binding, "generation": TERMINAL_RECOVERY, "grant_sha256": _bounded_hash(raw),
            "terminal_authority": selected}


def _continuation_history(candidate, original, evidence, machine, r2, r2_expiry):
    """Authenticate the one exact failed R3 and its already-spent diagnostic."""
    grant, marker, result, accepted = bounded_recovery_paths(forward=TERMINAL_RECOVERY)
    _bounded_require(not os.path.lexists(accepted))
    raw, mr, rr = map(_bounded_raw, (grant, marker, result))
    _bounded_require(_bounded_hash(raw) == RC119_R3_GRANT)
    prior = _terminal_grant(raw, candidate, evidence, machine, r2, r2_expiry, None)
    m, r = _bounded_json(mr), _bounded_json(rr)
    suffix = _recovery_suffix(True, TERMINAL_RECOVERY)
    generation = {**original, "slot": original["slot"] + suffix,
                  "recovery": original["recovery"] + suffix,
                  "scratch_volume": original["scratch_volume"] + suffix, "reservation": str(marker)}
    _bounded_require(candidate["source_commit"] == RECOVERY_SOURCE and candidate["image_id"] == RECOVERY_IMAGE
                     and m == {"kind": "rcat.anyflip.stage.bounded-native-attempt.v1",
                               "candidate": candidate, "rotation_inputs_sha256": generation["rotation_inputs_sha256"],
                               "generation": generation, "prior_idle_verified": False,
                               "prior_in_memory_work": "unknown", "recovery": prior}
                     and r == {"kind": "rcat.anyflip.stage.bounded-native-result.v1",
                               "reservation_sha256": _digest(m), "source_commit": RECOVERY_SOURCE,
                               "image_id": RECOVERY_IMAGE, "prior_idle_verified": False,
                               "prior_in_memory_work": "unknown", "independent_runtime_verification": False,
                               "production_execution_enabled": False, "recovery": prior,
                               "status": "failed_operator_recovery_required", "running_identity_verified": False,
                               "health_verified": False, "failure_phase": "secure_scratch",
                               "failure_class": "policy_refused"})
    # Anchor-based names are fixed even after independent rc.119 acceptance.
    prefix = "anyflip-bounded-" + ANCHOR["source_commit"] + "-secure-scratch-diagnostic"
    da, dr = (_bounded_raw(LOCK_DIR / (prefix + suffix)) for suffix in (".attempt.json", ".result.json"))
    a, o = map(_bounded_json, (da, dr))
    _bounded_require(_digest(a) == RC119_DIAGNOSTIC_ATTEMPT
                     and a == {"kind": "rcat.anyflip.stage.secure-scratch-diagnostic-attempt.v1",
                               "source_commit": RECOVERY_SOURCE, "image_id": RECOVERY_IMAGE,
                               "machine": machine, "standing": prior["terminal_authority"],
                               "prior_grant": _bounded_hash(raw), "prior_attempt": _bounded_hash(mr),
                               "prior_result": _bounded_hash(rr),
                               "prior_history": _digest(evidence),
                               "rotation_inputs_sha256": generation["rotation_inputs_sha256"],
                               "scratch": "rcat-anyflip-stage-scratch-diagnostic-" + _bounded_hash(mr)[7:]}
                     and o == {"kind": "rcat.anyflip.stage.secure-scratch-diagnostic-result.v1",
                               "diagnostic_attempt_sha256": RC119_DIAGNOSTIC_ATTEMPT, "source_commit": RECOVERY_SOURCE,
                               "status": "REFUSED", "failure_guard": "volume_created_at", "cleanup": "HOLD_DO_NOT_REPEAT",
                               "unexecuted_checks": ["deployment_generation", "historical_grant_freshness"],
                               "checkpoint_executed": False, "deployment_executed": False,
                               "production_execution_enabled": False, "attributes_historical_failure": False})
    return generation, {"recovery3_grant_sha256": _bounded_hash(raw),
                        "recovery3_attempt_sha256": _bounded_hash(mr), "recovery3_result_sha256": _bounded_hash(rr),
                        "diagnostic_attempt_sha256": _bounded_hash(da), "diagnostic_result_sha256": _bounded_hash(dr)}, (
                            _bounded_utc(_bounded_json(raw)["grant"]["expires_at"])), prior


def _continuation_grant(raw, candidate, evidence, machine, previous_expiry, prior, now, *, authority=None):
    envelope = _bounded_json(raw)
    _bounded_require(type(envelope) is dict and set(envelope) == {"kind", "authority", "grant"}
                     and envelope["kind"] == RC119_CONTINUATION_KIND
                     and envelope["authority"] == prior["terminal_authority"]
                     and (now is None or authority == envelope["authority"]))
    grant = envelope["grant"]
    _bounded_require(type(grant) is dict and _bounded_utc(grant["issued_at"]) >= previous_expiry
                     and _bounded_utc(grant["expires_at"]) <= _bounded_utc(envelope["authority"]["standing_expires"]))
    binding = _recovery_grant(json.dumps(grant, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii"),
                              candidate, evidence, machine, now, forward=True)
    _bounded_require((binding["data_sha256"], binding["data_bytes"]) ==
                     (prior["data_sha256"], prior["data_bytes"]))
    return {**binding, "generation": RC119_CONTINUATION, "grant_sha256": _bounded_hash(raw),
            "terminal_authority": envelope["authority"]}


def _terminal_facts_locked(helpers):
    candidate, signed, snapshot, evidence, digest, size = _forward_facts_locked(helpers)
    _, original, pair, _, _ = _failed_recovery_evidence()
    machine = _recovery_machine()
    previous, more, expiry = _terminal_history(candidate, original, evidence, machine)
    _verify_precheckpoint_workspace(previous, pair, signed, candidate)
    fixed = helpers[0]
    rows = json.loads(_docker(fixed, ["volume", "inspect", previous["scratch_volume"]]))
    _bounded_require(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict
                     and type(rows[0].get("CreatedAt")) is str and 0 < len(rows[0]["CreatedAt"]) <= 64)
    scratch = _scratch_volume_path(fixed, {"scratch_created_at": rows[0]["CreatedAt"],
        "rotation_inputs_sha256": _digest(pair)}, volume=previous["scratch_volume"])
    _no_mount_below(scratch.parent)
    parent, child = scratch.parent.lstat(), scratch.lstat()
    _bounded_require(parent.st_uid == parent.st_gid == child.st_uid == child.st_gid == 0
                     and stat.S_IMODE(parent.st_mode) == 0o700 and stat.S_IMODE(child.st_mode) == 0o755
                     and not any(scratch.iterdir()) and _bounded_cold_snapshot(fixed, candidate) == snapshot)
    return candidate, signed, snapshot, {**evidence, **more}, digest, size, previous, expiry


def verify_forward_checkpoint(helpers, reservation, result):
    """Independently re-read the retained checkpoint, never the running data volume."""
    generation_name = reservation.get("recovery", {}).get("generation")
    forward = generation_name if generation_name in (TERMINAL_RECOVERY, RC119_CONTINUATION) else True
    _recovery_history(reservation, result, forward=forward)
    candidate, original, pair, _, _ = _failed_recovery_evidence()
    binding = reservation["recovery"]
    generation = reservation["generation"]
    suffix = _recovery_suffix(True, forward)
    _bounded_require(generation == {**original,
        "slot": original["slot"] + suffix, "recovery": original["recovery"] + suffix,
        "scratch_volume": original["scratch_volume"] + suffix,
        "reservation": str(bounded_recovery_paths(forward=forward)[1])}
        and result.get("status") == "stage_rotation_passed")
    local = _load(CODE / "deploy/staging/anyflip-reusable-stage-adapter.py", "forward_checkpoint_readback")
    local.SLOT, local.RECOVERY = Path(generation["slot"]), Path(generation["recovery"])
    local.SCRATCH_VOLUME = generation["scratch_volume"]
    fixed, snap, _ = helpers
    intent = local._read(local.SLOT / "intent.json")
    receipt = local._backup(fixed, snap, intent, pair["from"])
    _bounded_require(_digest(receipt) == result.get("checkpoint_receipt_sha256")
                     and receipt["kind"] == PRESERVATION_KIND
                     and receipt["stopped_epoch"] == candidate["stopped_epoch"]
                     and receipt["rotation_inputs_sha256"] == generation["rotation_inputs_sha256"]
                     and (receipt["data_sha256"], receipt["bytes"]) ==
                         (binding["data_sha256"], binding["data_bytes"]))


def _forward_facts_locked(helpers):
    candidate, signed, snapshot, evidence, digest, size = _recovery_facts_locked(helpers)
    recorded_candidate, original, pair, _, readback = _failed_recovery_evidence()
    _bounded_require(recorded_candidate == candidate and readback == evidence)
    machine = _recovery_machine()
    prior, prior_evidence = _forward_history(candidate, original, evidence, machine)
    _verify_precheckpoint_workspace(prior, pair, signed, candidate)
    # Do not reuse or tighten the old Docker volume. It only explains the
    # failure boundary; verify that it is still empty, local and unmounted.
    fixed = helpers[0]
    rows = json.loads(_docker(fixed, ["volume", "inspect", prior["scratch_volume"]]))
    _bounded_require(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict
                     and type(rows[0].get("CreatedAt")) is str and 0 < len(rows[0]["CreatedAt"]) <= 64)
    scratch = _scratch_volume_path(fixed, {"scratch_created_at": rows[0]["CreatedAt"],
        "rotation_inputs_sha256": _digest(pair)}, volume=prior["scratch_volume"])
    _no_mount_below(scratch.parent)
    parent, data = scratch.parent.lstat(), scratch.lstat()
    _bounded_require(parent.st_uid == parent.st_gid == data.st_uid == data.st_gid == 0
                     and stat.S_IMODE(parent.st_mode) in (0o700, 0o701)
                     and stat.S_IMODE(data.st_mode) == 0o755 and not any(scratch.iterdir()))
    prior_binding = _recovery_grant(_bounded_raw(bounded_recovery_paths()[0]), candidate, evidence, machine, None)
    _bounded_require((prior_binding["data_sha256"], prior_binding["data_bytes"]) == (digest, size)
                     and _forward_history(candidate, original, evidence, machine) == (prior, prior_evidence)
                     and _bounded_cold_snapshot(fixed, candidate) == snapshot)
    return candidate, signed, snapshot, {**evidence, **prior_evidence}, digest, size


def _recovery_facts_locked(helpers):
    fixed, _, verifier = helpers
    _bounded_require(_accepted_baseline() == (ANCHOR, ANCHOR_SLOT,
                        "anyflip-bounded-" + ANCHOR["source_commit"])
                     and BOUNDED_BASELINE == ANCHOR and SLOT == ANCHOR_SLOT)
    candidate, old, pair, custody, evidence = _failed_recovery_evidence()
    _host(fixed)
    _image(fixed, ANCHOR, strict=True)
    snapshot = _bounded_cold_snapshot(fixed, candidate)
    signed = _bounded_signed_pair(candidate, verifier)
    _bounded_verified_archive(custody, candidate, verifier)
    _bounded_require(signed["rotation_inputs"] == pair)
    _verify_precheckpoint_workspace(old, pair, signed, candidate)
    scratch = _scratch_volume_path(fixed, {
        "scratch_created_at": RECOVERY_SCRATCH_CREATED, "rotation_inputs_sha256": _digest(pair)},
        volume=old["scratch_volume"])
    _no_mount_below(scratch.parent)
    parent, data = scratch.parent.lstat(), scratch.lstat()
    _bounded_require(parent.st_uid == parent.st_gid == data.st_uid == data.st_gid == 0
                     and stat.S_IMODE(parent.st_mode) == 0o701
                     and stat.S_IMODE(data.st_mode) == 0o755 and not any(scratch.iterdir()))
    data_digest, data_bytes = _data_receipt(Path(snapshot["source_volume"]))
    _bounded_require(_bounded_cold_snapshot(fixed, candidate) == snapshot
                     and _failed_recovery_evidence()[-1] == evidence)
    return candidate, signed, snapshot, evidence, data_digest, data_bytes


def bounded_recovery_facts(*, forward=False):
    """Root-only readback for separate owner review; no grant or reservation writes."""
    helpers = _helpers()
    with _rotation_lock():
        facts = _forward_facts_locked if forward else _recovery_facts_locked
        candidate, _, _, evidence, digest, size = facts(helpers)
        return {"kind": FORWARD_RECOVERY_KIND if forward else RECOVERY_KIND,
                "target": "rcat-anyflip-stage",
                "baseline": ANCHOR["source_commit"], "source": RECOVERY_SOURCE,
                "machine_id": _recovery_machine(), "stopped_epoch": candidate["stopped_epoch"],
                **evidence, "data_sha256": digest, "data_bytes": size,
                "deployment_executed": False, "execution_authorized": False}


def bounded_terminal_facts():
    """Read-only evidence for a separate owner-reviewed Recovery3 grant."""
    helpers = _helpers()
    with _rotation_lock():
        candidate, _, _, evidence, digest, size, _, _ = _terminal_facts_locked(helpers)
        grant, marker, result, accepted = bounded_recovery_paths(forward=TERMINAL_RECOVERY)
        _bounded_require(not any(os.path.lexists(p) for p in (grant, marker, result, accepted)))
        return {"kind": TERMINAL_RECOVERY_KIND, "target": "rcat-anyflip-stage",
                "baseline": ANCHOR["source_commit"], "source": RECOVERY_SOURCE,
                "machine_id": _recovery_machine(), "stopped_epoch": candidate["stopped_epoch"],
                **evidence, "data_sha256": digest, "data_bytes": size,
                "execution_authorized": False, "deployment_executed": False}


def _diagnostic_scratch_identity(fixed, request, volume):
    """Read-only cleanup proof; a missing/transient observation never permits rm."""
    path = _scratch_volume_path(fixed, request, volume=volume)
    with _scratch_guard("parent_mount_topology"):
        _no_mount_below(path.parent)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    def identity(st):
        return (st.st_dev, st.st_ino)
    with _scratch_guard("open_parent"):
        parent = os.open(path.parent, flags)
    try:
        with _scratch_guard("open_data"):
            data = os.open(path.name, flags, dir_fd=parent)
        try:
            pair = (identity(os.fstat(parent)), identity(os.fstat(data)))
            with _scratch_guard("not_empty"):
                _scratch_require(not os.listdir(data), "not_empty")
            _scratch_require(_scratch_volume_path(fixed, request, volume=volume) == path
                             and pair == (identity(path.parent.lstat()), identity(path.lstat())),
                             "unchanged_path")
            with _scratch_guard("parent_mount_topology"):
                _no_mount_below(path.parent)
            with _scratch_guard("not_empty"):
                _scratch_require(not os.listdir(data), "not_empty")
            return pair
        finally:
            os.close(data)
    finally:
        os.close(parent)


def bounded_secure_scratch_diagnostic(*, check_authority):
    """One operator-only observation. Never enter the rotation executor."""
    _bounded_require(os.geteuid() == 0 and callable(check_authority))
    helpers = _helpers()
    fixed = helpers[0]
    with _rotation_lock():
        marker = LOCK_DIR / (BOUNDED_PREFIX + "-secure-scratch-diagnostic.attempt.json")
        result = LOCK_DIR / (BOUNDED_PREFIX + "-secure-scratch-diagnostic.result.json")
        _bounded_require(not any(os.path.lexists(p) for p in (marker, result)))
        grant, old_attempt, old_result, accepted = bounded_recovery_paths(forward=TERMINAL_RECOVERY)
        _bounded_require(not os.path.lexists(accepted))
        retained_paths = (grant, old_attempt, old_result)
        retained = tuple(map(_bounded_raw, retained_paths))
        _bounded_require(_bounded_hash(retained[0]) ==
                         "sha256:36d8eb69d1208c6206281da5fdb2e96df5a7442fd6a8d23a79411338637eadca")
        old, failed = map(_bounded_json, retained[1:])
        authority = check_authority()
        candidate, signed, snapshot, history, _, _, _, _ = _terminal_facts_locked(helpers)
        machine = _recovery_machine()
        binding = old["recovery"]
        _, original, pair, _, _ = _failed_recovery_evidence()
        suffix = _recovery_suffix(True, TERMINAL_RECOVERY)
        expected_generation = {**original, "slot": original["slot"] + suffix,
                               "recovery": original["recovery"] + suffix,
                               "scratch_volume": original["scratch_volume"] + suffix,
                               "reservation": str(old_attempt)}
        _bounded_require(old["generation"] == expected_generation
                         and old["rotation_inputs_sha256"] == _digest(pair)
                         and signed["rotation_inputs"] == pair
                         and candidate["source_commit"] == RECOVERY_SOURCE
                         and candidate["image_id"] == RECOVERY_IMAGE
                         and authority is not None and binding["terminal_authority"] == authority
                         and failed["source_commit"] == RECOVERY_SOURCE
                         and failed["image_id"] == RECOVERY_IMAGE
                         and failed["status"] == "failed_operator_recovery_required"
                         and failed["failure_phase"] == "secure_scratch"
                         and failed["failure_class"] == "policy_refused"
                         and failed["running_identity_verified"] is False
                         and failed["health_verified"] is False
                         and failed["production_execution_enabled"] is False)
        _verify_precheckpoint_workspace(expected_generation, pair, signed, candidate)
        digests = tuple(map(_bounded_hash, retained))
        volume = "rcat-anyflip-stage-scratch-diagnostic-" + digests[1][7:]
        labels = {"rcat.stage.scratch": SCRATCH_LABEL,
                  "rcat.stage.rotation_inputs_sha256": _digest(pair)}
        attempt = {"kind": "rcat.anyflip.stage.secure-scratch-diagnostic-attempt.v1",
                   "source_commit": RECOVERY_SOURCE, "image_id": RECOVERY_IMAGE,
                   "machine": machine, "standing": authority,
                   "prior_grant": digests[0], "prior_attempt": digests[1],
                   "prior_result": digests[2], "prior_history": _digest(history),
                   "rotation_inputs_sha256": _digest(pair), "scratch": volume}

        def recheck(*, started=True):
            with _scratch_guard("recheck_history"):
                _scratch_require(tuple(map(_bounded_raw, retained_paths)) == retained
                                 and not os.path.lexists(accepted), "recheck_history")
                # This authenticates historic grants with now=None. It does not
                # authorize the spent recovery or assert its current freshness.
                _recovery_history(old, failed, forward=TERMINAL_RECOVERY)
            with _scratch_guard("recheck_authority"):
                _scratch_require(check_authority() == authority, "recheck_authority")
            with _scratch_guard("recheck_baseline"):
                _scratch_require(_accepted_baseline() == (ANCHOR, ANCHOR_SLOT, BOUNDED_PREFIX),
                                 "recheck_baseline")
            with _scratch_guard("recheck_grant_identity"):
                _scratch_require(_recovery_machine() == machine, "recheck_grant_identity")
            with _scratch_guard("recheck_journal"):
                _scratch_require((_bounded_json(_bounded_raw(marker)) == attempt if started
                                  else not os.path.lexists(marker))
                                 and not os.path.lexists(result), "recheck_journal")
            with _scratch_guard("recheck_stopped_epoch"):
                _scratch_require(_bounded_cold_snapshot(fixed, candidate) == snapshot,
                                 "recheck_stopped_epoch")

        def inspect_own():
            rows = json.loads(_docker(fixed, ["volume", "inspect", volume]))
            _bounded_require(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict)
            meta = rows[0]
            _bounded_require(meta.get("Name") == volume and meta.get("Labels") == labels
                             and meta.get("Driver") == meta.get("Scope") == "local"
                             and meta.get("Options") in (None, {})
                             and type(meta.get("CreatedAt")) is str and 0 < len(meta["CreatedAt"]) <= 64)
            return meta

        def volume_absent():
            return volume not in _docker(fixed, ["volume", "ls", "--format", "{{.Name}}"]).splitlines()

        recheck(started=False)
        _bounded_require(volume != fixed.VOLUME and volume_absent())
        _write_once(marker, attempt)
        facts = {"kind": "rcat.anyflip.stage.secure-scratch-diagnostic-result.v1",
                 "diagnostic_attempt_sha256": _digest(attempt), "source_commit": RECOVERY_SOURCE,
                 "status": "REFUSED", "failure_guard": None, "cleanup": "NOT_CREATED",
                 "unexecuted_checks": ["deployment_generation", "historical_grant_freshness"],
                 "checkpoint_executed": False, "deployment_executed": False,
                 "production_execution_enabled": False, "attributes_historical_failure": False}
        phase = "diagnostic_recheck"
        owned = scratch_identity = request = None
        try:
            recheck()
            phase = "diagnostic_create"
            facts["cleanup"] = "HOLD_DO_NOT_REPEAT"
            _bounded_require(volume_absent())
            _bounded_require(_docker(fixed, ["volume", "create", "--driver", "local",
                "--label", "rcat.stage.scratch=" + labels["rcat.stage.scratch"],
                "--label", "rcat.stage.rotation_inputs_sha256=" + labels["rcat.stage.rotation_inputs_sha256"],
                volume]) == volume)
            owned = inspect_own()
            phase = "secure_scratch"
            request = {"scratch_created_at": owned["CreatedAt"],
                       "rotation_inputs_sha256": labels["rcat.stage.rotation_inputs_sha256"]}
            scratch_identity = _diagnostic_scratch_identity(fixed, request, volume)
            _secure_new_scratch(fixed, request, volume=volume, recheck=recheck)
            owned = {**owned, "CreatedAt": request["scratch_created_at"]}
            facts["status"] = "PASS"
        except Exception as exc:
            guard = getattr(exc, "_scratch_guard_id", None)
            facts["failure_guard"] = guard if type(guard) is str and guard in _SCRATCH_GUARDS else phase
        finally:
            if owned is not None:
                try:
                    _bounded_require(scratch_identity is not None and inspect_own() == owned
                                     and _diagnostic_scratch_identity(fixed, request, volume) == scratch_identity
                                     and not _docker(fixed, ["ps", "-aq", "--no-trunc", "--filter", "volume=" + volume]))
                    _bounded_require(_docker(fixed, ["volume", "rm", volume]) == volume and volume_absent())
                    facts["cleanup"] = "REMOVED"
                except Exception:
                    facts["status"] = "REFUSED"
                    if facts["failure_guard"] is None:
                        facts["failure_guard"] = "diagnostic_cleanup"
            _write_once(result, facts)
        return facts


def bounded_terminal_recover(*, check_authority):
    """At most one fresh terminal slot and attempt with protected authority."""
    return _bounded_post_reissue(check_authority, TERMINAL_RECOVERY)


def bounded_continue_rc119(*, check_authority):
    """One fixed corrective continuation; only a separately issued grant can invoke it."""
    return _bounded_post_reissue(check_authority, RC119_CONTINUATION)


def _bounded_post_reissue(check_authority, forward):
    _bounded_require(callable(check_authority) and forward in (TERMINAL_RECOVERY, RC119_CONTINUATION))
    helpers = _helpers()
    fixed = helpers[0]
    with _rotation_lock():
        grant_path, marker, result, accepted = bounded_recovery_paths(forward=forward)
        _bounded_require(not any(os.path.lexists(p) for p in (marker, result, accepted)))
        raw = _bounded_raw(grant_path)
        authority = check_authority()
        machine = _recovery_machine()
        candidate, signed, snapshot, evidence, digest, size, previous, expiry = _terminal_facts_locked(helpers)
        base_evidence = evidence
        continuation = forward == RC119_CONTINUATION
        if continuation:
            _, original, pair, _, _ = _failed_recovery_evidence()
            r3, extra, r3_expiry, saved_prior = _continuation_history(candidate, original, evidence, machine, previous, expiry)
            _verify_precheckpoint_workspace(r3, pair, signed, candidate)
            evidence = {**evidence, **extra}

        def current_binding():
            now = datetime.now(timezone.utc)
            if continuation:
                return _continuation_grant(raw, candidate, evidence, machine, r3_expiry, saved_prior, now,
                                           authority=authority)
            return _terminal_grant(raw, candidate, evidence, machine, previous, expiry, now,
                                   authority=authority)

        binding = current_binding()
        _bounded_require((binding["data_sha256"], binding["data_bytes"]) == (digest, size))
        generation = _bounded_generation(fixed, candidate, signed, recovery=True, forward=forward)
        _bounded_require(Path(generation["reservation"]) == marker)

        def recheck(reservation=None, *, stopped=True):
            with _scratch_guard("recheck_original"):
                fresh, first, _, _, history = _failed_recovery_evidence()
            with _scratch_guard("recheck_recovery1"):
                _, prior = _forward_history(candidate, first, history, machine)
            with _scratch_guard("recheck_recovery2"):
                prior2, more, end = _terminal_history(candidate, first, {**history, **prior}, machine)
            _scratch_require(fresh == candidate and {**history, **prior, **more} == base_evidence
                             and (prior2, end) == (previous, expiry), "recheck_history")
            if continuation:
                with _scratch_guard("recheck_history"):
                    _scratch_require(_continuation_history(candidate, first, base_evidence, machine, previous, expiry)
                                     == (r3, extra, r3_expiry, saved_prior), "recheck_history")
            with _scratch_guard("recheck_authority"):
                _scratch_require(check_authority() == authority, "recheck_authority")
            with _scratch_guard("recheck_baseline"):
                _scratch_require(_accepted_baseline() == (ANCHOR, ANCHOR_SLOT, BOUNDED_PREFIX),
                                 "recheck_baseline")
            with _scratch_guard("recheck_grant_identity"):
                _scratch_require(_bounded_raw(grant_path) == raw and _recovery_machine() == machine,
                                 "recheck_grant_identity")
            with _scratch_guard("recheck_grant"):
                _scratch_require(current_binding() == binding, "recheck_grant")
            with _scratch_guard("recheck_journal"):
                _scratch_require((not os.path.lexists(marker) if reservation is None else _read(marker) == reservation)
                                 and not os.path.lexists(result) and not os.path.lexists(accepted), "recheck_journal")
            if stopped:
                with _scratch_guard("recheck_stopped_epoch"):
                    _scratch_require(_bounded_cold_snapshot(fixed, candidate) == snapshot, "recheck_stopped_epoch")
        recheck()
        report = {"candidate": candidate, "signed_pair": signed, "fresh_generation": generation,
                  "status": "custody_and_stopped_baseline_verified"}
        return _bounded_execute_locked(helpers, report, recheck, recovery=binding)


def bounded_recover(*, forward=False, check_authority=None):
    """One independently enrolled recovery; a forward generation is never a retry."""
    if forward:
        _bounded_require(callable(check_authority))
    helpers = _helpers()
    fixed = helpers[0]
    with _rotation_lock():
        grant_path, marker, result, accepted = bounded_recovery_paths(forward=True) if forward else bounded_recovery_paths()
        _bounded_require(not any(os.path.lexists(p) for p in (marker, result, accepted)))
        original_grant = _bounded_raw(grant_path)
        authority = check_authority() if forward else None
        reissued = authority is not None
        reissue_path = forward_reissue_path() if reissued else None
        if forward and not reissued:
            _bounded_require(not os.path.lexists(forward_reissue_path()))
        raw = _bounded_raw(reissue_path) if reissued else original_grant
        machine = _recovery_machine()
        facts = _forward_facts_locked if forward else _recovery_facts_locked
        candidate, signed, snapshot, evidence, digest, size = facts(helpers)
        def current_binding():
            now = datetime.now(timezone.utc)
            if reissued:
                _bounded_require(_bounded_raw(reissue_path) == raw and check_authority() == authority)
                return _forward_reissued_grant(raw, original_grant, candidate, evidence, machine, now,
                                               authority=authority)
            return _recovery_grant(raw, candidate, evidence, machine, now, forward=forward)

        binding = current_binding()
        _bounded_require((binding["data_sha256"], binding["data_bytes"]) == (digest, size))
        generation = (_bounded_generation(fixed, candidate, signed, recovery=True, forward=True)
                      if forward else _bounded_generation(fixed, candidate, signed, recovery=True))
        _bounded_require(Path(generation["reservation"]) == marker)

        def recheck(reservation=None, *, stopped=True):
            current_candidate, old, _, _, original_evidence = _failed_recovery_evidence()
            retained = original_evidence
            if forward:
                _bounded_require(check_authority() == authority)
                _, prior_evidence = _forward_history(candidate, old, original_evidence, machine)
                retained = {**original_evidence, **prior_evidence}
            _bounded_require(_accepted_baseline() == (ANCHOR, ANCHOR_SLOT, BOUNDED_PREFIX)
                and _bounded_raw(grant_path) == original_grant and _recovery_machine() == machine
                and current_candidate == candidate and retained == evidence
                and current_binding() == binding
                and (not os.path.lexists(marker) if reservation is None else _read(marker) == reservation)
                and not os.path.lexists(result) and not os.path.lexists(accepted))
            if stopped:
                _bounded_require(_bounded_cold_snapshot(fixed, candidate) == snapshot)
        recheck()
        report = {"candidate": candidate, "signed_pair": signed, "fresh_generation": generation,
                  "status": "custody_and_stopped_baseline_verified"}
        return _bounded_execute_locked(helpers, report, recheck, recovery=binding)


def bounded_execute():
    """Internal fixed root caller only; existing preflight enrollment is not a grant."""
    helpers = _helpers()
    with _rotation_lock():
        report, recheck = _bounded_preflight_locked(helpers)
        return _bounded_execute_locked(helpers, report, recheck)


if __name__ == "__main__":
    raise SystemExit("REFUSED: no CLI; separate protected Stage runner required")
