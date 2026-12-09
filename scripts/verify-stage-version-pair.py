#!/usr/bin/env python3
"""Offline, fail-closed proof of TWO different signed AnyFlip Stage archives.

This is a read-only verification of release inputs, NOT a deployment planner,
owner approval, host import, backup, rollback, or Docker client.
"""
import hashlib
import types
import json
import os
import stat
import re
import sys
from pathlib import Path

_ARCHIVE_VERIFIER = Path(__file__).with_name("verify-attested-staging-archive.py")
# Load the exact reviewed source, not a stale .pyc cache. In protected mode
# the caller independently checks source file and ancestor ownership/mode.
archive_verifier = types.ModuleType("rcat_verified_stage_archive")
archive_verifier.__file__ = str(_ARCHIVE_VERIFIER)
exec(compile(_ARCHIVE_VERIFIER.read_bytes(), str(_ARCHIVE_VERIFIER), "exec"),
     archive_verifier.__dict__)

SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
FILENAME = re.compile(
    r"anyflip-web_v[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?_linux_amd64\.docker\.tar\Z"
)
ROOT_KEYS = {"schema_version", "kind", "application", "environment", "from", "to"}
ARTIFACT_KEYS = {"filename", "source_commit", "archive_digest", "image_id"}


class VersionPairRefused(ValueError):
    pass


def _archive_entry(entry):
    if not isinstance(entry, dict) or set(entry) != ARTIFACT_KEYS:
        raise VersionPairRefused("version receipt has missing or unexpected fields")
    name, source = entry["filename"], entry["source_commit"]
    archive_digest, image_id = entry["archive_digest"], entry["image_id"]
    if (not isinstance(name, str) or not FILENAME.fullmatch(name)
            or not isinstance(source, str) or not SHA.fullmatch(source)
            or not isinstance(archive_digest, str) or not DIGEST.fullmatch(archive_digest)
            or not isinstance(image_id, str) or not DIGEST.fullmatch(image_id)):
        raise VersionPairRefused("version receipt must have exact immutable identities")
    if archive_digest == "sha256:" + "0" * 64 or image_id == "sha256:" + "0" * 64:
        raise VersionPairRefused("placeholder image/archive digest forbidden")
    return entry


def verify_version_pair(manifest_path):
    manifest_path = Path(manifest_path)
    if (manifest_path.is_symlink() or not manifest_path.is_file()
            or manifest_path.stat().st_size > 8192):
        raise VersionPairRefused("unsafe or oversized version pair manifest")
    try:
        pair = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        raise VersionPairRefused("unreadable version pair JSON") from None
    if (not isinstance(pair, dict) or set(pair) != ROOT_KEYS
            or type(pair["schema_version"]) is not int or pair["schema_version"] != 1
            or pair["kind"] != "rcat.anyflip.stage.signed_version_pair"
            or pair["application"] != "anyflip-downloader"
            or pair["environment"] != "staging"):
        raise VersionPairRefused("unsupported or non-staging version pair")
    before = _archive_entry(pair["from"])
    after = _archive_entry(pair["to"])
    if (before["source_commit"] == after["source_commit"]
            or before["archive_digest"] == after["archive_digest"]
            or before["image_id"] == after["image_id"]
            or before["filename"] == after["filename"]):
        raise VersionPairRefused("two distinct signed source/image versions required")

    root = manifest_path.parent
    # Reject missing or unsafe members BEFORE doing either expensive GitHub
    # signature verification; never report partial readiness as a valid pair.
    for entry in (before, after):
        archive = root / entry["filename"]
        if not archive.is_file() or archive.is_symlink():
            raise VersionPairRefused("both signed archive files must be present")
    for entry in (before, after):
        archive = root / entry["filename"]
        # The shared verifier validates independently frozen BYTES, GitHub
        # attestation (trusted main+workflow+source), OCI graph and Docker IDs.
        result = archive_verifier.verify_archive(
            archive, entry["source_commit"],
            entry["archive_digest"], entry["image_id"],
        )
        if (result["status"] != "signed_staging_archive_verified"
                or result["source_commit"] != entry["source_commit"]
                or result["archive_digest"] != entry["archive_digest"]
                or result["image_id"] != entry["image_id"]):
            raise VersionPairRefused("independently signed archive receipt disagrees")

    canonical = json.dumps(pair, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return {
        "status": "two_signed_staging_archive_inputs_verified",
        "application": "anyflip-downloader",
        "from_source_commit": before["source_commit"],
        "to_source_commit": after["source_commit"],
        "from_image_id": before["image_id"],
        "to_image_id": after["image_id"],
        "version_pair_sha256": "sha256:" + hashlib.sha256(canonical.encode("ascii")).hexdigest(),
        "host_image_import_verified": False,
        "host_volume_backup_restore_verified": False,
        "versioned_switch_authorized": False,
        "rollback_execution_enabled": False,
        "production_execution_enabled": False,
    }


# Independent reusable artifact INPUT verification. The existing fixed A/B
# path and its authority are intentionally unchanged. The rotation declaration
# is domain-separated from the historical pair and is not an execution receipt.
ROTATION_KIND = "rcat.anyflip.stage.rotation_inputs"
HISTORICAL_PAIR = Path(__file__).resolve().parents[1] / "deploy/staging/verified-version-pair-rc115-rc116.json"
HISTORICAL_PAIR_SHA256 = "sha256:73d90d47890272a52e3ce6c9895a754de3f8f7abe2495751ac12e74a59067334"


def _canonical_digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(raw.encode("ascii")).hexdigest()


def _unique_members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise VersionPairRefused("duplicate rotation JSON field")
        result[key] = value
    return result


def _bounded_json(path):
    with path.open("rb") as stream:
        raw = stream.read(8193)
    if not 0 < len(raw) <= 8192:
        raise VersionPairRefused("rotation manifest missing or oversized")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_members)
    except (UnicodeError, json.JSONDecodeError):
        raise VersionPairRefused("rotation manifest JSON unreadable") from None


