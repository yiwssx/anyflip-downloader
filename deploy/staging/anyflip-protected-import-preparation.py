#!/usr/bin/env python3
"""Prepare a signed Stage archive; explicitly import the already prepared candidate.

Preparation remains non-mutating. Import requires local root, exact protected
plan digest, fixed Stage target and local daemon. No activation, container
changes, Production, remote command input or CLI default action.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tarfile
import types

ADAPTER = Path(__file__).absolute().with_name("anyflip-reusable-stage-adapter.py")
LIMIT = 1024 ** 3
META_LIMIT = 8 * 1024 ** 2
BUNDLE_LIMIT = 1024 ** 2
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
BLOB = re.compile(r"blobs/sha256/[0-9a-f]{64}\Z")
INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
LAYER = "application/vnd.oci.image.layer.v1.tar+gzip"
ATTESTATION = "application/vnd.in-toto+json"


class ImportRefused(ValueError):
    pass


def _adapter():
    if os.geteuid() != 0 or ADAPTER != ADAPTER.resolve(strict=True):
        raise ImportRefused("separate protected root preparation caller required")
    for directory in ADAPTER.parents:
        s = directory.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != 0 or s.st_mode & 0o022:
            raise ImportRefused("untrusted preparation source ancestor")
    fd = os.open(ADAPTER, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        s = os.fstat(stream.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != 0 or s.st_nlink != 1
                or stat.S_IMODE(s.st_mode) != 0o644 or not 0 < s.st_size <= 1024 ** 2):
            raise ImportRefused("reviewed adapter source unavailable")
        source = stream.read(1024 ** 2 + 1)
        if len(source) != s.st_size:
            raise ImportRefused("reviewed adapter source changed")
    module = types.ModuleType("import_preparation_adapter")
    module.__file__ = str(ADAPTER)
    exec(compile(source, str(ADAPTER), "exec"), module.__dict__)
    return module


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ImportRefused("duplicate archive JSON field")
        result[key] = value
    return result


def _json(tar, members, name):
    m = members.get(name)
    if m is None or not m.isfile() or not 0 < m.size <= META_LIMIT:
        raise ImportRefused("invalid or missing archive metadata")
    with tar.extractfile(m) as stream:
        raw = stream.read(META_LIMIT + 1)
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(
                              ImportRefused("non-JSON archive value")))
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ImportRefused("invalid archive metadata JSON") from None


def _scan_headers(raw, length):
    """Reject unsupported raw headers before tarfile interprets extensions."""
    end, count = 0, 0
    while end < length:
        raw.seek(end)
        header = raw.read(512)
        if len(header) != 512:
            raise ImportRefused("truncated raw archive header")
        if not any(header):
            break
        count += 1
        if (count > 256 or header[156:157] not in (b"0", b"5")
                or header[257:265] != b"ustar\x0000"
                or not re.fullmatch(rb"[0-7]{11}\x00", header[124:136])):
            raise ImportRefused("unsupported raw USTAR header")
        size = int(header[124:135], 8)
        end += 512 + ((size + 511) // 512) * 512
        if size > LIMIT or end > length:
            raise ImportRefused("oversized or truncated raw USTAR entry")
    raw.seek(0)


def _members(tar, raw, length):
    # Closed-world review profile. No PAX/GNU/sparse/link/alternate path,
    # hidden headers, supplementary tags, trailing archive or other entry.
    members, end = {}, 0
    for m in tar:
        if len(members) >= 256 or m.name in members or m.offset != end:
            raise ImportRefused("unexpected archive entry or hidden header")
        isdir = m.name in {"blobs", "blobs/sha256"}
        isfile = m.name in {"oci-layout", "index.json", "manifest.json"} or BLOB.fullmatch(m.name)
        if (m.type != (tarfile.DIRTYPE if isdir else tarfile.REGTYPE)
                or not (isdir or isfile) or m.pax_headers or m.sparse is not None
                or (isdir and m.size != 0) or (not isdir and not 0 < m.size <= LIMIT)
                or m.offset_data != m.offset + 512 or m.linkname):
            raise ImportRefused("unexpected archive layout or entry type")
        raw.seek(m.offset)
        header = raw.read(512)
        name = m.name.encode("ascii") + (b"/" if isdir else b"")
        if (header[:100] != name.ljust(100, b"\0")
                or header[156:157] != (b"5" if isdir else b"0")
                or header[257:265] != b"ustar\x0000" or any(header[157:257])
                or any(header[345:500])):
            raise ImportRefused("noncanonical archive name or header")
        end = m.offset_data + ((m.size + 511) // 512) * 512
        if end > length:
            raise ImportRefused("truncated archive member")
        raw.seek(m.offset_data + m.size)
        if any(raw.read(end - m.offset_data - m.size)):
            raise ImportRefused("nonzero archive padding")
        members[m.name] = m
    raw.seek(end)
    if length - end < 1024 or (length - end) % 512:
        raise ImportRefused("archive trailer missing")
    for block in iter(lambda: raw.read(1024 ** 2), b""):
        if any(block):
            raise ImportRefused("unexpected trailing archive data")
    if not {"blobs", "blobs/sha256", "oci-layout", "index.json", "manifest.json"} <= members.keys():
        raise ImportRefused("incomplete canonical archive")
    return members


def _profile(path, entry):
    # The shared attestation verifier separately verifies every blob hash.
    # Here we constrain the entire parser-visible metadata namespace, and
    # independently check the complete set of exact content-addressed blobs.
    sha, image = entry["source_commit"], entry["image_id"]
    if not SHA.fullmatch(sha) or not DIGEST.fullmatch(image):
        raise ImportRefused("invalid exact candidate identity")
    tag = "rcat-anyflip-staging:sha-" + sha
    try:
        with path.open("rb") as raw:
            length = os.fstat(raw.fileno()).st_size
            if not 0 < length <= LIMIT:
                raise ImportRefused("archive exceeds protected bound")
            _scan_headers(raw, length)
            with tarfile.open(fileobj=raw, mode="r:") as tar:
                members = _members(tar, raw, length)
                used = {"blobs", "blobs/sha256", "oci-layout", "index.json", "manifest.json"}

                def blob(d, media, extra=()):
                    if (not isinstance(d, dict) or set(d) != {"digest", "size", "mediaType", *extra}
                            or d["mediaType"] != media or not isinstance(d["digest"], str)
                            or not DIGEST.fullmatch(d["digest"]) or type(d["size"]) is not int):
                        raise ImportRefused("unknown OCI descriptor")
                    name = "blobs/sha256/" + d["digest"][7:]
                    m = members.get(name)
                    if m is None or m.size != d["size"] or not m.isfile():
                        raise ImportRefused("OCI blob size or reference differs")
                    with tar.extractfile(m) as stream:
                        actual = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
                    if actual != d["digest"]:
                        raise ImportRefused("OCI blob digest differs")
                    used.add(name)
                    return name

                def graph(name, media, items):
                    obj = _json(tar, members, name)
                    if (not isinstance(obj, dict) or set(obj) != {"schemaVersion", "mediaType", *items}
                            or type(obj["schemaVersion"]) is not int or obj["schemaVersion"] != 2
                            or obj["mediaType"] != media):
                        raise ImportRefused("unknown OCI graph metadata")
                    return obj

                if _json(tar, members, "oci-layout") != {"imageLayoutVersion": "1.0.0"}:
                    raise ImportRefused("unknown OCI layout metadata")
                outer = graph("index.json", INDEX, {"manifests"})["manifests"]
                if not isinstance(outer, list) or len(outer) != 1:
                    raise ImportRefused("exact single Stage index required")
                outer = outer[0]
                name = blob(outer, INDEX, {"annotations"})
                if (outer["digest"] != image or outer["annotations"] != {
                        "io.containerd.image.name": "docker.io/library/" + tag,
                        "org.opencontainers.image.ref.name": "sha-" + sha}):
                    raise ImportRefused("unexpected OCI tag aliases or pinned index")
                descriptors = graph(name, INDEX, {"manifests"})["manifests"]
                if not isinstance(descriptors, list) or not 1 <= len(descriptors) <= 2:
                    raise ImportRefused("unknown Stage image/attestation set")
                main = [d for d in descriptors if isinstance(d, dict)
                        and d.get("platform") == {"architecture": "amd64", "os": "linux"}]
                if len(main) != 1:
                    raise ImportRefused("exact one Linux AMD64 image required")
                main = main[0]
                manifest_name = blob(main, MANIFEST, {"platform"})
                manifest = graph(manifest_name, MANIFEST, {"config", "layers"})
                config_name = blob(manifest["config"], CONFIG)
                config = _json(tar, members, config_name)
                labels = config["config"]["Labels"]
                if (config["os"] != "linux" or config["architecture"] != "amd64"
                        or labels["org.opencontainers.image.revision"] != sha
                        or labels["org.opencontainers.image.source"] !=
                        "https://github.com/yiwssx/anyflip-downloader"
                        or labels["th.ac.rcat.anyflip.frontend"] != "svelte-only"):
                    raise ImportRefused("candidate config identity differs")
                layers = manifest["layers"]
                if not isinstance(layers, list) or not 1 <= len(layers) <= 256:
                    raise ImportRefused("unknown image layers")
                layer_names = [blob(layer, LAYER) for layer in layers]
                expected = [{"Config": config_name, "RepoTags": [tag], "Layers": layer_names}]
                if _json(tar, members, "manifest.json") != expected:
                    raise ImportRefused("unexpected Docker manifest tag/config/layers")
                for d in descriptors:
                    if d is main:
                        continue
                    name = blob(d, MANIFEST, {"platform", "annotations"})
                    if (d["platform"] != {"architecture": "unknown", "os": "unknown"}
                            or d["annotations"] != {
                                "vnd.docker.reference.digest": main["digest"],
                                "vnd.docker.reference.type": "attestation-manifest"}):
                        raise ImportRefused("unexpected BuildKit attestation descriptor")
                    info = graph(name, MANIFEST, {"config", "layers"})
                    att_config = _json(tar, members, blob(info["config"], CONFIG))
                    if (att_config["architecture"] != "unknown" or att_config["os"] != "unknown"
                            or att_config["config"] != {}):
                        raise ImportRefused("unexpected attestation config")
                    if not isinstance(info["layers"], list) or not 1 <= len(info["layers"]) <= 16:
                        raise ImportRefused("unexpected BuildKit attestation layers")
                    for layer in info["layers"]:
                        name = blob(layer, ATTESTATION, {"annotations"})
                        if (not isinstance(layer["annotations"], dict)
                                or set(layer["annotations"]) != {"in-toto.io/predicate-type"}
                                or not isinstance(layer["annotations"]["in-toto.io/predicate-type"], str)):
                            raise ImportRefused("unexpected attestation layer metadata")
                        _json(tar, members, name)
                if used != members.keys():
                    raise ImportRefused("unreferenced archive member")
                return {"profile": "strict-ustar-docker-oci-rc117-compatible",
                        "expected_stage_tag": tag, "oci_index_digest": image,
                        "linux_manifest_digest": main["digest"],
                        "linux_config_digest": manifest["config"]["digest"]}
    except (OSError, tarfile.TarError, KeyError, TypeError, AttributeError,
            UnicodeError, EOFError, RecursionError):
        raise ImportRefused("invalid or unreadable strict archive format") from None


def _state(a, verifier):
    a._no_attempt()
    intent, pair = a._intent(verifier)
    artifact = a._read(a.SLOT / "artifact-verification.json")
    if artifact != a._receipt_for(intent, pair):
        raise ImportRefused("current two-archive evidence required")
    request = a._read(a.SLOT / "import-intent.json")
    expected = {"schema_version": 1, "kind": "rcat.anyflip.stage.import_preparation_intent",
                "application": a.APP, "environment": "staging",
                "rotation_inputs_sha256": a._digest(pair),
                "intent_sha256": a._digest(intent), "artifact_verification_sha256": a._digest(artifact),
                "candidate_archive_digest": pair["to"]["archive_digest"],
                "candidate_bundle_digest": request.get("candidate_bundle_digest"),
                "maintenance": a.MAINTENANCE}
    bundle = request.get("candidate_bundle_digest")
    if (request != expected or type(request.get("schema_version")) is not int
            or not isinstance(bundle, str) or not DIGEST.fullmatch(bundle)
            or bundle == "sha256:" + "0" * 64):
        raise ImportRefused("independent exact root preparation intent required")
    return intent, pair, artifact, request


def _file(path, expected_digest, limit, *, destination=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as src:
        before = os.fstat(src.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                or stat.S_IMODE(before.st_mode) != 0o600 or not 0 < before.st_size <= limit):
            raise ImportRefused("invalid private preparation file")
        digest = hashlib.sha256()
        total = 0
        out = None
        try:
            if destination is not None:
                out = os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                                        os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "wb")
            for chunk in iter(lambda: src.read(1024 ** 2), b""):
                total += len(chunk)
                if total > limit:
                    raise ImportRefused("preparation file exceeds bound")
                digest.update(chunk)
                if out:
                    out.write(chunk)
            after = os.fstat(src.fileno())
            again = path.lstat()
            def signature(s):
                return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns,
                        s.st_uid, s.st_mode, s.st_nlink)
            if (signature(before) != signature(after) or signature(before) != signature(again)
                    or total != before.st_size or "sha256:" + digest.hexdigest() != expected_digest):
                raise ImportRefused("private preparation file changed or digest differs")
            if out:
                out.flush()
                os.fsync(out.fileno())
        finally:
            if out:
                out.close()
    return total


def _prepare(a, verifier):
    state = _state(a, verifier)
    intent, pair, artifact, request = state
    entry = pair["to"]
    root = a.SLOT / "import-preparation"
    a._protected_dir(root, private=True)
    a._no_mount_below(root)
    if any(root.iterdir()):
        raise ImportRefused("prior preparation requires operator reconciliation")
    root_id = (root.stat().st_dev, root.stat().st_ino)
    archive = root / entry["filename"]
    bundle = root / (entry["filename"] + ".attestation.jsonl")
    archive_src, bundle_src = a.SLOT / "inputs" / archive.name, a.SLOT / "inputs" / bundle.name
    archive_size = _file(archive_src, entry["archive_digest"], LIMIT)
    bundle_size = _file(bundle_src, request["candidate_bundle_digest"], BUNDLE_LIMIT)
    # Shared verifier reserves an additional frozen copy in its protected
    # temporary location. Reserve both copies on each filesystem conservatively;
    # other processes can still exhaust storage and leave a blocked attempt.
    tmp = Path(verifier.archive_verifier._trusted_temp())
    for path in (root, tmp):
        fs = os.statvfs(path)
        if (fs.f_frsize <= 0 or fs.f_bavail * fs.f_frsize <
                2 * (archive_size + bundle_size) + 32 * 1024 ** 2 or fs.f_favail < 16):
            raise ImportRefused("insufficient protected preparation capacity")
    journal = {"schema_version": 1, "kind": "rcat.anyflip.stage.import_preparation_attempt",
               "request_sha256": a._digest(request), "candidate": entry}

    def recheck(*, started=False):
        a._protected_dir(root, private=True)
        a._no_mount_below(root)
        if (root_id != (root.stat().st_dev, root.stat().st_ino) or _state(a, verifier) != state
                or (started and a._read(root / "attempt.json") != journal)
                or (root / "plan.json").exists() or (root / "plan.json").is_symlink()):
            raise ImportRefused("protected preparation state drift")
    recheck()
    if any(root.iterdir()):
        raise ImportRefused("preparation destination not fresh")
    a._write_once(root / "attempt.json", journal)
    recheck(started=True)
    _file(archive_src, entry["archive_digest"], LIMIT, destination=archive)
    _file(bundle_src, request["candidate_bundle_digest"], BUNDLE_LIMIT, destination=bundle)
    recheck(started=True)
    # Reject unsupported raw parser extensions before the broader shared
    # verifier sees the file; the protected digest is already checked.
    profile = _profile(archive, entry)
    result = verifier.archive_verifier.verify_archive(
        archive, entry["source_commit"], entry["archive_digest"], entry["image_id"],
        require_svelte_only=True, protected_offline_bundle=bundle,
        **({"expected_event": intent["publication_events"]["to"]}
           if "publication_events" in intent else {}))
    if result != {"status": "signed_staging_archive_verified",
                  "source_commit": entry["source_commit"], "archive_digest": entry["archive_digest"],
                  "image_id": entry["image_id"], "production_execution_enabled": False,
                  "docker_image_loaded": False}:
        raise ImportRefused("strict candidate attestation result differs")
    if (_file(archive, entry["archive_digest"], LIMIT) != archive_size
            or _file(bundle, request["candidate_bundle_digest"], BUNDLE_LIMIT) != bundle_size):
        raise ImportRefused("frozen candidate identity changed")
    recheck(started=True)
    if {p.name for p in root.iterdir()} != {"attempt.json", archive.name, bundle.name}:
        raise ImportRefused("unexpected preparation directory contents")
    plan = {"schema_version": 1, "kind": "rcat.anyflip.stage.import_preparation",
            "application": a.APP, "environment": "staging",
            "request_sha256": a._digest(request), "rotation_inputs_sha256": a._digest(pair),
            "candidate": entry, "bundle_digest": request["candidate_bundle_digest"], **profile,
            "docker_image_loaded": False, "host_image_import_verified": False,
            "staging_execution_enabled": False, "production_execution_enabled": False}
    a._write_once(root / "plan.json", plan)
    return plan


def prepare_protected_candidate():
    """Future reviewed root-only preparation; not execution or import."""
    a = _adapter()
    _, _, verifier = a._helpers()
    with a._rotation_lock():
        return _prepare(a, verifier)


def _load_prepared(a, helpers, expected_plan_digest):
    fixed, _, verifier = helpers
    state = _state(a, verifier)
    intent, pair, artifact, request = state
    context = a._context(helpers)
    root = a.SLOT / "import-preparation"
    a._protected_dir(root, private=True)
    a._no_mount_below(root)
    entry = pair["to"]
    archive = root / entry["filename"]
    plan = a._read(root / "plan.json")
    expected = {
        "schema_version": 1, "kind": "rcat.anyflip.stage.import_preparation",
        "application": a.APP, "environment": "staging",
        "request_sha256": a._digest(request), "rotation_inputs_sha256": a._digest(pair),
        "candidate": entry, "bundle_digest": request["candidate_bundle_digest"],
        "profile": "strict-ustar-docker-oci-rc117-compatible",
        "expected_stage_tag": a._tag(entry), "oci_index_digest": entry["image_id"],
        "linux_manifest_digest": plan.get("linux_manifest_digest"),
        "linux_config_digest": plan.get("linux_config_digest"),
        "docker_image_loaded": False, "host_image_import_verified": False,
        "staging_execution_enabled": False, "production_execution_enabled": False,
    }
    if (plan != expected or type(plan["schema_version"]) is not int
            or a._digest(plan) != expected_plan_digest
            or any(not isinstance(plan[k], str) or not DIGEST.fullmatch(plan[k])
                   for k in ("linux_manifest_digest", "linux_config_digest"))):
        raise ImportRefused("prepared import identity differs")
    attempt = root / "load-attempt.json"
    result_path = root / "load-result.json"
    if any(os.path.lexists(p) for p in (attempt, result_path)):
        raise ImportRefused("prior import requires reconciliation")
    if a._read(root / "attempt.json") != {
            "schema_version": 1, "kind": "rcat.anyflip.stage.import_preparation_attempt",
            "request_sha256": a._digest(request), "candidate": entry}:
        raise ImportRefused("preparation journal mismatch")
    if {p.name for p in root.iterdir()} != {
            "attempt.json", "plan.json", archive.name, archive.name + ".attestation.jsonl"}:
        raise ImportRefused("unexpected protected preparation directory contents")
    size = _file(archive, entry["archive_digest"], LIMIT)
    _require_containerd(a, fixed)
    tag = a._tag(entry)
    tags = a._docker(fixed, ["image", "ls", "--format", "{{.Repository}}:{{.Tag}}"]).splitlines()
    if tag in tags:
        a._image(fixed, entry, strict=True)
        return {"status": "already_loaded", "host_image_import_verified": True,
                "production_execution_enabled": False}
    if _state(a, verifier) != state or a._context(helpers) != context:
        raise ImportRefused("protected Stage intent changed")
    a._write_once(attempt, {"plan_sha256": expected_plan_digest, "candidate": entry})
    a._docker(fixed, ["image", "load", "--input", str(archive)])
    a._image(fixed, entry, strict=True)
    if (_file(archive, entry["archive_digest"], LIMIT) != size
            or _state(a, verifier) != state or a._context(helpers) != context):
        raise ImportRefused("protected import state changed")
    result = {"status": "loaded", "plan_sha256": expected_plan_digest,
              "candidate": entry, "host_image_import_verified": True,
              "production_execution_enabled": False}
    a._write_once(result_path, result)
    return result


def _require_containerd(a, fixed):
    sock = Path("/var/run/docker.sock").stat()
    if not stat.S_ISSOCK(sock.st_mode) or sock.st_uid != 0:
        raise ImportRefused("local Docker daemon identity unavailable")
    info = json.loads(a._docker(fixed, ["info", "--format", "{{json .}}"]))
    if (info.get("OSType") != "linux" or info.get("Architecture") not in ("x86_64", "amd64")
            or ["driver-type", "io.containerd.snapshotter.v1"] not in (info.get("DriverStatus") or [])):
        raise ImportRefused("expected local Linux containerd image store")


def import_prepared_candidate(expected_plan_digest):
    """Explicit local root action, never a default timer or approval creator."""
    if not isinstance(expected_plan_digest, str) or not DIGEST.fullmatch(expected_plan_digest):
        raise ImportRefused("exact locally approved preparation digest required")
    a = _adapter()
    helpers = a._helpers()
    with a._rotation_lock():
        return _load_prepared(a, helpers, expected_plan_digest)


if __name__ == "__main__":
    if (not sys.flags.isolated or not sys.dont_write_bytecode or os.geteuid() != 0
            or len(sys.argv) != 3 or sys.argv[1] != "--import-prepared"):
        raise SystemExit("REFUSED: explicit isolated root import only")
    try:
        source = Path(__file__).absolute()
        for directory in source.parents:
            st = directory.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
                raise ImportRefused("untrusted import source ancestor")
        st = source.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise ImportRefused("untrusted import source")
        print(json.dumps(import_prepared_candidate(sys.argv[2]), sort_keys=True))
    except Exception:
        raise SystemExit("REFUSED: prepared Stage import failed; preserve journal") from None
