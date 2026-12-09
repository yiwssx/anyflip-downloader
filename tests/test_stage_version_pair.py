"""Focused source-only tests for the TWO-version signed archive gate."""
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

FILE = Path(__file__).resolve().parents[1] / "scripts" / "verify-stage-version-pair.py"
spec = importlib.util.spec_from_file_location("verified_stage_pair", FILE)
pair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pair)

SHA_A, SHA_B = "a" * 40, "b" * 40


def entry(version, source, idx):
    return {
        "filename": f"anyflip-web_{version}_linux_amd64.docker.tar",
        "source_commit": source,
        "archive_digest": "sha256:" + str(idx) * 64,
        "image_id": "sha256:" + str(idx + 2) * 64,
    }


class PairReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.request = {
            "schema_version": 1,
            "kind": "rcat.anyflip.stage.signed_version_pair",
            "application": "anyflip-downloader",
            "environment": "staging",
            "from": entry("v0.2.0-rc.115", SHA_A, 1),
            "to": entry("v0.2.0-rc.116", SHA_B, 2),
        }
        self.path = self.base / "version-pair.json"

    def save(self):
        self.path.write_text(json.dumps(self.request))
        for key in ("from", "to"):
            (self.base / self.request[key]["filename"]).touch()

    def fake_verifier(self, path, source, archive, image):
        return {
            "status": "signed_staging_archive_verified",
            "source_commit": source,
            "archive_digest": archive,
            "image_id": image,
        }

    def test_two_different_signed_files_make_data_only_pair(self):
        self.save()
        with patch.object(pair.archive_verifier, "verify_archive", side_effect=self.fake_verifier) as fn:
            result = pair.verify_version_pair(self.path)
        self.assertEqual(fn.call_count, 2)
        self.assertEqual(result["status"], "two_signed_staging_archive_inputs_verified")
        for key in ("host_image_import_verified", "host_volume_backup_restore_verified",
                    "versioned_switch_authorized", "rollback_execution_enabled",
                    "production_execution_enabled"):
            self.assertFalse(result[key])

    def test_same_source_image_or_archive_refused_before_verifier(self):
        for field in ("source_commit", "image_id", "archive_digest", "filename"):
            with self.subTest(field=field):
                self.request["to"][field] = self.request["from"][field]
                self.save()
                with patch.object(pair.archive_verifier, "verify_archive") as fn:
                    with self.assertRaises(pair.VersionPairRefused):
                        pair.verify_version_pair(self.path)
                    fn.assert_not_called()
                self.request["to"] = entry("v0.2.0-rc.116", SHA_B, 2)

    def test_non_stage_and_extra_authority_refused(self):
        for update in ({"environment": "production"}, {"command": "docker load"},
                       {"schema_version": True}, {"kind": "rcat.stage.execute.request"}):
            with self.subTest(update=update):
                self.save()
                doc = json.loads(self.path.read_text())
                doc.update(update)
                self.path.write_text(json.dumps(doc))
                with patch.object(pair.archive_verifier, "verify_archive") as fn:
                    with self.assertRaises(pair.VersionPairRefused):
                        pair.verify_version_pair(self.path)
                    fn.assert_not_called()

    def test_missing_archive_and_malicious_filename_refused(self):
        self.save()
        (self.base / self.request["to"]["filename"]).unlink()
        with patch.object(pair.archive_verifier, "verify_archive") as fn:
            with self.assertRaises(pair.VersionPairRefused):
                pair.verify_version_pair(self.path)
            fn.assert_not_called()
        self.request["to"]["filename"] = "../staging-secret.env"
        # Never create the malicious filename on disk, even in this test.
        self.path.write_text(json.dumps(self.request))
        with patch.object(pair.archive_verifier, "verify_archive") as fn:
            with self.assertRaises(pair.VersionPairRefused):
                pair.verify_version_pair(self.path)
            fn.assert_not_called()

    def test_signature_failure_stops_without_false_success(self):
        self.save()
        with patch.object(pair.archive_verifier, "verify_archive",
                          side_effect=pair.archive_verifier.ArtifactRefused("no GitHub attestation")) as fn:
            with self.assertRaises(pair.archive_verifier.ArtifactRefused):
                pair.verify_version_pair(self.path)
            fn.assert_called_once()


class RotationInputsReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.base.chmod(0o700)
        self.manifest = self.base / "rotation.json"
        self.request = {
            "schema_version": 1,
            "kind": pair.ROTATION_KIND,
            "application": "anyflip-downloader",
            "environment": "staging",
            "from": entry("v1.0.0-rc.1", SHA_A, 1),
            "to": entry("v1.0.0-rc.2", SHA_B, 2),
        }

    def save(self):
        self.manifest.write_text(json.dumps(self.request), encoding="utf-8")
        self.manifest.chmod(0o600)
        for side in ("from", "to"):
            archive = self.base / self.request[side]["filename"]
            archive.write_bytes(b"synthetic data for mocked archive verification")
            archive.chmod(0o600)
        return pair._canonical_digest(self.request)

    def fake_verifier(self, path, source, archive, image, *, require_svelte_only):
        return {
            "status": "signed_staging_archive_verified",
            "source_commit": source,
            "archive_digest": archive,
            "image_id": image,
            "docker_image_loaded": False,
            "production_execution_enabled": False,
        }

    def test_new_rotation_requires_strict_svelte_both_and_no_host_authorization(self):
        digest = self.save()
        with patch.object(pair.archive_verifier, "verify_archive", side_effect=self.fake_verifier) as fn:
            result = pair.verify_rotation_inputs(self.manifest, digest)
        self.assertEqual([c.kwargs["require_svelte_only"] for c in fn.call_args_list], [True, True])
        self.assertEqual(result["kind"], "rcat.anyflip.stage.rotation_inputs_result")
        self.assertEqual(result["rotation_inputs_sha256"], digest)
        self.assertEqual(result["to_profile"], "svelte-only")
        for key in ("independent_owner_authority_verified", "protected_current_runtime_verified",
                    "host_image_import_verified", "host_volume_backup_restore_verified",
                    "versioned_switch_authorized", "rollback_execution_enabled",
                    "production_execution_enabled"):
            self.assertIs(result[key], False)

    def test_explicit_events_require_protected_offline_and_match_each_side(self):
        digest = self.save()
        events = {"from": "workflow_dispatch", "to": "push"}
        with self.assertRaises(pair.VersionPairRefused):
            pair.verify_rotation_inputs(self.manifest, digest, expected_events=events)
        for side in ("from", "to"):
            bundle = self.base / (self.request[side]["filename"] + ".attestation.jsonl")
            bundle.write_bytes(b"fixture")
            bundle.chmod(0o600)
        def verify(path, source, archive, image, **kwargs):
            return self.fake_verifier(path, source, archive, image,
                                      require_svelte_only=kwargs["require_svelte_only"])
        # Use a disposable local fixture, never a Host grant or real signature.
        with patch.object(pair.os, "geteuid", return_value=0), \
             patch.object(pair, "_private_input"), \
             patch.object(pair.archive_verifier, "verify_archive", side_effect=verify) as fn:
            pair._verify_rotation_inputs_in_root(self.base, self.manifest.name, digest,
                protected_offline=True, expected_events=events)
        self.assertEqual([x.kwargs["expected_event"] for x in fn.call_args_list],
                         ["workflow_dispatch", "push"])

    def test_exact_historical_ab_can_only_be_starting_point(self):
        historical = json.loads(pair.HISTORICAL_PAIR.read_text())
        self.request["from"] = historical["from"]
        digest = self.save()
        with patch.object(pair.archive_verifier, "verify_archive", side_effect=self.fake_verifier) as fn:
            result = pair.verify_rotation_inputs(self.manifest, digest)
        self.assertEqual([c.kwargs["require_svelte_only"] for c in fn.call_args_list], [False, True])
        self.assertEqual(result["from_profile"], "historical-ab")

        self.request["from"], self.request["to"] = self.request["to"], historical["to"]
        digest = self.save()
        with patch.object(pair.archive_verifier, "verify_archive") as fn:
            with self.assertRaisesRegex(pair.VersionPairRefused, "not a new Svelte"):
                pair.verify_rotation_inputs(self.manifest, digest)
        fn.assert_not_called()

    def test_similar_but_not_exact_historical_identity_must_pass_strict_svelte(self):
        historical = json.loads(pair.HISTORICAL_PAIR.read_text())
        self.request["from"] = {**historical["from"], "image_id": "sha256:" + "f" * 64}
        digest = self.save()
        with patch.object(pair.archive_verifier, "verify_archive", side_effect=self.fake_verifier) as fn:
            pair.verify_rotation_inputs(self.manifest, digest)
        self.assertTrue(fn.call_args_list[0].kwargs["require_svelte_only"])

    def test_changed_plan_wrong_digest_production_or_extra_field_refused(self):
        digest = self.save()
        for field, value in (("environment", "production"), ("kind", "rcat.anyflip.stage.signed_version_pair"),
                             ("owner_approved", True), ("schema_version", True)):
            original = dict(self.request)
            self.request[field] = value
            modified_digest = self.save()
            with patch.object(pair.archive_verifier, "verify_archive") as fn:
                with self.assertRaises(pair.VersionPairRefused):
                    pair.verify_rotation_inputs(self.manifest, modified_digest)
                fn.assert_not_called()
            self.request = original
        self.save()
        with patch.object(pair.archive_verifier, "verify_archive") as fn:
            with self.assertRaisesRegex(pair.VersionPairRefused, "expected digest"):
                pair.verify_rotation_inputs(self.manifest, "sha256:" + "a" * 64)
            fn.assert_not_called()
        self.assertEqual(pair._canonical_digest(self.request), digest)

    def test_duplicate_fields_disallowed_even_when_canonical_digest_same(self):
        digest = self.save()
        self.manifest.write_text(self.manifest.read_text().replace(
            '"environment": "staging"', '"environment": "production", "environment": "staging"'))
        with patch.object(pair.archive_verifier, "verify_archive") as fn:
            with self.assertRaisesRegex(pair.VersionPairRefused, "duplicate"):
                pair.verify_rotation_inputs(self.manifest, digest)
            fn.assert_not_called()

    def test_shared_or_symlinked_archive_refused_without_attestation(self):
        digest = self.save()
        target = self.base / self.request["to"]["filename"]
        target.chmod(0o644)
        with patch.object(pair.archive_verifier, "verify_archive") as fn:
            with self.assertRaisesRegex(pair.VersionPairRefused, "private owned"):
                pair.verify_rotation_inputs(self.manifest, digest)
            fn.assert_not_called()
        target.unlink()
        target.symlink_to(self.base / self.request["from"]["filename"])
        with patch.object(pair.archive_verifier, "verify_archive") as fn:
            with self.assertRaises(pair.VersionPairRefused):
                pair.verify_rotation_inputs(self.manifest, digest)
            fn.assert_not_called()

    def test_parent_rename_cannot_redirect_checked_private_inputs(self):
        digest = self.save()
        # Simulate another user with write access to the parent of the private
        # directory, but not the private directory contents. After all custody
        # checks, redirect the original path to other publicly readable files.
        replacement = self.base.with_name(self.base.name + "-replacement")
        original_path = self.base.with_name(self.base.name + "-original")
        replacement.mkdir()
        self.addCleanup(lambda: shutil.rmtree(original_path, ignore_errors=True))
        for side in ("from", "to"):
            filename = self.request[side]["filename"]
            other = replacement / filename
            other.write_bytes((self.base / filename).read_bytes())
            other.chmod(0o644)
        original_historical = pair._historical_baseline
        renamed = False

        def rename_once(entry):
            nonlocal renamed
            if not renamed:
                self.base.rename(original_path)
                replacement.rename(self.base)
                renamed = True
            return original_historical(entry)

        def verify_checked(path, *args, **kwargs):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.stat().st_ino,
                             (original_path / path.name).stat().st_ino)
            return self.fake_verifier(path, *args, **kwargs)

        with patch.object(pair, "_historical_baseline", side_effect=rename_once):
            with patch.object(pair.archive_verifier, "verify_archive",
                              side_effect=verify_checked) as fn:
                result = pair.verify_rotation_inputs(self.manifest, digest)
        self.assertEqual(fn.call_count, 2)
        self.assertEqual(result["rotation_inputs_sha256"], digest)

    def test_same_identity_or_unsigned_candidate_cannot_be_eligible(self):
        for key in ("source_commit", "image_id", "archive_digest", "filename"):
            with self.subTest(key=key):
                previous = self.request["to"][key]
                self.request["to"][key] = self.request["from"][key]
                digest = self.save()
                with patch.object(pair.archive_verifier, "verify_archive") as fn:
                    with self.assertRaisesRegex(pair.VersionPairRefused, "distinct"):
                        pair.verify_rotation_inputs(self.manifest, digest)
                    fn.assert_not_called()
                self.request["to"][key] = previous
        digest = self.save()
        with patch.object(pair.archive_verifier, "verify_archive",
                          side_effect=pair.archive_verifier.ArtifactRefused("signature denied")):
            with self.assertRaises(pair.archive_verifier.ArtifactRefused):
                pair.verify_rotation_inputs(self.manifest, digest)

    def test_mismatched_result_never_promotes_to_rotation_receipt(self):
        digest = self.save()
        def unsafe_verifier(*args, **kwargs):
            result = self.fake_verifier(*args, **kwargs)
            result["docker_image_loaded"] = True
            return result
        with patch.object(pair.archive_verifier, "verify_archive", side_effect=unsafe_verifier):
            with self.assertRaisesRegex(pair.VersionPairRefused, "receipt disagrees"):
                pair.verify_rotation_inputs(self.manifest, digest)


if __name__ == "__main__":
    unittest.main()
