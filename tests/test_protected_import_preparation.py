"""Synthetic strict archive and protected preparation tests; no gh or Docker."""
from contextlib import ExitStack
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


p = load("deploy/staging/anyflip-protected-import-preparation.py", "preparation")
a = load("deploy/staging/anyflip-reusable-stage-adapter.py", "adapter")
v = load("scripts/verify-stage-version-pair.py", "pair")
SOURCE = "b" * 40
FILENAME = "anyflip-web_v0.2.0-rc.118_linux_amd64.docker.tar"
TAG = "rcat-anyflip-staging:sha-" + SOURCE


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def payload(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def fixture(path, defect=None):
    members = {}

    def blob(obj, media, **extra):
        raw = obj if isinstance(obj, bytes) else payload(obj)
        h = digest(raw)
        members["blobs/sha256/" + h[7:]] = raw
        return {"mediaType": media, "digest": h, "size": len(raw), **extra}

    c = blob({"architecture": "amd64", "os": "linux", "config": {"Labels": {
        "org.opencontainers.image.revision": SOURCE,
        "org.opencontainers.image.source": "https://github.com/yiwssx/anyflip-downloader",
        "th.ac.rcat.anyflip.frontend": "svelte-only"}}}, p.CONFIG)
    l = blob(b"synthetic-layer-bytes", p.LAYER)
    main = blob({"schemaVersion": 2, "mediaType": p.MANIFEST, "config": c, "layers": [l]},
                p.MANIFEST, platform={"architecture": "amd64", "os": "linux"})
    att_config = blob({"architecture": "unknown", "os": "unknown", "config": {}}, p.CONFIG)
    att_layer = blob({"predicateType": "https://slsa.dev/provenance/v1"}, p.ATTESTATION,
                     annotations={"in-toto.io/predicate-type": "https://slsa.dev/provenance/v1"})
    att = blob({"schemaVersion": 2, "mediaType": p.MANIFEST,
                "config": att_config, "layers": [att_layer]},
               p.MANIFEST, platform={"architecture": "unknown", "os": "unknown"},
               annotations={"vnd.docker.reference.digest": main["digest"],
                            "vnd.docker.reference.type": "attestation-manifest"})
    if defect == "nested-extra-tag":
        main["annotations"] = {"io.containerd.image.name": "other:latest"}
    outer = blob({"schemaVersion": 2, "mediaType": p.INDEX, "manifests": [main, att]},
                 p.INDEX, annotations={"io.containerd.image.name": "docker.io/library/" + TAG,
                                       "org.opencontainers.image.ref.name": "sha-" + SOURCE})
    if defect == "alternate-oci-tag":
        outer["annotations"]["io.containerd.image.name"] = "docker.io/library/production:latest"
    members["index.json"] = payload({"schemaVersion": 2, "mediaType": p.INDEX, "manifests": [outer]})
    members["oci-layout"] = payload({"imageLayoutVersion": "1.0.0"})
    tags = [TAG] if defect != "alternate-docker-tag" else [TAG, "production:latest"]
    members["manifest.json"] = payload([{"Config": "blobs/sha256/" + c["digest"][7:],
        "RepoTags": tags, "Layers": ["blobs/sha256/" + l["digest"][7:]]}])
    if defect == "repositories":
        members["repositories"] = b'{"production":{"latest":"other"}}'
    elif defect == "duplicate-json":
        members["index.json"] = members["index.json"].replace(
            b'{"schemaVersion":2', b'{"schemaVersion":2,"schemaVersion":2', 1)
    elif defect == "unused":
        members["blobs/sha256/" + "f" * 64] = b"unreferenced"
    elif defect == "changed-blob":
        members["blobs/sha256/" + l["digest"][7:]] = b"synthetic-layer-bytEs"
    with tarfile.open(path, "w", format=tarfile.PAX_FORMAT if defect == "pax" else tarfile.USTAR_FORMAT) as tar:
        for name in ("blobs", "blobs/sha256"):
            d = tarfile.TarInfo(name + "/")
            d.type = tarfile.DIRTYPE
            tar.addfile(d)
        for name, raw in members.items():
            if defect == "noncanonical" and name == "manifest.json":
                name = "./manifest.json"
            item = tarfile.TarInfo(name)
            item.size = len(raw)
            if defect == "pax" and name == "manifest.json":
                item.pax_headers = {"comment": "unsupported extension"}
            if defect == "link" and name == "manifest.json":
                item.type = tarfile.SYMTYPE
                item.linkname = "index.json"
                item.size = 0
            tar.addfile(item, io.BytesIO(raw))
    if defect == "trailer":
        with path.open("ab") as s:
            s.write(b"nonzero" + b"\0" * 505)
    return {"filename": FILENAME, "source_commit": SOURCE,
            "archive_digest": digest(path.read_bytes()), "image_id": outer["digest"]}, main, c


class ProfileTests(unittest.TestCase):
    def test_exact_stage_profile_distinguishes_index_manifest_and_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / FILENAME
            entry, main, c = fixture(path)
            result = p._profile(path, entry)
            self.assertEqual(result["expected_stage_tag"], TAG)
            self.assertEqual(result["oci_index_digest"], entry["image_id"])
            self.assertEqual(result["linux_manifest_digest"], main["digest"])
            self.assertEqual(result["linux_config_digest"], c["digest"])
            self.assertEqual(len({result[k] for k in ("oci_index_digest", "linux_manifest_digest",
                                                       "linux_config_digest")}), 3)

    def test_reject_all_alternative_tags_or_hidden_archive_content(self):
        failures = ("alternate-oci-tag", "alternate-docker-tag", "nested-extra-tag", "repositories",
                    "duplicate-json", "unused", "changed-blob", "noncanonical", "link", "trailer", "pax")
        for defect in failures:
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / FILENAME
                entry, _, _ = fixture(path, defect)
                with self.assertRaises(p.ImportRefused):
                    p._profile(path, entry)

    def test_wrong_pinned_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / FILENAME
            entry, _, _ = fixture(path)
            with self.assertRaises(p.ImportRefused):
                p._profile(path, {**entry, "image_id": "sha256:" + "0" * 64})


class FreezeTests(unittest.TestCase):
    def test_frozen_file_exclusive_copy_and_digest(self):
        # Only mock the root ownership check, never privilege or actual Host.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "src", root / "dst"
            src.write_bytes(b"private source")
            src.chmod(0o600)
            original_fstat, original_lstat = os.fstat, Path.lstat

            def root_owner(s):
                return types.SimpleNamespace(**{
                    key: (0 if key == "st_uid" else getattr(s, key))
                    for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns",
                                "st_uid", "st_mode", "st_nlink")})

            with patch.object(p.os, "fstat", side_effect=lambda fd: root_owner(original_fstat(fd))), \
                    patch.object(p.Path, "lstat", lambda path: root_owner(original_lstat(path))):
                self.assertEqual(p._file(src, digest(b"private source"), 1024, destination=dst), 14)
                self.assertEqual(dst.read_bytes(), src.read_bytes())
                with self.assertRaises(FileExistsError):
                    p._file(src, digest(b"private source"), 1024, destination=dst)
                with self.assertRaises(p.ImportRefused):
                    p._file(src, digest(b"wrong"), 1024)
                alias = root / "alias"
                os.link(src, alias)
                with self.assertRaises(p.ImportRefused):
                    p._file(src, digest(b"private source"), 1024)


