"""Synthetic source-only checkpoint proof; no root privilege or Docker."""
from contextlib import ExitStack
import importlib.util
import json
import os
from pathlib import Path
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


a = load("deploy/staging/anyflip-reusable-stage-adapter.py", "adapter")
c = load("deploy/staging/anyflip-stopped-rotation-checkpoint.py", "checkpoint")
v = load("scripts/verify-stage-version-pair.py", "pair")
FIXED = types.SimpleNamespace(PROJECT="rcat-anyflip-staging", VOLUME="rcat-anyflip-staging-jobs")
HELPERS = (FIXED, None, v)
BEFORE = {"filename": "anyflip-web_v0.2.0-rc.118_linux_amd64.docker.tar",
          "source_commit": "a" * 40, "archive_digest": "sha256:" + "1" * 64,
          "image_id": "sha256:" + "2" * 64}
AFTER = {"filename": "anyflip-web_v0.2.0-rc.119_linux_amd64.docker.tar",
         "source_commit": "b" * 40, "archive_digest": "sha256:" + "3" * 64,
         "image_id": "sha256:" + "4" * 64}
PAIR = {"schema_version": 1, "kind": v.ROTATION_KIND, "application": a.APP,
        "environment": "staging", "from": BEFORE, "to": AFTER}
REQUEST = {"schema_version": 1, "kind": "rcat.anyflip.stage.checkpoint_intent",
           "application": a.APP, "environment": "staging", "rotation_inputs_sha256": a._digest(PAIR),
           "scratch_volume": c.SCRATCH, "scratch_created_at": "2026-11-30T00:00:00Z",
           "maintenance": a.MAINTENANCE}
PRESERVATION_REQUEST = {**REQUEST, "kind": a.PRESERVATION_INTENT_KIND,
                        "prior_work_acknowledgement": a.PRESERVATION_ACK}
EPOCH = {"container_id": "f" * 64, "started_at": "2026-11-29T15:00:00.123456789Z",
         "finished_at": "2026-11-30T15:00:00.123456789Z"}


class CopyTests(unittest.TestCase):
    def test_real_fd_copy_hash_metadata_root_and_empty_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src, dst = root / "src", root / "dst"
            src.mkdir(); dst.mkdir()
            child = src / "child"
            child.mkdir()
            (child / "empty").mkdir()
            file = child / "f"
            file.write_bytes(b"hello")
            file.chmod(0o640)
            src.chmod(0o751)
            child.chmod(0o711)
            for path in (file, child / "empty", child, src):
                os.utime(path, ns=(1234567890000000000, 1234567890123456789))
            expected = a._data_receipt(src)
            c._copy_tree(a, src, dst, c._root_id(src), c._root_id(dst))
            self.assertEqual(a._data_receipt(dst), expected)
            self.assertEqual(a._data_receipt(src), expected)
            self.assertEqual(dst.stat().st_mode & 0o777, 0o751)
            self.assertEqual((dst / "child/f").stat().st_mtime_ns, file.stat().st_mtime_ns)

    def test_refuse_nonempty_alias_and_unsafe_metadata(self):
        for problem in ("nonempty", "overlap", "symlink", "hardlink", "fifo", "xattr", "device"):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                root = Path(tmp).resolve()
                src, dst = root / "src", root / "dst"
                src.mkdir(); dst.mkdir()
                file = src / "f"
                file.write_bytes(b"original")
                if problem == "nonempty":
                    (dst / "existing").write_bytes(b"existing")
                elif problem == "overlap":
                    dst = src / "child"
                    dst.mkdir()
                elif problem == "symlink":
                    (src / "link").symlink_to(file)
                elif problem == "hardlink":
                    os.link(file, src / "link")
                elif problem == "fifo":
                    os.mkfifo(src / "link")
                elif problem == "xattr":
                    stack.enter_context(patch.object(c.os, "listxattr", return_value=["user.test"]))
                elif problem == "device":
                    stack.enter_context(patch.object(a, "_no_mount_below", side_effect=a.RotationRefused("mount")))
                with self.assertRaises((a.RotationRefused, OSError)):
                    c._copy_tree(a, src, dst, c._root_id(src), c._root_id(dst))
                self.assertEqual(file.read_bytes(), b"original")
                if problem == "nonempty":
                    self.assertEqual((dst / "existing").read_bytes(), b"existing")

    def test_capacity_checks_blocks_and_inodes_before_writes(self):
        for disk in (types.SimpleNamespace(f_frsize=4096, f_bsize=4096, f_bavail=1, f_favail=9999999),
                     types.SimpleNamespace(f_frsize=4096, f_bsize=4096, f_bavail=9999999, f_favail=1)):
            with patch.object(c.os, "statvfs", return_value=disk), self.assertRaises(a.RotationRefused):
                c._capacity(a, (Path("/synthetic"),), 1)

    def test_replaced_root_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src, dst = root / "src", root / "dst"
            src.mkdir(); dst.mkdir()
            with self.assertRaises(a.RotationRefused):
                c._copy_tree(a, src, dst, (0, 0), c._root_id(dst))


