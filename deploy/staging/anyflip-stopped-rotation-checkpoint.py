#!/usr/bin/env python3
"""Source-only root checkpoint producer for an ALREADY stopped AnyFlip Stage.

No CLI, stop/start, actual Stage writes, volume create/remove, or runner wiring.
The operator separately provisions the exact protected request, recovery
directory and unused local scratch volume under exclusive maintenance.
"""
import os
import json
from pathlib import Path
import stat
import types

ADAPTER = Path(__file__).absolute().with_name("anyflip-reusable-stage-adapter.py")
SCRATCH = "rcat-anyflip-stage-rotation-scratch"
SCRATCH_LABEL = "rcat.anyflip.stage.rotation-snapshot-v2"


def _adapter():
    # Future privileged caller must load this module from checked exact source
    # in an isolated Python environment. Load the reviewed adjacent .py, never
    # a cached .pyc or a caller-supplied module path.
    if os.geteuid() != 0 or ADAPTER != ADAPTER.resolve(strict=True):
        raise ValueError("separate protected root checkpoint caller required")
    for path in ADAPTER.parents:
        st = path.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise ValueError("untrusted checkpoint source ancestor")
    fd = os.open(ADAPTER, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1
                or stat.S_IMODE(st.st_mode) != 0o644 or not 0 < st.st_size <= 1024 * 1024):
            raise ValueError("reviewed adapter source unavailable")
        code = stream.read(1024 * 1024 + 1)
        if len(code) != st.st_size:
            raise ValueError("reviewed adapter source changed")
    module = types.ModuleType("rotation_checkpoint_adapter")
    module.__file__ = str(ADAPTER)
    exec(compile(code, str(ADAPTER), "exec"), module.__dict__)
    return module


def _request(a, pair_verifier):
    a._protected_dir(a.SLOT, private=True)
    a._protected_dir(a.SLOT / "inputs", private=True)
    request = a._read(a.SLOT / "checkpoint-intent.json")
    pair = a._read(a.SLOT / "inputs/rotation.json")
    common = {"schema_version", "kind", "application", "environment", "rotation_inputs_sha256",
              "scratch_volume", "scratch_created_at", "maintenance"}
    preservation = request.get("kind") == a.PRESERVATION_INTENT_KIND
    expected = common | {"prior_work_acknowledgement"} if preservation else common
    if (set(request) != expected
            or type(request["schema_version"]) is not int or request["schema_version"] != 1
            or request["kind"] != (a.PRESERVATION_INTENT_KIND if preservation else "rcat.anyflip.stage.checkpoint_intent")
            or (preservation and request["prior_work_acknowledgement"] != a.PRESERVATION_ACK)
            or request["application"] != a.APP or request["environment"] != "staging"
            or request["maintenance"] != a.MAINTENANCE
            or request["scratch_volume"] != SCRATCH
            or not isinstance(request["scratch_created_at"], str)
            or not 1 <= len(request["scratch_created_at"]) <= 64
            or request["rotation_inputs_sha256"] != a._digest(pair)
            or set(pair) != pair_verifier.ROOT_KEYS
            or type(pair["schema_version"]) is not int or pair["schema_version"] != 1
            or pair["kind"] != pair_verifier.ROTATION_KIND
            or pair["application"] != a.APP or pair["environment"] != "staging"):
        raise a.RotationRefused("independent root checkpoint intent required")
    before = pair_verifier._archive_entry(pair["from"])
    after = pair_verifier._archive_entry(pair["to"])
    if (any(before[k] == after[k] for k in pair_verifier.ARTIFACT_KEYS)
            or any(e["source_commit"] == "0" * 40 for e in (before, after))
            or pair_verifier._historical_baseline(after)):
        raise a.RotationRefused("distinct forward Stage rotation required")
    return request, pair


def _root_id(path):
    if not path.is_absolute() or path != path.resolve(strict=True):
        raise ValueError("checkpoint tree root must be canonical")
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError("checkpoint tree root is not a directory")
    return st.st_dev, st.st_ino