def _private_input(path):
    # This checks local file custody only, not authenticated authority. In an
    # actual root executor the caller must separately prove its trusted source
    # and accepted runtime/rollback state before using these data.
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
            or not 0 < info.st_size):
        raise VersionPairRefused("rotation input must be a private owned regular file")


def _historical_baseline(entry):
    # Permit exactly the already accepted A/B archive identities as a
    # one-way compatibility starting point; never admit arbitrary legacy or
    # return to A/B as an autonomous candidate target.
    pair = _bounded_json(HISTORICAL_PAIR)
    if _canonical_digest(pair) != HISTORICAL_PAIR_SHA256:
        raise VersionPairRefused("compiled historical A/B manifest digest mismatch")
    return entry == pair["from"] or entry == pair["to"]


def verify_rotation_inputs(manifest_path, expected_sha256, *, protected_offline=False, expected_events=None):
    """Read-only artifact facts for future protected admission, NEVER deployment.

    Expected digest must originate outside this input (e.g. approved plan
    reconciliation); this function cannot authenticate that authority.
    """
    if (not isinstance(expected_sha256, str) or not DIGEST.fullmatch(expected_sha256)
            or expected_sha256 == "sha256:" + "0" * 64):
        raise VersionPairRefused("independently expected rotation SHA-256 required")
    manifest_path = Path(manifest_path)
    root = manifest_path.parent
    if root.absolute() != root.resolve(strict=True):
        raise VersionPairRefused("rotation input directory must be private and canonical")
    # Keep the validated private directory open across every subsequent read.
    # A writable ancestor can rename/replace its path even when the directory
    # itself is 0700. Linux procfd names retain the checked directory identity;
    # the existing archive verifier still freezes and signs exact file bytes.
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(root_fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise VersionPairRefused("rotation input directory must be private and canonical")
        anchored = Path("/proc/self/fd") / str(root_fd)
        if not os.path.samestat(info, anchored.stat()):
            raise VersionPairRefused("rotation input directory identity unavailable")
        if type(protected_offline) is not bool or (protected_offline and os.geteuid() != 0):
            raise VersionPairRefused("protected offline verification requires root admission")
        if expected_events is not None:
            if (not protected_offline or type(expected_events) is not dict
                    or set(expected_events) != {"from", "to"}
                    or any(x not in ("workflow_dispatch", "push") for x in expected_events.values())):
                raise VersionPairRefused("explicit publication events require protected offline verification")
            expected_events = dict(expected_events)
        return _verify_rotation_inputs_in_root(
            anchored, manifest_path.name, expected_sha256, protected_offline=protected_offline,
            **({"expected_events": expected_events} if expected_events is not None else {}))
    finally:
        os.close(root_fd)


def _verify_rotation_inputs_in_root(root, manifest_name, expected_sha256, *, protected_offline=False, expected_events=None):
    manifest_path = root / manifest_name
    _private_input(manifest_path)
    pair = _bounded_json(manifest_path)
    if (not isinstance(pair, dict) or set(pair) != ROOT_KEYS
            or type(pair["schema_version"]) is not int or pair["schema_version"] != 1
            or pair["kind"] != ROTATION_KIND
            or pair["application"] != "anyflip-downloader"
            or pair["environment"] != "staging"):
        raise VersionPairRefused("unsupported or non-staging rotation input")
    before, after = _archive_entry(pair["from"]), _archive_entry(pair["to"])
    if any(before[key] == after[key] for key in ARTIFACT_KEYS):
        raise VersionPairRefused("rotation requires distinct source/archive/image identities")
    if any(entry["source_commit"] == "0" * 40 for entry in (before, after)):
        raise VersionPairRefused("placeholder source commit forbidden")
    if _canonical_digest(pair) != expected_sha256:
        raise VersionPairRefused("rotation inputs disagree with independently expected digest")
    for entry in (before, after):
        _private_input(root / entry["filename"])
        if protected_offline:
            _private_input(root / (entry["filename"] + ".attestation.jsonl"))
    from_is_historical = _historical_baseline(before)
    if _historical_baseline(after):
        raise VersionPairRefused("historical A/B is not a new Svelte rotation target")

    if from_is_historical and expected_events is not None and expected_events["from"] != "workflow_dispatch":
        raise VersionPairRefused("historical baseline requires original manual provenance")
    for side, entry, strict in (("from", before, not from_is_historical), ("to", after, True)):
        kwargs = {"require_svelte_only": strict}
        if protected_offline:
            kwargs["protected_offline_bundle"] = root / (entry["filename"] + ".attestation.jsonl")
            if expected_events is not None:
                kwargs["expected_event"] = expected_events[side]
        result = archive_verifier.verify_archive(
            root / entry["filename"], entry["source_commit"],
            entry["archive_digest"], entry["image_id"],
            **kwargs,
        )
        if (not isinstance(result, dict)
                or result.get("status") != "signed_staging_archive_verified"
                or any(result.get(key) != entry[key]
                       for key in ("source_commit", "archive_digest", "image_id"))
                or result.get("docker_image_loaded") is not False
                or result.get("production_execution_enabled") is not False):
            raise VersionPairRefused("independently signed rotation input receipt disagrees")
    return {
        "schema_version": 1,
        "kind": "rcat.anyflip.stage.rotation_inputs_result",
        "status": "signed_stage_rotation_inputs_verified",
        "application": "anyflip-downloader",
        "environment": "staging",
        "rotation_inputs_sha256": expected_sha256,
        "from_source_commit": before["source_commit"],
        "to_source_commit": after["source_commit"],
        "from_archive_digest": before["archive_digest"],
        "to_archive_digest": after["archive_digest"],
        "from_image_id": before["image_id"],
        "to_image_id": after["image_id"],
        "from_profile": "historical-ab" if from_is_historical else "svelte-only",
        "to_profile": "svelte-only",
        "independent_owner_authority_verified": False,
        "protected_current_runtime_verified": False,
        "host_image_import_verified": False,
        "host_volume_backup_restore_verified": False,
        "versioned_switch_authorized": False,
        "rollback_execution_enabled": False,
        "production_execution_enabled": False,
    }


def main(args):
    if len(args) != 2 and not (len(args) == 4 and args[1] == "--rotation-inputs"):
        print("usage: verify-stage-version-pair.py /trusted/path/version-pair.json", file=sys.stderr)
        print("       verify-stage-version-pair.py --rotation-inputs MANIFEST EXPECTED_SHA256",
              file=sys.stderr)
        return 2
    try:
        if len(args) == 2:
            result = verify_version_pair(args[1])
        else:
            result = verify_rotation_inputs(args[2], args[3])
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, VersionPairRefused, archive_verifier.ArtifactRefused) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