class ProtectedRequestTests(unittest.TestCase):
    def test_exact_checkpoint_intent_before_final_rotation_intent(self):
        with patch.object(a, "_protected_dir"), patch.object(a, "_read", side_effect=[REQUEST, PAIR]):
            self.assertEqual(c._request(a, v), (REQUEST, PAIR))
        for changed in ({"environment": "production"}, {"scratch_volume": "other"},
                        {"rotation_inputs_sha256": "sha256:" + "0" * 64}, {"maintenance": True},
                        {"command": "docker"}, {"schema_version": True}):
            with self.subTest(changed=changed), patch.object(a, "_protected_dir"), \
                    patch.object(a, "_read", side_effect=[{**REQUEST, **changed}, PAIR]):
                with self.assertRaises(a.RotationRefused):
                    c._request(a, v)

    def test_preservation_requires_explicit_unknown_work_acknowledgement(self):
        with patch.object(a, "_protected_dir"), patch.object(a, "_read", side_effect=[PRESERVATION_REQUEST, PAIR]):
            self.assertEqual(c._request(a, v), (PRESERVATION_REQUEST, PAIR))
        invalid = [dict(REQUEST, prior_work_acknowledgement=a.PRESERVATION_ACK),
                   dict(PRESERVATION_REQUEST, prior_work_acknowledgement="idle"),
                   dict(PRESERVATION_REQUEST, prior_work_acknowledgement=True),
                   dict(PRESERVATION_REQUEST, prior_idle_verified=True)]
        for request in invalid:
            with self.subTest(request=request), patch.object(a, "_protected_dir"), \
                    patch.object(a, "_read", side_effect=[request, PAIR]), self.assertRaises(a.RotationRefused):
                c._request(a, v)

    def test_exact_preprovisioned_scratch_local_empty_mounters_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root / "volumes" / c.SCRATCH / "_data"
            path.mkdir(parents=True)
            meta = {"Name": c.SCRATCH, "Driver": "local", "Scope": "local", "Options": None,
                    "Mountpoint": str(path), "CreatedAt": REQUEST["scratch_created_at"],
                    "Labels": {"rcat.stage.scratch": c.SCRATCH_LABEL,
                               "rcat.stage.rotation_inputs_sha256": REQUEST["rotation_inputs_sha256"]}}
            def inspect(m, members=""):
                with patch.object(a, "_protected_dir"), patch.object(a, "_docker",
                        side_effect=[json.dumps([m]), str(root), members]):
                    return c._scratch(a, FIXED, REQUEST)
            self.assertEqual(inspect(meta), path)
            for change in ({"Driver": "nfs"}, {"Options": {"device": "/prod"}}, {"Labels": {}},
                           {"CreatedAt": "different"}, {"Mountpoint": "/prod"}, {"Scope": "global"}):
                with self.subTest(change=change), self.assertRaises(a.RotationRefused):
                    inspect({**meta, **change})
            with self.assertRaises(a.RotationRefused):
                inspect(meta, "extra-mounter")

    def test_refuse_running_or_unknown_stage_before_scratch_or_data(self):
        with patch.object(a, "_host"), patch.object(a, "_stage", return_value=("f"*64, True)), \
                patch.object(a, "_volume") as volume, patch.object(c, "_scratch") as scratch:
            with self.assertRaises(a.RotationRefused):
                c._state(a, HELPERS, REQUEST, PAIR)
            volume.assert_not_called()
            scratch.assert_not_called()