class TransactionTests(unittest.TestCase):
    def run_case(self, defect=None, load=False, push=False):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            slot = root / "slot"
            prep = slot / "import-preparation"
            inputs = slot / "inputs"
            prep.mkdir(parents=True)
            inputs.mkdir()
            archive = inputs / FILENAME
            entry, _, _ = fixture(archive)
            bundle = inputs / (FILENAME + ".attestation.jsonl")
            bundle.write_bytes(b"synthetic mocked bundle")
            before = {"filename": "anyflip-web_v0.2.0-rc.117_linux_amd64.docker.tar",
                      "source_commit": "a" * 40, "archive_digest": "sha256:" + "1"*64,
                      "image_id": "sha256:" + "2"*64}
            pair = {"schema_version": 1, "kind": v.ROTATION_KIND, "application": a.APP,
                    "environment": "staging", "from": before, "to": entry}
            intent = {"synthetic": "already verified final rotation intent"}
            if push:
                intent["publication_events"]={"from":"workflow_dispatch","to":"push"}
            receipt = a._receipt_for(intent, pair)
            req = {"schema_version": 1, "kind": "rcat.anyflip.stage.import_preparation_intent",
                   "application": a.APP, "environment": "staging", "rotation_inputs_sha256": a._digest(pair),
                   "intent_sha256": a._digest(intent), "artifact_verification_sha256": a._digest(receipt),
                   "candidate_archive_digest": entry["archive_digest"],
                   "candidate_bundle_digest": digest(bundle.read_bytes()), "maintenance": a.MAINTENANCE}
            if defect == "bad-intent":
                req["environment"] = "production"
            if defect == "bad-receipt":
                receipt["intent_sha256"] = "wrong"
            (slot / "artifact-verification.json").write_text(json.dumps(receipt))
            (slot / "import-intent.json").write_text(json.dumps(req))
            if defect == "occupied":
                (prep / "attempt.json").write_text("prior")
            stack.enter_context(patch.object(a, "SLOT", slot))
            stack.enter_context(patch.object(a, "_intent", return_value=(intent, pair)))
            stack.enter_context(patch.object(a, "_protected_dir"))
            stack.enter_context(patch.object(a, "_protected_file"))
            stack.enter_context(patch.object(a, "_no_mount_below"))
            stack.enter_context(patch.object(v.archive_verifier, "_trusted_temp", return_value=str(root)))
            original_fstat, original_lstat = os.fstat, Path.lstat

            def root_owner(s):
                return types.SimpleNamespace(**{
                    key: (0 if key == "st_uid" else getattr(s, key))
                    for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns",
                                "st_uid", "st_mode", "st_nlink")})

            # Mock ownership only inside the private-file custody helper;
            # real journal and tar parsing are unmocked.
            orig_file = p._file

            def read_private(*args, **kwargs):
                with patch.object(p.os, "fstat", side_effect=lambda fd: root_owner(original_fstat(fd))), \
                        patch.object(p.Path, "lstat", lambda path: root_owner(original_lstat(path))):
                    return orig_file(*args, **kwargs)
            stack.enter_context(patch.object(p, "_file", side_effect=read_private))
            archive.chmod(0o600)
            bundle.chmod(0o600)
            verified = {"status": "signed_staging_archive_verified",
                        "source_commit": SOURCE, "archive_digest": entry["archive_digest"],
                        "image_id": entry["image_id"], "production_execution_enabled": False,
                        "docker_image_loaded": False}

            def attestation(path, sha, archive_digest, image_id, **kwargs):
                self.assertEqual(path, prep / FILENAME)
                self.assertEqual(path.read_bytes(), archive.read_bytes())
                self.assertEqual(kwargs["protected_offline_bundle"], prep / bundle.name)
                self.assertTrue(kwargs["require_svelte_only"])
                self.assertEqual(kwargs.get("expected_event"),"push" if push else None)
                if defect == "attestation":
                    return {}
                if defect == "tamper":
                    path.write_bytes(b"tampered")
                if defect == "journal":
                    (prep / "attempt.json").write_text("{}")
                return verified

            signer = stack.enter_context(patch.object(v.archive_verifier, "verify_archive",
                                                       side_effect=attestation))
            docker = stack.enter_context(patch.object(a, "_docker", side_effect=AssertionError("Docker forbidden")))
            if defect:
                with self.assertRaises((p.ImportRefused, OSError)):
                    p._prepare(a, v)
                self.assertFalse((prep / "plan.json").exists())
                if defect in ("bad-intent", "bad-receipt"):
                    self.assertFalse((prep / "attempt.json").exists())
                    signer.assert_not_called()
                else:
                    self.assertTrue((prep / "attempt.json").exists())
            else:
                plan = p._prepare(a, v)
                self.assertEqual(json.loads((prep / "plan.json").read_text()), plan)
                self.assertEqual(plan["candidate"], entry)
                self.assertEqual(plan["expected_stage_tag"], TAG)
                for key in ("docker_image_loaded", "host_image_import_verified",
                            "staging_execution_enabled", "production_execution_enabled"):
                    self.assertIs(plan[key], False)
                self.assertEqual((prep / FILENAME).read_bytes(), archive.read_bytes())
                with self.assertRaises(p.ImportRefused):
                    p._prepare(a, v)
                signer.assert_called_once()
            docker.assert_not_called()
            if load:
                docker.reset_mock()
                docker.side_effect = ["", "loaded"]
                with patch.object(p, "_require_containerd"), patch.object(a, "_context", return_value=("fixed", "receipt")), patch.object(a, "_image") as check:
                    result = p._load_prepared(a, ("fixed", None, v), a._digest(plan))
                    self.assertEqual(result["status"], "loaded")
                    self.assertTrue((prep / "load-result.json").exists())
                    self.assertEqual(docker.call_args.args[1], ["image", "load", "--input", str(prep / FILENAME)])
                    check.assert_called_once_with("fixed", entry, strict=True)
                    with self.assertRaises(p.ImportRefused):
                        p._load_prepared(a, ("fixed", None, v), a._digest(plan))

    def test_import_prepared_exact_candidate_once(self):
        self.run_case(load=True)

    def test_prepare_exact_push_candidate_preserves_provenance_event(self):
        self.run_case(push=True,load=True)

    def test_prepare_exact_candidate_without_docker_and_no_replay(self):
        self.run_case()

    def test_refuse_missing_approval_receipt_or_fresh_area(self):
        for defect in ("bad-intent", "bad-receipt", "occupied"):
            with self.subTest(defect=defect):
                self.run_case(defect)

    def test_failed_verification_integrity_or_journal_never_publishes_plan(self):
        for defect in ("attestation", "tamper", "journal"):
            with self.subTest(defect=defect):
                self.run_case(defect)


if __name__ == "__main__":
    unittest.main()
