"""Focused OCI-layout tests for independent AnyFlip release-candidate consumer."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify-attested-staging-archive.py"
spec = importlib.util.spec_from_file_location("stage_archive_verifier", SCRIPT)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)

SOURCE = "b" * 40
FILENAME = "anyflip-web_v0.2.0-rc.115_linux_amd64.docker.tar"


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def create_archive(path, *, source=SOURCE, tag_source=SOURCE,
                   duplicate=False, corrupt_layer=False, labels=None):
    """Minimal real-shape OCI Docker-save, with distinct index and config IDs."""
    blobs = {}

    def blob(raw):
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        blobs["blobs/sha256/" + digest[7:]] = raw
        return {"digest": digest, "size": len(raw)}

    layer = blob(b"compressed-layer-placeholder")
    config = blob(_json({
        "architecture": "amd64", "os": "linux",
        "config": {"Labels": {"org.opencontainers.image.revision": source, **(labels or {})}},
    }))
    manifest = blob(_json({
        "schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": {**config, "mediaType": "application/vnd.oci.image.config.v1+json"},
        "layers": [{**layer, "mediaType": "application/vnd.oci.image.layer.v1.tar+gzip"}],
    }))
    nested_index = blob(_json({
        "schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [{
            **manifest, "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "platform": {"os": "linux", "architecture": "amd64"},
        }],
    }))
    index = _json({
        "schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [{
            **nested_index, "mediaType": "application/vnd.oci.image.index.v1+json",
        }],
    })
    docker_manifest = _json([{
        "Config": "blobs/sha256/" + config["digest"][7:],
        "RepoTags": ["rcat-anyflip-staging:sha-" + tag_source],
        "Layers": ["blobs/sha256/" + layer["digest"][7:]],
    }])
    if corrupt_layer:
        blobs["blobs/sha256/" + layer["digest"][7:]] = b"tampered!"
    entries = [
        ("oci-layout", _json({"imageLayoutVersion": "1.0.0"})),
        ("index.json", index),
        ("manifest.json", docker_manifest),
    ] + list(blobs.items())
    if duplicate:
        entries += [("manifest.json", docker_manifest)]
    with tarfile.open(path, "w") as archive:
        for name, raw in entries:
            entry = tarfile.TarInfo(name)
            entry.size = len(raw)
            archive.addfile(entry, io.BytesIO(raw))
    archive_digest = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    return archive_digest, nested_index["digest"]


class SignedDockerArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / FILENAME

    def test_verified_bundle_identity_exact_cert_numeric_ids_and_subject(self):
        digest = "sha256:" + "1" * 64
        uri = f"https://github.com/{verifier.WORKFLOW}@refs/heads/main"
        cert = {"sourceRepositoryIdentifier": "1426390606",
                "sourceRepositoryOwnerIdentifier": "48784420",
                "sourceRepositoryOwnerURI": "https://github.com/yiwssx",
                "sourceRepositoryURI": f"https://github.com/{verifier.REPOSITORY}",
                "sourceRepositoryRef": "refs/heads/main",
                "sourceRepositoryDigest": SOURCE, "buildSignerDigest": SOURCE,
                "buildConfigDigest": SOURCE, "buildConfigURI": uri,
                "buildSignerURI": uri, "subjectAlternativeName": uri,
                "issuer": "https://token.actions.githubusercontent.com",
                "runnerEnvironment": "github-hosted", "buildTrigger": "workflow_dispatch"}
        statement = {"predicateType": "https://slsa.dev/provenance/v1",
                     "subject": [{"name": self.path.name, "digest": {"sha256": digest[7:]}}]}
        evidence = {"signature": {"certificate": cert}, "statement": statement,
                    "verifiedTimestamps": [{"type": "Tlog"}]}
        def check():
            verifier._verified_bundle_identity(_json([{"verificationResult": evidence}]),
                                              self.path, SOURCE, digest)
        check()
        # Legacy path stays manual-only; a caller must bind the push event.
        cert["buildTrigger"] = "push"
        with self.assertRaises(verifier.ArtifactRefused):
            check()
        verifier._verified_bundle_identity(_json([{"verificationResult": evidence}]),
            self.path, SOURCE, digest, expected_event="push")
        with self.assertRaises(verifier.ArtifactRefused):
            verifier._verified_bundle_identity(_json([{"verificationResult": evidence}]),
                self.path, SOURCE, digest, expected_event="pull_request")
        cert["buildTrigger"] = "workflow_dispatch"
        with self.assertRaises(verifier.ArtifactRefused):
            verifier._verified_bundle_identity(_json([{"verificationResult": evidence}]),
                self.path, SOURCE, digest, expected_event="push")
        for k in cert:
            original = cert[k]
            cert[k] = "wrong"
            with self.subTest(k=k), self.assertRaises(verifier.ArtifactRefused):
                check()
            cert[k] = original
        evidence["verifiedTimestamps"] = []
        with self.assertRaises(verifier.ArtifactRefused):
            check()
        evidence["verifiedTimestamps"] = [{"type": "Tlog"}]
        statement["subject"][0]["digest"]["sha256"] = "0" * 64
        with self.assertRaises(verifier.ArtifactRefused):
            check()

    @patch.object(verifier, "_verify_attestation")
    @patch.object(verifier, "_verify_protected_offline_attestation")
    def test_protected_bundle_uses_frozen_archive_and_not_online_legacy(self, bundle_verify, old):
        archive_digest, index_id = create_archive(self.path)
        bundle = self.path.with_name(self.path.name + ".attestation.jsonl")
        with patch.object(verifier, "_trusted_temp", return_value=str(self.path.parent)):
            verifier.verify_archive(self.path, SOURCE, archive_digest, index_id,
                                    protected_offline_bundle=bundle)
        old.assert_not_called()
        bundle_verify.assert_called_once()
        frozen, sha, digest, actual_bundle = bundle_verify.call_args.args
        self.assertNotEqual(frozen, self.path)
        self.assertEqual((frozen.name, sha, digest, actual_bundle),
                         (self.path.name, SOURCE, archive_digest, bundle))

    @patch.object(verifier, "_verify_protected_offline_attestation")
    def test_push_requires_explicit_offline_provenance(self, bundle_verify):
        digest, image = create_archive(self.path)
        with self.assertRaises(verifier.ArtifactRefused):
            verifier.verify_archive(self.path, SOURCE, digest, image, expected_event="push")
        bundle = self.path.with_name("bundle.jsonl")
        with patch.object(verifier, "_trusted_temp", return_value=str(self.path.parent)):
            verifier.verify_archive(self.path, SOURCE, digest, image,
                                    protected_offline_bundle=bundle, expected_event="push")
        self.assertEqual(bundle_verify.call_args.kwargs, {"expected_event": "push"})

    @patch.object(verifier, "_verify_attestation")
    def test_genuine_oci_shape_binds_archive_index_id_source_and_tag(self, verify):
        archive_digest, index_id = create_archive(self.path)
        result = verifier.verify_archive(self.path, SOURCE, archive_digest, index_id)
        self.assertEqual(result["status"], "signed_staging_archive_verified")
        self.assertEqual(result["image_id"], index_id)
        self.assertFalse(result["docker_image_loaded"])
        verify.assert_called_once()
        self.assertEqual(verify.call_args.args[1], SOURCE)

    @patch.object(verifier, "_verify_attestation")
    def test_new_candidate_requires_signed_svelte_only_source_and_frontend_labels(self, verify):
        valid = {
            "org.opencontainers.image.source": "https://github.com/yiwssx/anyflip-downloader",
            "th.ac.rcat.anyflip.frontend": "svelte-only",
        }
        digest, image_id = create_archive(self.path, labels=valid)
        result = verifier.verify_archive(self.path, SOURCE, digest, image_id,
                                         require_svelte_only=True)
        self.assertEqual(result["image_id"], image_id)
        self.assertFalse(result["production_execution_enabled"])
        verify.assert_called_once()

        for labels in ({}, {"org.opencontainers.image.source": valid["org.opencontainers.image.source"]},
                       {"th.ac.rcat.anyflip.frontend": "svelte-only"},
                       {**valid, "th.ac.rcat.anyflip.frontend": "legacy"},
                       {**valid, "org.opencontainers.image.source": "https://github.com/not/trusted"}):
            with self.subTest(labels=labels), self.assertRaisesRegex(
                    verifier.ArtifactRefused, "required Svelte-only"):
                digest, image_id = create_archive(self.path, labels=labels)
                verifier.verify_archive(self.path, SOURCE, digest, image_id, require_svelte_only=True)

    @patch.object(verifier, "_verify_attestation")
    def test_archive_tampering_refused_before_attestation(self, verify):
        _, index_id = create_archive(self.path)
        with self.assertRaises(verifier.ArtifactRefused):
            verifier.verify_archive(self.path, SOURCE, "sha256:" + "0" * 64, index_id)
        verify.assert_not_called()

    @patch.object(verifier, "_verify_attestation")
    def test_wrong_config_source_or_docker_tag_refused(self, _):
        for kwargs in ({"source": "f" * 40}, {"tag_source": "e" * 40}):
            digest, image_id = create_archive(self.path, **kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(verifier.ArtifactRefused):
                verifier.verify_archive(self.path, SOURCE, digest, image_id)

    @patch.object(verifier, "_verify_attestation")
    def test_wrong_index_id_and_duplicate_manifest_refused(self, _):
        digest, image_id = create_archive(self.path)
        with self.assertRaises(verifier.ArtifactRefused):
            verifier.verify_archive(self.path, SOURCE, digest, "sha256:" + "c" * 64)
        digest, image_id = create_archive(self.path, duplicate=True)
        with self.assertRaises(verifier.ArtifactRefused):
            verifier.verify_archive(self.path, SOURCE, digest, image_id)

    @patch.object(verifier, "_verify_attestation")
    def test_content_addressed_layer_corruption_refused(self, _):
        digest, image_id = create_archive(self.path, corrupt_layer=True)
        with self.assertRaises(verifier.ArtifactRefused):
            verifier.verify_archive(self.path, SOURCE, digest, image_id)

    @patch.object(verifier, "_verify_attestation",
                  side_effect=verifier.ArtifactRefused("no signature"))
    def test_missing_gitHub_attestation_refused(self, _):
        digest, image_id = create_archive(self.path)
        with self.assertRaises(verifier.ArtifactRefused):
            verifier.verify_archive(self.path, SOURCE, digest, image_id)


if __name__ == "__main__":
    unittest.main()


class ReleaseHandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.checkout = SCRIPT.parents[1]
        self.dist = Path(tmp.name)
        self.version = "v0.2.0-rc.115"
        self.stage = self.dist / "staging" / FILENAME
        self.stage.parent.mkdir()
        self.valid_stage()
        for name, source in {"RELEASE_CHECKLIST.md": "docs/RELEASE_CHECKLIST.md",
                             "CHANGELOG.md": "CHANGELOG.md"}.items():
            (self.dist / name).write_bytes((self.checkout / source).read_bytes())
        self.cli = []
        for target in ("linux_amd64", "linux_arm64", "windows_amd64.exe", "darwin_arm64"):
            name = f"anyflip-downloader_{self.version}_{target}"
            (self.dist / name).write_text(target)
            self.cli.append(name)
        self.write_cli_sums()
        spec = importlib.util.spec_from_file_location(
            "handoff", self.checkout / "scripts/check-anyflip-release-handoff.py")
        self.guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.guard)

    def valid_stage(self, **changes):
        digest, image = create_archive(self.stage, labels={
            "org.opencontainers.image.source": "https://github.com/yiwssx/anyflip-downloader",
            "th.ac.rcat.anyflip.frontend": "svelte-only",
        }, **changes)
        self.stage.with_suffix(".tar.sha256").write_text(f"{digest[7:]}  {FILENAME}\n")
        self.stage.with_suffix(".tar.image-id").write_text(image+"\n")
        self.stage.with_suffix(".tar.source-sha").write_text(SOURCE+"\n")

    def write_cli_sums(self):
        expected = "".join(f"{hashlib.sha256((self.dist / name).read_bytes()).hexdigest()}  {name}\n"
                           for name in sorted(self.cli))
        (self.dist / "SHA256SUMS").write_text(expected)

    def verify(self):
        return self.guard.validate(self.dist, self.checkout, self.version, SOURCE)

    def test_transported_bytes_bound_even_when_internal_checksums_are_replaced(self):
        digest = self.verify()
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertEqual(digest, self.verify())
        (self.dist / self.cli[0]).write_text("changed transport payload")
        with self.assertRaises(ValueError):
            self.verify()
        self.write_cli_sums()
        self.assertNotEqual(digest, self.verify())

    def test_foreign_image_with_recomputed_checksum_refused_before_signing(self):
        self.valid_stage(source="a"*40)
        with self.assertRaises(ValueError):
            self.verify()

    def test_coherent_digest_with_corrupt_oci_layer_refused(self):
        self.valid_stage(corrupt_layer=True)
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_source_version_extra_files_and_symlink_refused(self):
        with self.assertRaises(ValueError):
            self.guard.validate(self.dist, self.checkout, "v0.2.0-rc.119", SOURCE)
        with self.assertRaises(ValueError):
            self.guard.validate(self.dist, self.checkout, self.version, "a"*40)
        extra = self.dist / "unexpected.py"
        extra.write_text("print('not executable by verifier')")
        with self.assertRaises(ValueError):
            self.verify()
        extra.unlink()
        p = self.dist / self.cli[0]
        p.unlink()
        p.symlink_to(self.dist / self.cli[1])
        with self.assertRaises(ValueError):
            self.verify()

    def test_workflow_does_not_execute_candidate_with_attestation_permission(self):
        workflow = (self.checkout / ".github/workflows/release.yml").read_text()
        build, signing = workflow.split("\n  attest:\n")
        self.assertIn("go test -race -count=1 ./...", build)
        self.assertIn('docker build --platform linux/amd64', build)
        self.assertNotIn("id-token: write", build)
        self.assertNotIn("attestations: write", build)
        self.assertIn("name: Validate, attest and package candidate", signing)
        self.assertIn("needs: candidate", signing)
        self.assertIn("id-token: write", signing)
        self.assertNotIn("go test", signing)
        self.assertNotIn("docker run", signing)
        self.assertNotIn("docker build", signing)
        self.assertIn("${{ needs.candidate.outputs.handoff-digest }}", signing)
        self.assertIn('test "$actual" = "$HANDOFF_DIGEST"', signing)
        self.assertIn("anyflip-candidate-${{ ", signing)