def _scratch(a, fixed, request):
    rows = json.loads(a._docker(fixed, ["volume", "inspect", SCRATCH]))
    if not isinstance(rows, list) or len(rows) != 1:
        raise a.RotationRefused("separately provisioned scratch volume unavailable")
    meta = rows[0]
    path = Path(a._docker(fixed, ["info", "--format", "{{.DockerRootDir}}"])) / "volumes" / SCRATCH / "_data"
    a._protected_dir(path.parent, private=True)
    if (meta.get("Name") != SCRATCH or meta.get("Driver") != "local"
            or meta.get("Options") not in (None, {}) or meta.get("Scope") != "local"
            or meta.get("CreatedAt") != request["scratch_created_at"]
            or meta.get("Mountpoint") != str(path)
            or meta.get("Labels") != {"rcat.stage.scratch": SCRATCH_LABEL,
                                      "rcat.stage.rotation_inputs_sha256": request["rotation_inputs_sha256"]}
            or path != path.resolve(strict=True)
            or a._docker(fixed, ["ps", "-aq", "--no-trunc", "--filter", "volume=" + SCRATCH])):
        raise a.RotationRefused("unapproved or in-use scratch volume")
    a._no_mount_below(path)
    return path


def _distinct(*paths):
    return (len(set(paths)) == len(paths)
            and all(not left.is_relative_to(right) for left in paths for right in paths if left != right))


def _state(a, helpers, request, pair):
    fixed, _, verifier = helpers
    a._host(fixed)
    before = pair["from"]
    stage = a._stage(fixed, [before], running=False)
    if stage is None or stage[1] is not False:
        raise a.RotationRefused("exact previous Stage must already be stopped")
    a._image(fixed, before, strict=not verifier._historical_baseline(before))
    source = a._volume(fixed)
    scratch = _scratch(a, fixed, request)
    a._no_mount_below(source)
    source_id, scratch_id = _root_id(source), _root_id(scratch)
    source_parent, scratch_parent = source.parent.stat(), scratch.parent.stat()
    if (not _distinct(source, scratch, a.RECOVERY)
            or source_id == scratch_id
            or scratch_parent.st_gid != source_parent.st_gid
            or stat.S_IMODE(scratch_parent.st_mode) & ~stat.S_IMODE(source_parent.st_mode)):
        raise a.RotationRefused("scratch aliases the real Stage or broadens data custody")
    return stage, source, source_id, scratch, scratch_id