class TransactionTests(unittest.TestCase):
    def run_case(self, *, live=False, occupied=False, before_journal_error=False,
                 copy_error=False, drift_after_backup=False, corrupt_scratch=False,
                 result_error=False, existing_intent=False, changed_journal=False,
                 preservation=False, epoch_drift=False, bounded_scratch=None,
                 expected_stopped_epoch=None):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp).resolve()
            slot, recovery, src, scratch = [root / p for p in ("slot", "recovery", "src", "scratch")]
            for d in (slot, recovery, src, scratch):
                d.mkdir()
            (slot / "inputs").mkdir()
            request = dict(PRESERVATION_REQUEST if preservation else REQUEST)
            if bounded_scratch is not None:
                request["scratch_volume"] = bounded_scratch
                stack.enter_context(patch.object(a, "SCRATCH_VOLUME", bounded_scratch))
            (slot / "checkpoint-intent.json").write_text(json.dumps(request))
            (slot / "inputs/rotation.json").write_text(json.dumps(PAIR))
            (src / "job").write_bytes(b"private test fixture")
            digest = a._data_receipt(src)
            if occupied:
                (scratch / "existing").write_bytes(b"do not overwrite")
            if existing_intent:
                (slot / "intent.json").write_text("{}")
            stack.enter_context(patch.object(a, "SLOT", slot))
            stack.enter_context(patch.object(a, "RECOVERY", recovery))
            stack.enter_context(patch.object(a, "_protected_dir"))
            stack.enter_context(patch.object(a, "_protected_file"))
            stack.enter_context(patch.object(a, "_host"))
            stage = stack.enter_context(patch.object(a, "_stage", return_value=("f"*64, live)))
            stack.enter_context(patch.object(a, "_image"))
            marker = stack.enter_context(patch.object(a, "_stop_marker", return_value=EPOCH))
            stack.enter_context(patch.object(a, "_volume", return_value=src))
            stack.enter_context(patch.object(c, "_scratch", return_value=scratch))
            stack.enter_context(patch.object(a, "_scratch_volume", return_value=scratch))
            # CI user cannot provide real root ownership; retain actual empty check.
            def fresh(mod, path):
                if any(path.iterdir()):
                    raise mod.RotationRefused("occupied scratch")
            stack.enter_context(patch.object(c, "_fresh_scratch", side_effect=fresh))
            original_copy = c._copy_tree
            events = []
            def copy(mod, s, d, sid, did):
                self.assertFalse(stage.return_value[1])
                self.assertTrue((recovery / "checkpoint-attempt.json").exists())
                events.append((s, d))
                if copy_error:
                    raise OSError("copy failed")
                original_copy(mod, s, d, sid, did)
                if drift_after_backup:
                    stage.return_value = ("f"*64, True)
                if epoch_drift:
                    marker.return_value = {**EPOCH, "started_at": "2026-11-30T15:00:00Z"}
                if corrupt_scratch and d == scratch:
                    (d / "job").write_bytes(b"corrupt")
                if changed_journal:
                    (recovery / "checkpoint-attempt.json").write_text("{}")
            stack.enter_context(patch.object(c, "_copy_tree", side_effect=copy))
            original_write = a._write_once
            def write(path, obj):
                if (before_journal_error and path.name == "checkpoint-attempt.json") or (result_error and path.name == "receipt.json"):
                    raise OSError("persist failed")
                original_write(path, obj)
            stack.enter_context(patch.object(a, "_write_once", side_effect=write))
            result = None
            try:
                result = c._produce(a, HELPERS, expected_stopped_epoch=expected_stopped_epoch)
            except (a.RotationRefused, OSError):
                pass
            self.assertEqual(a._data_receipt(src), digest)
            attempt = (recovery / "checkpoint-attempt.json").exists()
            receipt = (recovery / "receipt.json").exists()
            if result:
                self.assertEqual(result["data_sha256"], digest[0])
                self.assertEqual(result["bytes"], digest[1])
                intent = {"backup_receipt_sha256": a._digest(result), "rotation_inputs_sha256": a._digest(PAIR)}
                self.assertEqual(a._backup(FIXED, None, intent, BEFORE), result)
                if preservation:
                    self.assertEqual(result["kind"], a.PRESERVATION_KIND)
                    self.assertIs(result["prior_idle_verified"], False)
                    self.assertEqual(result["prior_in_memory_work"], "unknown")
                    self.assertEqual(result["stopped_epoch"], EPOCH)
                    for change in ({"schema_version": 2}, {"prior_idle_verified": True}, {"stopped_epoch": {}},
                                   {"prior_in_memory_work": "none"}):
                        bad = {**result, **change}
                        (recovery / "receipt.json").write_text(json.dumps(bad))
                        with self.assertRaises(a.RotationRefused):
                            a._backup(FIXED, None, {**intent, "backup_receipt_sha256": a._digest(bad)}, BEFORE)
                    (recovery / "receipt.json").write_text(json.dumps(result))
                    journal_path = recovery / "checkpoint-attempt.json"
                    journal = json.loads(journal_path.read_text())
                    for bad in ({**journal, "prior_idle_verified": True}, {**journal, "schema_version": True}):
                        journal_path.write_text(json.dumps(bad))
                        with self.assertRaises(a.RotationRefused):
                            a._backup(FIXED, None, intent, BEFORE)
                    journal_path.write_text(json.dumps(journal))
                    a._preserved_scratch_ready(FIXED, result)
                    with patch.object(a, "_scratch_volume", side_effect=a.RotationRefused("scratch missing")):
                        with self.assertRaises(a.RotationRefused):
                            a._preserved_scratch_ready(FIXED, result)
                    with patch.object(a, "_scratch_volume", side_effect=[scratch, src]):
                        with self.assertRaises(a.RotationRefused):
                            a._preserved_scratch_ready(FIXED, result)
                    (scratch / "job").write_bytes(b"corrupt after verified restoration")
                    with self.assertRaises(a.RotationRefused):
                        a._preserved_scratch_ready(FIXED, result)
                    # Re-establish fixture only inside the test; production is
                    # fail-closed and has no scratch restoration retry.
                    (scratch / "job").write_bytes(b"private test fixture")
                    original = (src / "job").stat()
                    os.utime(scratch / "job", ns=(original.st_atime_ns, original.st_mtime_ns))
                self.assertEqual(a._data_receipt(scratch), digest)
                self.assertEqual(events, [(src,recovery / "data"),(recovery / "data",scratch)])
            if attempt:
                with self.assertRaises(a.RotationRefused):
                    c._produce(a, HELPERS)
            return result, attempt, receipt, len(events), bool(list(scratch.iterdir()))

    def test_bounded_generation_checkpoint_reuses_native_copy(self):
        result, attempt, receipt, copies, scratch_data = self.run_case(
            preservation=True, bounded_scratch="rcat-anyflip-stage-bounded-" + "b" * 40,
            expected_stopped_epoch=EPOCH)
        self.assertTrue(attempt and receipt and scratch_data)
        self.assertEqual(copies, 2)
        self.assertEqual(result["stopped_epoch"], EPOCH)

    def test_bounded_epoch_drift_refuses_before_attempt_or_copy(self):
        result, attempt, receipt, copies, scratch_data = self.run_case(
            preservation=True, expected_stopped_epoch={**EPOCH, "finished_at": "2026-11-30T16:00:00Z"})
        self.assertIsNone(result)
        self.assertFalse(attempt or receipt or scratch_data)
        self.assertEqual(copies, 0)

    def test_checkpoint_real_copy_and_exact_consumer_v2_receipt(self):
        result, attempt, receipt, copies, scratch_data = self.run_case()
        self.assertTrue(attempt and receipt and scratch_data)
        self.assertEqual(copies, 2)
        self.assertTrue(result["scratch_restored"])

    def test_preservation_real_copy_domain_separate_receipt_and_custody(self):
        result, attempt, receipt, copies, scratch_data = self.run_case(preservation=True)
        self.assertTrue(attempt and receipt and scratch_data)
        self.assertEqual(copies, 2)
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["kind"], a.PRESERVATION_KIND)

    def test_preservation_detects_same_container_restart_and_preserves_attempt(self):
        result, attempt, receipt, copies, _ = self.run_case(preservation=True, epoch_drift=True)
        self.assertIsNone(result)
        self.assertTrue(attempt)
        self.assertFalse(receipt)
        self.assertEqual(copies, 1)

    def test_no_mutation_on_live_occupied_previous_intent_or_journal_failure(self):
        for flags in ({"live": True}, {"occupied": True}, {"existing_intent": True},
                      {"before_journal_error": True}):
            with self.subTest(flags=flags):
                result, attempt, receipt, copies, _ = self.run_case(**flags)
                self.assertIsNone(result)
                self.assertFalse(attempt or receipt)
                self.assertEqual(copies, 0)

    def test_partial_failure_preserves_attempt_never_publishes_receipt(self):
        for flags, expected_copies in (({"copy_error": True}, 1), ({"drift_after_backup": True},1),
                                       ({"corrupt_scratch": True},2), ({"result_error": True},2),
                                       ({"changed_journal": True},1)):
            with self.subTest(flags=flags):
                result, attempt, receipt, copies, _ = self.run_case(**flags)
                self.assertIsNone(result)
                self.assertTrue(attempt)
                self.assertFalse(receipt)
                self.assertEqual(copies, expected_copies)


if __name__ == "__main__":
    unittest.main()