def _signature(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid, st.st_nlink,
            st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _copy_tree(a, source, destination, source_id, destination_id):
    """Copy a checked stopped tree into a NEW empty directory, no follows.

    Source and destination root FDs are pinned; descendants are opened by FD;
    destination files are O_EXCL. Restore metadata on each directory AFTER
    its children. Never copy into an existing user-selected tree.
    """
    if not _distinct(source, destination):
        raise a.RotationRefused("checkpoint source/destination overlap")
    a._no_mount_below(source)
    a._no_mount_below(destination)
    records, total = 0, 0
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    source_flags = os.O_NOATIME if os.geteuid() == 0 else 0

    def checked(fd, st, device):
        nonlocal records
        records += 1
        if (records > a.MAX_ENTRIES or st.st_dev != device or os.listxattr(fd)
                or st.st_mode & (stat.S_ISUID | stat.S_ISGID)
                or not (stat.S_ISDIR(st.st_mode) or
                        (stat.S_ISREG(st.st_mode) and st.st_nlink == 1))):
            raise a.RotationRefused("unsupported checkpoint metadata")

    def preserve(fd, st):
        os.fchown(fd, st.st_uid, st.st_gid)
        os.fchmod(fd, stat.S_IMODE(st.st_mode))
        os.utime(fd, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.fsync(fd)

    def copy(src, dst, src_device, dst_device, depth):
        nonlocal total
        st = os.fstat(src)
        checked(src, st, src_device)
        out = os.fstat(dst)
        if depth > 64 or out.st_dev != dst_device or os.listxattr(dst):
            raise a.RotationRefused("checkpoint destination metadata unsupported")
        if stat.S_ISDIR(st.st_mode):
            if not stat.S_ISDIR(out.st_mode) or os.listdir(dst):
                raise a.RotationRefused("checkpoint destination must be empty")
            names = sorted(os.listdir(src))
            if len(names) > a.MAX_ENTRIES - records:
                raise a.RotationRefused("checkpoint manifest exceeds bound")
            for name in names:
                entry = os.stat(name, dir_fd=src, follow_symlinks=False)
                if not (stat.S_ISREG(entry.st_mode) or stat.S_ISDIR(entry.st_mode)):
                    raise a.RotationRefused("special checkpoint entry")
                is_dir = stat.S_ISDIR(entry.st_mode)
                flags = directory_flags if is_dir else (os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
                child = os.open(name, flags | source_flags, dir_fd=src)
                try:
                    if _signature(os.fstat(child)) != _signature(entry):
                        raise a.RotationRefused("checkpoint source entry replaced")
                    if is_dir:
                        os.mkdir(name, 0o700, dir_fd=dst)
                        created = os.stat(name, dir_fd=dst, follow_symlinks=False)
                        target = os.open(name, directory_flags, dir_fd=dst)
                        if _signature(os.fstat(target)) != _signature(created):
                            os.close(target)
                            raise a.RotationRefused("checkpoint target directory replaced")
                    else:
                        target = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                                         os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dst)
                    try:
                        copy(child, target, src_device, dst_device, depth + 1)
                        if _signature(os.stat(name, dir_fd=dst, follow_symlinks=False)) != _signature(os.fstat(target)):
                            raise a.RotationRefused("checkpoint target entry replaced")
                    finally:
                        os.close(target)
                    if _signature(os.stat(name, dir_fd=src, follow_symlinks=False)) != _signature(entry):
                        raise a.RotationRefused("checkpoint source changed")
                finally:
                    os.close(child)
        else:
            if not stat.S_ISREG(out.st_mode) or out.st_nlink != 1 or out.st_size != 0:
                raise a.RotationRefused("checkpoint target not fresh")
            total += st.st_size
            if total > a.DATA_LIMIT:
                raise a.RotationRefused("checkpoint data exceeds bound")
            remaining = st.st_size
            while remaining:
                data = os.read(src, min(remaining, 1024 * 1024))
                if not data:
                    raise a.RotationRefused("checkpoint source truncated")
                remaining -= len(data)
                view = memoryview(data)
                while view:
                    count = os.write(dst, view)
                    if count <= 0:
                        raise a.RotationRefused("checkpoint short write")
                    view = view[count:]
            if os.read(src, 1):
                raise a.RotationRefused("checkpoint source grew")
        if _signature(os.fstat(src)) != _signature(st):
            raise a.RotationRefused("checkpoint source mutated during copy")
        preserve(dst, st)

    src = os.open(source, directory_flags | source_flags)
    try:
        dst = os.open(destination, directory_flags)
        try:
            s, d = os.fstat(src), os.fstat(dst)
            if ((s.st_dev, s.st_ino) != source_id or (d.st_dev, d.st_ino) != destination_id
                    or source_id == destination_id or s.st_nlink < 1 or d.st_nlink < 1):
                raise a.RotationRefused("checkpoint root identity changed")
            copy(src, dst, s.st_dev, d.st_dev, 0)
        finally:
            os.close(dst)
    finally:
        os.close(src)
    a._no_mount_below(source)
    a._no_mount_below(destination)
    if _root_id(source) != source_id or _root_id(destination) != destination_id:
        raise a.RotationRefused("checkpoint tree root replaced")


def _checkpoint_unused(a):
    a._no_attempt()
    if any(p.exists() or p.is_symlink() for p in
           (a.SLOT / "intent.json", a.SLOT / "artifact-verification.json")):
        raise a.RotationRefused("checkpoint must precede final rotation intent and admission")


def _fresh_scratch(a, scratch):
    info = scratch.lstat()
    if (info.st_uid != 0 or info.st_mode & 0o022
            or any(scratch.iterdir())):
        raise a.RotationRefused("scratch volume not fresh root-protected empty tree")


def _capacity(a, paths, total):
    # Conservatively reserve both fully materialized copies on any destination
    # filesystem, plus worst-case block rounding/inodes for tiny files and
    # directories and 32 MiB slack. Unknown inode availability fails closed.
    for path in paths:
        fs = os.statvfs(path)
        block = max(fs.f_frsize, fs.f_bsize)
        need = 2 * (total + a.MAX_ENTRIES * block) + 32 * 1024 ** 2
        if (block <= 0 or fs.f_bavail * fs.f_frsize < need
                or fs.f_favail < 2 * a.MAX_ENTRIES + 16):
            raise a.RotationRefused("insufficient protected checkpoint capacity")


def _produce(a, helpers):
    _, _, verifier = helpers
    _checkpoint_unused(a)
    request, pair = _request(a, verifier)
    a._protected_dir(a.RECOVERY, private=True)
    # Fresh provisioning only. A partial checkpoint is never recycled.
    a._no_mount_below(a.RECOVERY)
    recovery_id = _root_id(a.RECOVERY)
    if any(a.RECOVERY.iterdir()):
        raise a.RotationRefused("checkpoint recovery directory not fresh")
    state = _state(a, helpers, request, pair)
    stage, source, source_id, scratch, scratch_id = state
    preservation = request["kind"] == a.PRESERVATION_INTENT_KIND
    epoch = a._stop_marker(helpers[0], pair["from"]) if preservation else None
    if preservation and epoch["container_id"] != stage[0]:
        raise a.RotationRefused("stopped preservation epoch does not match Stage")
    if recovery_id in (source_id, scratch_id):
        raise a.RotationRefused("checkpoint recovery aliases a volume")
    attempt_path = a.RECOVERY / "checkpoint-attempt.json"
    receipt_path = a.RECOVERY / "receipt.json"
    journal = None

    def recheck():
        _checkpoint_unused(a)
        a._protected_dir(a.RECOVERY, private=True)
        a._no_mount_below(a.RECOVERY)
        if receipt_path.exists() or receipt_path.is_symlink():
            raise a.RotationRefused("unexpected checkpoint receipt")
        if journal is None:
            if attempt_path.exists() or attempt_path.is_symlink():
                raise a.RotationRefused("unexpected checkpoint attempt")
        elif a._read(attempt_path) != journal:
            raise a.RotationRefused("checkpoint attempt missing or changed")
        if (_root_id(a.RECOVERY) != recovery_id or _request(a, verifier) != (request, pair)
                or _state(a, helpers, request, pair) != state
                or (preservation and a._stop_marker(helpers[0], pair["from"]) != epoch)):
            raise a.RotationRefused("protected checkpoint intent or stopped Stage changed")

    def receipt_for(path, expected_id):
        recheck()
        if _root_id(path) != expected_id:
            raise a.RotationRefused("checkpoint tree root changed")
        result = a._data_receipt(path)
        recheck()
        if _root_id(path) != expected_id:
            raise a.RotationRefused("checkpoint tree root changed")
        return result

    # The independently provisioned scratch volume must be empty; no use of
    # an existing backup, arbitrary Docker volume or live Stage files.
    recheck()
    _fresh_scratch(a, scratch)
    before, total = receipt_for(source, source_id)
    _capacity(a, (a.RECOVERY, scratch), total)
    recheck()
    _fresh_scratch(a, scratch)
    journal = {"kind": "rcat.anyflip.stage.checkpoint_attempt", "schema_version": 1,
                   "checkpoint_intent_sha256": a._digest(request),
                   "rotation_inputs_sha256": a._digest(pair),
                   "source_commit": pair["from"]["source_commit"],
                   "image_id": pair["from"]["image_id"], "data_sha256": before,
                   "bytes": total, "scratch_volume": SCRATCH,
                   "scratch_created_at": request["scratch_created_at"]}
    if preservation:
        journal.update(kind=a.PRESERVATION_ATTEMPT_KIND,
                       prior_idle_verified=False, prior_in_memory_work="unknown", stopped_epoch=epoch)
    a._write_once(attempt_path, journal)
    recheck()
    data = a.RECOVERY / "data"
    data.mkdir(mode=0o700, exist_ok=False)
    data_id = _root_id(data)
    if data_id in (source_id, scratch_id, recovery_id):
        raise a.RotationRefused("checkpoint data aliases existing directory")
    recheck()
    _copy_tree(a, source, data, source_id, data_id)
    if receipt_for(data, data_id) != (before, total) or receipt_for(source, source_id) != (before, total):
        raise a.RotationRefused("checkpoint backup or original bytes differ")
    recheck()
    _fresh_scratch(a, scratch)
    _copy_tree(a, data, scratch, data_id, scratch_id)
    if (receipt_for(scratch, scratch_id) != (before, total)
            or receipt_for(data, data_id) != (before, total)
            or receipt_for(source, source_id) != (before, total)):
        raise a.RotationRefused("scratch-volume restore proof differs")
    recheck()
    # Actual restoration to separately provisioned scratch, not a claim of
    # restoring the original Stage or testing an app against restored data.
    result = {"schema_version": 2, "kind": "rcat.anyflip.stage.rotation_snapshot",
              "application": a.APP, "environment": "staging",
              "source_commit": pair["from"]["source_commit"],
              "image_id": pair["from"]["image_id"], "data_sha256": before,
              "bytes": total, "scratch_restored": True}
    if preservation:
        result.update(schema_version=1, kind=a.PRESERVATION_KIND,
                      prior_idle_verified=False, prior_in_memory_work="unknown",
                      checkpoint_intent_sha256=a._digest(request),
                      rotation_inputs_sha256=a._digest(pair), stopped_epoch=epoch)
    a._write_once(receipt_path, result)
    return result


def produce_stopped_checkpoint():
    """Future separate trusted root operator only; no CLI/existing wiring."""
    a = _adapter()
    helpers = a._helpers()
    with a._rotation_lock():
        return _produce(a, helpers)


if __name__ == "__main__":
    raise SystemExit("REFUSED: no CLI; separate protected checkpoint caller required")
