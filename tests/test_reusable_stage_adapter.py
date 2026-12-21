"""Source-only deterministic protected adapter tests; never access Host/Docker."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
import stat
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch, Mock

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/staging/anyflip-reusable-stage-adapter.py"
spec = importlib.util.spec_from_file_location("reusable_stage_adapter", SCRIPT)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

FIXED = types.SimpleNamespace(PROJECT="rcat-anyflip-staging", VOLUME="rcat-anyflip-staging-jobs",
                              COMPOSE=Path("/fixed/compose.yaml"))
BEFORE = {"source_commit": "a" * 40, "image_id": "sha256:" + "1" * 64}
AFTER = {"source_commit": "b" * 40, "image_id": "sha256:" + "2" * 64}
OP = {"from": BEFORE, "to": AFTER, "backup_data_sha256": "sha256:" + "3" * 64}
RECEIPT = {"data_sha256": OP["backup_data_sha256"], "bytes": 5}
CONTEXT = (OP, RECEIPT)
ID = "f" * 64
VERIFIER = types.SimpleNamespace(_historical_baseline=lambda _: False)
HELPERS = FIXED, None, VERIFIER
EPOCH = {"container_id": ID, "started_at": "2026-11-29T15:00:00.123456789Z",
         "finished_at": "2026-11-30T15:00:00.123456789Z"}
PRESERVATION_FACTS = {"baseline_state": "preserved-stopped", "prior_idle_verified": False,
                      "prior_in_memory_work": "unknown"}
PRESERVATION_RECEIPT = {**RECEIPT, "kind": adapter.PRESERVATION_KIND,
                        "stopped_epoch": EPOCH}
PRESERVATION_OP = {**OP, **PRESERVATION_FACTS}
PRESERVATION_CONTEXT = (PRESERVATION_OP, PRESERVATION_RECEIPT)


def authorization(op=OP):
    op_hash = adapter._digest(op)
    env = {"kind": "rcat.anyflip.stage.rotation_approval", "schema_version": 1,
           "rotation_operation_digest": op_hash, "request_issue_number": 17}
    plan = {"application": adapter.APP, "repository": adapter.REPO, "environment": "staging",
            "source_commit": op["to"]["source_commit"], "artifact_set_digest": adapter._digest(env),
            "requested_by_id": 48784420, "schema_version": 2}
    approval = {"provenance": "fetched_via_authenticated_private_github_api",
                "approval_evidence_status": "structurally_valid", "identity_separated": True,
                "approver_actor_id": 48784420, "executor_actor_id": 354878936,
                "github_issue_number": 17, "github_comment_id": 23,
                "expires_at_utc": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
                "plan_sha256": adapter._digest(plan)[7:], "rotation_operation_digest": op_hash}
    replay = {"approval_recorded_once": True, "github_comment_id": 23,
              "plan_sha256": approval["plan_sha256"], "rotation_operation_digest": op_hash}
    return approval, replay


class AdmissionTests(unittest.TestCase):
    def test_authentication_binds_before_backup_candidate_and_issue_expiry(self):
        auth, replay = authorization()
        self.assertEqual(adapter._approval(OP, auth, replay)["github_comment_id"], 23)
        for op in ({**OP, "from": AFTER}, {**OP, "to": BEFORE},
                   {**OP, "backup_data_sha256": "changed"}):
            with self.assertRaises(adapter.RotationRefused):
                adapter._approval(op, auth, replay)
        for changed in ({"github_issue_number": 18}, {"executor_actor_id": 48784420},
                        {"expires_at_utc": "2020-01-01T00:00:00Z"}, {"identity_separated": False},
                        {"provenance": "issue_body"}, {"plan_sha256": "0" * 64}):
            with self.subTest(changed=changed), self.assertRaises(adapter.RotationRefused):
                adapter._approval(OP, {**auth, **changed}, replay)
        with self.assertRaises(adapter.RotationRefused):
            adapter._approval(OP, auth, {**replay, "approval_recorded_once": False})

    def test_journal_cannot_be_replaced_or_replayed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "attempt.json"
            adapter._write_once(path, {"attempt": 1})
            with self.assertRaises(FileExistsError):
                adapter._write_once(path, {"attempt": 2})
            self.assertEqual(json.loads(path.read_text()), {"attempt": 1})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with patch.object(adapter, "SLOT", Path(directory)), self.assertRaises(adapter.RotationRefused):
                adapter._no_attempt()

    def test_global_lock_outside_rotation_slot(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(adapter, "LOCK_DIR", Path(directory)), patch.object(adapter, "_protected_dir"):
                with adapter._rotation_lock():
                    with self.assertRaises(BlockingIOError):
                        with adapter._rotation_lock():
                            self.fail("unexpected concurrent lock")
                with adapter._rotation_lock():
                    pass

    def test_tree_digest_binds_root_and_file_metadata_rejects_unsafe_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory) / "data"
            data.mkdir()
            f = data / "file"
            f.write_bytes(b"hello")
            first, size = adapter._data_receipt(data)
            self.assertEqual(size, 5)
            self.assertEqual(adapter._data_receipt(data), (first, size))
            data.chmod(0o755 if data.stat().st_mode & 0o777 == 0o700 else 0o700)
            self.assertNotEqual(adapter._data_receipt(data)[0], first)
            f.write_bytes(b"world")
            self.assertNotEqual(adapter._data_receipt(data)[0], first)
            link = data / "link"
            for kind in ("hard", "symlink", "fifo"):
                if kind == "hard":
                    os.link(f, link)
                elif kind == "symlink":
                    link.symlink_to(f)
                else:
                    os.mkfifo(link)
                with self.subTest(kind=kind), self.assertRaises(adapter.RotationRefused):
                    adapter._data_receipt(data)
                link.unlink()
            with patch.object(adapter.os, "listxattr", return_value=["user.unexpected"]):
                with self.assertRaises(adapter.RotationRefused):
                    adapter._data_receipt(data)

    def test_do_not_walk_running_volume(self):
        with patch.object(adapter, "_stage", return_value=(ID, True)), patch.object(adapter, "_data_receipt") as read:
            with self.assertRaises(adapter.RotationRefused):
                adapter._unchanged_data(FIXED, [BEFORE], RECEIPT)
            read.assert_not_called()

    def test_compose_explicit_env_file_fixed_project_no_pull(self):
        with patch.object(adapter, "_docker") as docker:
            adapter._compose(FIXED, "start", AFTER)
            _, args = docker.call_args.args
            self.assertEqual(args[:10], ["compose", "--project-name", FIXED.PROJECT,
                                          "--project-directory", "/fixed", "--env-file",
                                          "/dev/null", "-f", str(FIXED.COMPOSE), "up"])
            self.assertIn("--no-build", args)
            self.assertIn("--pull", args)
            self.assertEqual(args[-1], "anyflip-web")
            self.assertEqual(docker.call_args.kwargs["image"], adapter._tag(AFTER))
            with self.assertRaises(adapter.RotationRefused):
                adapter._compose(FIXED, "down", AFTER)


    def test_docker_config_is_separate_from_pos(self):
        self.assertEqual(adapter.DOCKER_CONFIG, Path("/etc/rcat-stage-exec/anyflip-docker-client"))
        self.assertNotEqual(adapter.DOCKER_CONFIG, Path("/etc/rcat-stage-exec/docker-client"))

    def test_docker_argv_env_and_neutral_cwd_without_ambient_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "absent"
            result = types.SimpleNamespace(stdout="ok")
            with patch.object(adapter, "DOCKER_CONFIG", config), patch.object(adapter, "_protected_dir"), \
                    patch.object(adapter, "_protected_file"), patch.object(adapter.subprocess, "run", return_value=result) as call:
                self.assertEqual(adapter._docker(FIXED, ["ps"]), "ok")
                self.assertEqual(call.call_args.args[0], ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock", "ps"])
                kwargs = call.call_args.kwargs
                self.assertFalse(kwargs["shell"])
                self.assertEqual(kwargs["cwd"], "/")
                self.assertEqual(set(kwargs["env"]), {"PATH", "LANG", "HOME", "DOCKER_CONFIG"})
                self.assertEqual(kwargs["env"]["DOCKER_CONFIG"], str(config))
                config.mkdir()
                with self.assertRaises(adapter.RotationRefused):
                    adapter._docker(FIXED, ["ps"])


class RuntimeTests(unittest.TestCase):
    def runtime(self):
        return {"Name": "/rcat-anyflip-staging-anyflip-web-1", "Image": BEFORE["image_id"],
                "Config": {"Image": adapter._tag(BEFORE), "User": "10001:10001",
                           "Labels": {"com.docker.compose.project": FIXED.PROJECT,
                                      "com.docker.compose.service": "anyflip-web"}},
                "State": {"Running": True},
                "HostConfig": {"Privileged": False, "ReadonlyRootfs": True, "CapDrop": ["ALL"],
                               "SecurityOpt": ["no-new-privileges:true"],
                               "PortBindings": {"8080/tcp": [{"HostIp":"127.0.0.1", "HostPort":"18094"}]}},
                "Mounts": [{"Name": FIXED.VOLUME, "Destination": "/data/jobs", "Type": "volume", "RW": True}],
                "NetworkSettings": {"Networks": {adapter.NETWORK: {}},
                                    "Ports": {"8080/tcp": [{"HostIp":"127.0.0.1","HostPort":"18094"}]}}}

    def network(self):
        return {"Name": adapter.NETWORK, "Driver": "bridge", "Containers": {ID: {}},
                "Labels": {"com.docker.compose.project": FIXED.PROJECT,
                           "com.docker.compose.network": "stage_private"}}

    def check(self, item, network=None, members=ID):
        with patch.object(adapter, "_docker", side_effect=[ID, members,
                          json.dumps([item]), json.dumps([network or self.network()])]):
            return adapter._stage(FIXED, [BEFORE])

    def test_exact_unique_stage_runtime(self):
        self.assertEqual(self.check(self.runtime()), (ID, True))
        for mutate in (lambda i: i["HostConfig"].update(CapAdd=["SYS_ADMIN"]),
                       lambda i: i["NetworkSettings"]["Ports"].update({"22/tcp": [{"HostIp":"0.0.0.0","HostPort":"22"}]}),
                       lambda i: i["Mounts"].append({"Name":"prod"}),
                       lambda i: i["State"].update(Running=1),
                       lambda i: i["Config"].update(User="0"),
                       lambda i: i.update(Image=AFTER["image_id"])):
            item = self.runtime()
            mutate(item)
            with self.assertRaises(adapter.RotationRefused):
                self.check(item)
        with self.assertRaises(adapter.RotationRefused):
            self.check(self.runtime(), members=ID + "\n" + "e" * 64)
        net = self.network()
        net["Containers"]["e"*64] = {}
        with self.assertRaises(adapter.RotationRefused):
            self.check(self.runtime(), network=net)

    def test_exited_epoch_strictly_requires_stop_state_and_identity(self):
        details = {"Status": "exited", "Running": False, "Paused": False, "Restarting": False,
                   "Dead": False, "Pid": 0, "StartedAt": EPOCH["started_at"], "FinishedAt": EPOCH["finished_at"]}
        item = {"Id": ID, "State": details,
                "HostConfig": {"RestartPolicy": {"Name": "no", "MaximumRetryCount": 0}}}
        def inspect(obj, stages=None):
            with patch.object(adapter, "_stage", side_effect=stages or [(ID, False),(ID, False)]), \
                    patch.object(adapter, "_docker", return_value=json.dumps([obj])):
                return adapter._stop_marker(FIXED, BEFORE)
        self.assertEqual(inspect(item), EPOCH)
        for changes in ({"Status": "created"}, {"Restarting": True}, {"Paused": True}, {"Dead": True},
                        {"StartedAt": "0001-01-01T00:00:00Z"}, {"FinishedAt": "bad"},
                        {"FinishedAt": "2026-11-28T15:00:00Z"}, {"StartedAt": None}, {"Pid": 20}, {"Pid": False}):
            with self.subTest(changes=changes), self.assertRaises(adapter.RotationRefused):
                inspect({**item, "State": {**details, **changes}})
        with self.assertRaises(adapter.RotationRefused):
            inspect({**item, "Id": "e"*64})
        for policy in ({"Name": "always", "MaximumRetryCount": 0},
                       {"Name": "no", "MaximumRetryCount": False}, {}):
            with self.assertRaises(adapter.RotationRefused):
                inspect({**item, "HostConfig": {"RestartPolicy": policy}})
        with self.assertRaises(adapter.RotationRefused):
            inspect(item, [(ID, False), (ID, True)])

    def test_preserved_preflight_checks_epoch_and_data_never_claims_idle(self):
        with patch.object(adapter, "_context", return_value=PRESERVATION_CONTEXT), \
                patch.object(adapter, "_no_attempt"), \
                patch.object(adapter, "_stage") as stage, patch.object(adapter, "_stop_marker", return_value=EPOCH) as marker, \
                patch.object(adapter, "_unchanged_data") as data, patch.object(adapter, "_image"), \
                patch.object(adapter, "_preserved_scratch_ready") as scratch, \
                patch.object(adapter, "_volume"), patch.object(adapter, "_idle") as idle:
            result = adapter._preflight(HELPERS)
            self.assertEqual({key:result[key] for key in PRESERVATION_FACTS}, PRESERVATION_FACTS)
            self.assertEqual(result["operation"], PRESERVATION_OP)
            self.assertFalse(result["staging_execution_enabled"])
            data.assert_called_once_with(FIXED, [BEFORE], PRESERVATION_RECEIPT)
            scratch.assert_called_once_with(FIXED, PRESERVATION_RECEIPT)
            stage.assert_not_called()
            idle.assert_not_called()
            marker.side_effect = [EPOCH, {**EPOCH, "finished_at": "2026-11-30T16:00:00Z"}]
            with self.assertRaises(adapter.RotationRefused):
                adapter._preflight(HELPERS)

    def test_missing_container_foreign_bridge_refused(self):
        net = self.network()
        net["Labels"] = {}
        with patch.object(adapter, "_docker", side_effect=["", "", json.dumps([net])]):
            with self.assertRaises(adapter.RotationRefused):
                adapter._stage(FIXED, [BEFORE, AFTER], running=False, missing=True)


class SwitchTests(unittest.TestCase):
    def run_case(self, *, ready_fail=False, context_drift=False, journal_error=False,
                 stop_error=False, data_changed=False, start_error=False,
                 health_error=False, changed_after_candidate=False, result_error=False,
                 recover_start_error=False, preservation=False, epoch_change=False, scratch_changed=False):
        events = []
        context = PRESERVATION_CONTEXT if preservation else CONTEXT
        op, receipt = context
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(patch.object(adapter, "SLOT", Path(directory)))
            ctx = stack.enter_context(patch.object(adapter, "_context", return_value=context))
            if context_drift:
                ctx.side_effect = [context, context, ({**op,"drift":True}, receipt)]
            stack.enter_context(patch.object(adapter, "_host"))
            ready = stack.enter_context(patch.object(adapter, "_ready"))
            if ready_fail:
                ready.side_effect = adapter.RotationRefused("active job")
            stack.enter_context(patch.object(adapter, "_image"))
            state = {"entry": BEFORE, "running": not preservation, "candidate_started": False}
            epoch = stack.enter_context(patch.object(adapter, "_stop_marker", return_value=EPOCH))
            scratch = stack.enter_context(patch.object(adapter, "_preserved_scratch_ready"))
            if scratch_changed:
                scratch.side_effect = adapter.RotationRefused("scratch changed")
            if epoch_change:
                epoch.side_effect = [EPOCH, EPOCH, {**EPOCH, "finished_at":"2026-11-30T16:00:00Z"}]
            def compose(fixed, action, entry):
                events.append((action, entry))
                if action == "stop":
                    state["running"] = False
                    if stop_error and len(events) == 1:
                        raise adapter.RotationRefused("stop failed")
                elif entry == AFTER:
                    state.update(entry=entry, running=True, candidate_started=True)
                    if start_error:
                        raise adapter.RotationRefused("start failed")
                else:
                    state.update(entry=entry, running=True)
                    if recover_start_error:
                        raise adapter.RotationRefused("prior restart failed")
            def stage(fixed, allowed, *, running=True, missing=False):
                if state["entry"] not in allowed or (running and not state["running"]):
                    raise adapter.RotationRefused("unknown state")
                return ID, state["running"]
            def data(fixed, allowed, receipt):
                events.append(("hash", state["entry"]))
                self.assertFalse(state["running"])
                if data_changed or (changed_after_candidate and state["candidate_started"]):
                    raise adapter.RotationRefused("changed data")
            def health(fixed):
                if health_error and state["entry"] == AFTER:
                    raise adapter.RotationRefused("unhealthy candidate")
            original_write = adapter._write_once
            def write(path, value):
                if journal_error and path.name == "attempt.json":
                    raise OSError("fsync failed")
                if result_error and path.name == "result.json":
                    raise OSError("result publication failed")
                original_write(path, value)
            stack.enter_context(patch.object(adapter, "_compose", side_effect=compose))
            stack.enter_context(patch.object(adapter, "_stage", side_effect=stage))
            stack.enter_context(patch.object(adapter, "_unchanged_data", side_effect=data))
            stack.enter_context(patch.object(adapter, "_idle", side_effect=health))
            stack.enter_context(patch.object(adapter, "_write_once", side_effect=write))
            auth,replay = authorization(op)
            result = None
            try:
                result = adapter._switch_locked(HELPERS, auth, replay)
            except (adapter.RotationRefused, OSError):
                pass
            pending = (Path(directory) / "attempt.json").exists()
            result_path = Path(directory) / "result.json"
            recorded = json.loads(result_path.read_text()) if result_path.exists() else None
            return events, result, pending, recorded, state

    def test_success_stop_hash_start_only_then_result(self):
        events, result, pending, recorded,state = self.run_case()
        self.assertEqual(events, [("stop",BEFORE),("hash",BEFORE),("start",AFTER)])
        self.assertTrue(pending and state["running"])
        self.assertEqual(recorded["status"], "stage_rotation_passed")
        self.assertEqual(result,recorded)

    def test_no_mutation_on_preflight_drift_or_prejournal_error(self):
        for flags in ({"ready_fail":True},{"context_drift":True},{"journal_error":True}):
            events,result,pending,recorded,state = self.run_case(**flags)
            with self.subTest(flags=flags):
                self.assertEqual(events, [])
                self.assertIsNone(result)
                self.assertIsNone(recorded)

    def test_known_recovery_after_stop_start_health_failures(self):
        for flags in ({"stop_error":True},{"start_error":True},{"health_error":True}):
            events,result,pending,recorded,state = self.run_case(**flags)
            with self.subTest(flags=flags):
                self.assertTrue(pending)
                self.assertEqual(events[-2][0],"hash")
                self.assertEqual(events[-1],("start", BEFORE))
                self.assertEqual(recorded["status"],"failed_previous_image_restored")
                self.assertIsNone(result)

    def test_never_restart_when_data_changed_or_recovery_failed(self):
        for flags in ({"data_changed":True}, {"health_error":True,"changed_after_candidate":True},
                      {"health_error":True,"recover_start_error":True}):
            events,result,pending,recorded,state = self.run_case(**flags)
            with self.subTest(flags=flags):
                self.assertTrue(pending)
                self.assertFalse(state["running"])
                self.assertEqual(recorded["status"],"failed_operator_recovery_required")
                if not flags.get("recover_start_error"):
                    self.assertNotIn(("start",BEFORE),events)

    def test_preserved_stopped_switch_no_restart_or_previous_idle_claim(self):
        events,result,pending,recorded,state = self.run_case(preservation=True)
        self.assertEqual(events, [("hash", BEFORE),("hash", BEFORE),("start", AFTER)])
        self.assertTrue(pending and state["running"])
        self.assertEqual({k:recorded[k] for k in PRESERVATION_FACTS}, PRESERVATION_FACTS)
        self.assertEqual(recorded["status"], "stage_rotation_passed")
        self.assertEqual(result, recorded)

    def test_preservation_refuses_epoch_or_data_drift_before_candidate_activation(self):
        for flags in ({"epoch_change": True}, {"data_changed": True}, {"scratch_changed": True}):
            events,result,pending,recorded,state = self.run_case(preservation=True, **flags)
            self.assertEqual(events, [("hash", BEFORE)])
            self.assertFalse(state["running"])
            self.assertTrue(pending)
            self.assertIsNone(result)
            self.assertEqual(recorded["status"], "failed_operator_recovery_required")

    def test_preservation_failed_candidate_stopped_never_old_restart_or_restore(self):
        for flags in ({"start_error": True}, {"health_error": True}, {"health_error": True,"changed_after_candidate":True}):
            with self.subTest(flags=flags):
                events,result,pending,recorded,state = self.run_case(preservation=True, **flags)
                self.assertEqual(events, [("hash",BEFORE),("hash",BEFORE),("start",AFTER),("stop",AFTER)])
                self.assertTrue(pending)
                self.assertFalse(state["running"])
                self.assertIsNone(result)
                self.assertEqual(recorded["status"], "failed_operator_recovery_required")
                self.assertIs(recorded["prior_idle_verified"], False)

    def test_preservation_approval_domain_binds_new_facts(self):
        auth,replay = authorization()
        with self.assertRaises(adapter.RotationRefused):
            adapter._approval(PRESERVATION_OP, auth, replay)

    def test_result_publication_failure_does_not_rollback(self):
        events,result,pending,recorded,state = self.run_case(result_error=True)
        self.assertEqual(events, [("stop",BEFORE),("hash",BEFORE),("start",AFTER)])
        self.assertTrue(state["running"] and pending)
        self.assertIsNone(recorded)
        self.assertIsNone(result)




class BoundedScratchPermissionTests(unittest.TestCase):
    """Disposable filesystem fixture with mocked Docker and root ownership."""
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.source = "b" * 40
        self.name = "rcat-anyflip-stage-bounded-" + self.source
        self.parent = root / "volumes" / self.name
        self.data = self.parent / "_data"
        self.data.mkdir(parents=True)
        self.parent.chmod(0o701)
        self.data.chmod(0o755)
        digest = "sha256:" + "3" * 64
        self.request = {"scratch_volume": self.name, "scratch_created_at": "fixture",
                        "rotation_inputs_sha256": digest}
        self.meta = {"Name": self.name, "Driver": "local", "Scope": "local",
                     "CreatedAt": "fixture", "Options": None, "Mountpoint": str(self.data),
                     "Labels": {"rcat.stage.scratch": adapter.SCRATCH_LABEL,
                                "rcat.stage.rotation_inputs_sha256": digest}}
        self.consumers = ""
        self.recheck = Mock()

        def docker(fixed, args):
            if args == ["volume", "inspect", self.name]:
                return json.dumps([self.meta])
            if args == ["info", "--format", "{{.DockerRootDir}}"]:
                return str(root)
            if args == ["ps", "-aq", "--no-trunc", "--filter", "volume=" + self.name]:
                return self.consumers
            raise AssertionError("unexpected Docker operation")

        def protected(path, *, private=False):
            if private and stat.S_IMODE(path.stat().st_mode) != 0o700:
                raise adapter.RotationRefused("private Stage directory permissions invalid")

        real_fstat = os.fstat
        def root_stat(fd):
            st = real_fstat(fd)
            return types.SimpleNamespace(**{k: (0 if k in ("st_uid", "st_gid") else getattr(st, k))
                                             for k in dir(st) if k.startswith("st_")})

        stack.enter_context(patch.object(adapter, "SCRATCH_VOLUME", self.name))
        stack.enter_context(patch.object(adapter, "_docker", side_effect=docker))
        stack.enter_context(patch.object(adapter, "_protected_dir", side_effect=protected))
        self.mounts = stack.enter_context(patch.object(adapter, "_no_mount_below"))
        self.fstat = stack.enter_context(patch.object(adapter.os, "fstat", side_effect=root_stat))
        self.chmod = stack.enter_context(patch.object(adapter.os, "fchmod", wraps=os.fchmod))

    def prepare(self):
        return adapter._prepare_bounded_scratch(FIXED, self.request, self.source, self.recheck)

    def test_docker_0701_is_tightened_before_strict_guard(self):
        with self.assertRaises(adapter.RotationRefused):
            adapter._scratch_volume(FIXED, self.request)
        self.assertEqual(self.prepare(), self.data)
        self.assertEqual(stat.S_IMODE(self.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.data.stat().st_mode), 0o755)
        self.assertEqual(adapter._scratch_volume(FIXED, self.request), self.data)
        self.chmod.assert_called_once()
        self.assertEqual(self.chmod.call_args.args[1], 0o700)

    def test_already_private_volume_needs_no_chmod(self):
        self.parent.chmod(0o700)
        self.assertEqual(self.prepare(), self.data)
        self.chmod.assert_not_called()

    def test_refuses_unexpected_permission_or_nonempty_data(self):
        for mode in (0o711, 0o755, 0o777):
            self.parent.chmod(mode)
            with self.subTest(mode=mode), self.assertRaises(adapter.RotationRefused):
                self.prepare()
        self.parent.chmod(0o701)
        (self.data / "existing").write_text("preserve")
        with self.assertRaises(adapter.RotationRefused):
            self.prepare()
        self.assertEqual((self.data / "existing").read_text(), "preserve")
        self.chmod.assert_not_called()

    def test_refuses_wrong_metadata_consumers_and_mounts(self):
        self.meta["Driver"] = "other"
        with self.assertRaises(adapter.RotationRefused):
            self.prepare()
        self.meta["Driver"] = "local"
        self.consumers = "existing-container"
        with self.assertRaises(adapter.RotationRefused):
            self.prepare()
        self.consumers = ""
        self.mounts.side_effect = adapter.RotationRefused("mounted")
        with self.assertRaises(adapter.RotationRefused):
            self.prepare()
        self.chmod.assert_not_called()

    def test_refuses_wrong_source_or_authority_drift_before_chmod(self):
        with self.assertRaises(adapter.RotationRefused):
            adapter._prepare_bounded_scratch(FIXED, self.request, "c"*40, self.recheck)
        self.recheck.side_effect = [None, adapter.RotationRefused("authority drift")]
        with self.assertRaises(adapter.RotationRefused):
            self.prepare()
        self.assertEqual(stat.S_IMODE(self.parent.stat().st_mode), 0o701)
        self.chmod.assert_not_called()



class PrecheckpointRecoveryTests(unittest.TestCase):
    def fixture(self):
        candidate = {"stopped_epoch": EPOCH}
        evidence = {name+"_sha256": "sha256:"+"1"*64 for name in
                    ("failed_attempt","failed_result","custody_attempt","custody_resolved","native_start","custody_receipt")}
        machine = "a"*32
        grant = {"kind": adapter.RECOVERY_KIND, "target": "rcat-anyflip-stage",
                 "enabled": True, "revoked": False, "execution_authorized": True, "machine_id": machine,
                 "baseline": adapter.ANCHOR["source_commit"], "source": adapter.RECOVERY_SOURCE,
                 "stopped_epoch": EPOCH, "maintenance": adapter.MAINTENANCE,
                 "prior_work_acknowledgement": adapter.PRESERVATION_ACK,
                 **evidence, "issued_at": "2026-12-17T13:00:00Z",
                 "expires_at": "2026-12-17T13:30:00Z", "data_sha256": "sha256:"+"2"*64, "data_bytes": 5}
        return candidate,evidence,machine,grant

    def test_recovery_grant_is_exact_live_and_evidence_bound(self):
        candidate,evidence,machine,grant = self.fixture()
        now = datetime(2026,12,17,13,15,tzinfo=timezone.utc)
        def validate(row, at=now):
            return adapter._recovery_grant(json.dumps(row).encode(),candidate,evidence,machine,at)
        self.assertEqual(validate(grant)["data_bytes"],5)
        for change in ({"source":"c"*40},{"baseline":"c"*40},{"execution_authorized":False},
                       {"revoked":True},{"failed_attempt_sha256":"sha256:"+"3"*64},
                       {"expires_at":"2026-12-17T14:00:00Z"},{"machine_id":"b"*32},
                       {"data_bytes":True},{"production_enabled":True}):
            with self.subTest(change=change),self.assertRaises(adapter.RotationRefused):
                validate({**grant,**change})
        with self.assertRaises(adapter.RotationRefused):
            validate(grant, datetime(2026,12,17,13,30,tzinfo=timezone.utc))

    def test_recovery_generation_distinct_and_one_use(self):
        candidate = {"source_commit":adapter.RECOVERY_SOURCE,"stopped_epoch":EPOCH}
        pair = {"from":adapter.ANCHOR,"to":{"source_commit":adapter.RECOVERY_SOURCE}}
        signed = {"rotation_inputs":pair,"rotation_inputs_sha256":adapter._digest(pair)}
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter,"_protected_dir"), \
             patch.object(adapter,"_docker",return_value="rcat-anyflip-stage-bounded-"+adapter.RECOVERY_SOURCE):
            root = Path(tmp)
            with patch.object(adapter,"SLOT",root/"old"),patch.object(adapter,"RECOVERY",root/"snap"), \
                 patch.object(adapter,"BOUNDED_POLICY",root/"policy"):
                old = root/(adapter.BOUNDED_PREFIX+".native-attempt.json")
                old.write_text("consumed")
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_generation(FIXED,candidate,signed)
                gen = adapter._bounded_generation(FIXED,candidate,signed,recovery=True)
                self.assertTrue(gen["slot"].endswith("-recovery1"))
                self.assertTrue(gen["scratch_volume"].endswith("-recovery1"))
                self.assertTrue(gen["reservation"].endswith(".recovery1.native-attempt.json"))
                Path(gen["reservation"]).write_text("new consumed")
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_generation(FIXED,candidate,signed,recovery=True)
                self.assertEqual(old.read_text(),"consumed")

    def test_forward_recovery_is_distinct_one_use_and_bound_to_failed_recovery1(self):
        candidate, evidence, machine, grant = self.fixture()
        candidate = {**candidate, "source_commit": adapter.RECOVERY_SOURCE}
        signed_pair = {"from": adapter.ANCHOR, "to": {"source_commit": adapter.RECOVERY_SOURCE}}
        signed = {"rotation_inputs": signed_pair, "rotation_inputs_sha256": adapter._digest(signed_pair)}
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "_protected_dir"), \
             patch.object(adapter, "_docker", return_value=""), \
             patch.object(adapter, "BOUNDED_POLICY", Path(tmp) / "policy"), \
             patch.object(adapter, "SLOT", Path(tmp) / "manual"), \
             patch.object(adapter, "RECOVERY", Path(tmp) / "manual-snapshot"):
            original = adapter._bounded_generation(FIXED, candidate, signed)
            recovery1 = adapter._bounded_generation(FIXED, candidate, signed, recovery=True)
            forward = adapter._bounded_generation(FIXED, candidate, signed, recovery=True, forward=True)
            self.assertTrue(forward["reservation"].endswith(".recovery2.native-attempt.json"))
            self.assertEqual(len({x["scratch_volume"] for x in (original, recovery1, forward)}), 3)
            grant_path, marker, result, accepted = adapter.bounded_recovery_paths()
            raw = json.dumps(grant).encode()
            binding = adapter._recovery_grant(raw, candidate, evidence, machine, None)
            reservation = {"kind": "rcat.anyflip.stage.bounded-native-attempt.v1",
                           "candidate": candidate, "rotation_inputs_sha256": adapter._digest(signed_pair),
                           "generation": recovery1, "prior_idle_verified": False,
                           "prior_in_memory_work": "unknown", "recovery": binding}
            failure = {"kind": "rcat.anyflip.stage.bounded-native-result.v1",
                       "reservation_sha256": adapter._digest(reservation), "source_commit": adapter.RECOVERY_SOURCE,
                       "image_id": adapter.RECOVERY_IMAGE, "prior_idle_verified": False,
                       "prior_in_memory_work": "unknown", "independent_runtime_verification": False,
                       "production_execution_enabled": False, "recovery": binding,
                       "status": "failed_operator_recovery_required", "running_identity_verified": False,
                       "health_verified": False}
            for path, obj in ((grant_path, grant), (marker, reservation), (result, failure)):
                path.write_text(json.dumps(obj))
            previous = {path: path.read_bytes() for path in (grant_path, marker, result)}
            with patch.object(adapter, "_bounded_raw", side_effect=lambda p, **_: p.read_bytes()):
                reconstructed, bindings = adapter._forward_history(candidate, original, evidence, machine)
                self.assertEqual(reconstructed, recovery1)
                self.assertEqual(bindings["recovery1_result_sha256"], adapter._bounded_hash(previous[result]))
                now = datetime(2026,12,17,13,15,tzinfo=timezone.utc)
                with self.assertRaises(adapter.RotationRefused):
                    adapter._recovery_grant(raw, candidate, {**evidence, **bindings}, machine, now, forward=True)
                new_grant = {**grant, **bindings, "kind": adapter.FORWARD_RECOVERY_KIND}
                bound = adapter._recovery_grant(json.dumps(new_grant).encode(), candidate,
                                               {**evidence, **bindings}, machine, now, forward=True)
                self.assertEqual(bound["generation"], "recovery2")
                result.write_text(json.dumps({**failure, "health_verified": True}))
                with self.assertRaises(adapter.RotationRefused):
                    adapter._forward_history(candidate, original, evidence, machine)
                result.write_bytes(previous[result])
                accepted.write_text("settled")
                with self.assertRaises(adapter.RotationRefused):
                    adapter._forward_history(candidate, original, evidence, machine)
            for path, before in previous.items():
                self.assertEqual(path.read_bytes(), before)
            Path(forward["reservation"]).write_text("consumed")
            with self.assertRaises(adapter.RotationRefused):
                adapter._bounded_generation(FIXED, candidate, signed, recovery=True, forward=True)

    def test_forward_reissue_requires_expired_original_and_exact_owner_bound_evidence(self):
        candidate, evidence, machine, old = self.fixture()
        evidence = {**evidence, "recovery1_result_sha256": "sha256:" + "e"*64}
        old = {**old, **evidence, "kind": adapter.FORWARD_RECOVERY_KIND}
        encode = lambda doc: json.dumps(doc).encode("ascii")
        original = encode(old)
        grant = {**old, "issued_at": old["expires_at"], "expires_at": "2026-12-17T14:00:00Z"}
        authority = {"standing_sha256": "sha256:"+"1"*64, "continuity_sha256": "sha256:"+"2"*64,
                     "standing_expires": "2026-12-18T00:00:00Z"}
        now = adapter._bounded_utc(grant["issued_at"])
        document = {"kind": adapter.FORWARD_REISSUE_KIND, "previous_grant_sha256": adapter._bounded_hash(original),
                    "authority": authority, "grant": grant}
        raw = encode(document)
        def verify(payload=raw, prior=original, current=authority, when=now):
            return adapter._forward_reissued_grant(payload, prior, candidate, evidence, machine, when, authority=current)

        result = verify()
        self.assertEqual(result["generation"], "recovery2")
        self.assertEqual(result["grant_sha256"], adapter._bounded_hash(raw))
        self.assertEqual(result["reissue"]["previous_grant_sha256"], adapter._bounded_hash(original))
        self.assertEqual(verify(current=None, when=None), result)
        bad = (
            dict(prior=original+b" "),
            dict(current={**authority, "continuity_sha256": "sha256:"+"3"*64}),
            dict(current=None),
            dict(when=adapter._bounded_utc(grant["expires_at"])),
            dict(payload=encode({**document, "grant": {**grant, "issued_at": old["issued_at"]}})),
            dict(payload=encode({**document, "grant": {**grant, "data_bytes": old["data_bytes"]+1}})),
            dict(payload=encode({**document, "grant": {**grant, "source": "a"*40}})),
            dict(payload=encode({**document, "grant": {**grant, "enabled": False}})),
        )
        for case in bad:
            with self.subTest(case=case.keys()), self.assertRaises(adapter.RotationRefused):
                verify(**case)
        self.assertNotEqual(adapter.forward_reissue_path(), adapter.bounded_recovery_paths(forward=True)[0])

    def test_forward_reissue_refuses_if_same_generation_has_a_reservation(self):
        from contextlib import nullcontext
        with tempfile.TemporaryDirectory() as d, patch.object(adapter, "BOUNDED_POLICY", Path(d)/"policy"), \
             patch.object(adapter, "_helpers", return_value=(FIXED, None, None)), \
             patch.object(adapter, "_rotation_lock", side_effect=nullcontext), \
             patch.object(adapter, "_bounded_raw") as protected_read:
            _, marker, _, _ = adapter.bounded_recovery_paths(forward=True)
            marker.write_text("consumed")
            with self.assertRaises(adapter.RotationRefused):
                adapter.bounded_recover(forward=True, check_authority=lambda: {})
            protected_read.assert_not_called()

    def test_terminal_recovery_paths_are_distinct_and_do_not_replay(self):
        from contextlib import nullcontext
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "BOUNDED_POLICY", Path(tmp)/"policy"):
            r1, r2, r3 = [adapter.bounded_recovery_paths(forward=gen)
                          for gen in (False, True, adapter.TERMINAL_RECOVERY)]
            self.assertEqual(len(set(r1 + r2 + r3)), 12)
            for blocked in r3[1:]:
                blocked.touch()
                with patch.object(adapter, "_helpers", return_value=(FIXED, None, None)), \
                     patch.object(adapter, "_rotation_lock", side_effect=nullcontext), \
                     patch.object(adapter, "_bounded_raw") as read:
                    with self.assertRaises(adapter.RotationRefused):
                        adapter.bounded_terminal_recover(check_authority=lambda: {})
                    read.assert_not_called()
                blocked.unlink()

    def terminal_fixture(self):
        candidate, evidence, machine, original_grant = self.fixture()
        candidate = {**candidate, "source_commit": adapter.RECOVERY_SOURCE}
        evidence = {**evidence, "recovery1_result_sha256": "sha256:"+"e"*64}
        old = {**original_grant, **evidence, "kind": adapter.FORWARD_RECOVERY_KIND}
        raw = lambda x: json.dumps(x, sort_keys=True, separators=(",", ":")).encode("ascii")
        authority = {"standing_sha256": "sha256:"+"1"*64, "continuity_sha256": "sha256:"+"2"*64,
                     "standing_expires": "2026-12-18T00:00:00Z"}
        reissued = {**old, "issued_at": old["expires_at"], "expires_at": "2026-12-17T14:00:00Z"}
        previous = {"kind": adapter.FORWARD_REISSUE_KIND, "previous_grant_sha256": adapter._bounded_hash(raw(old)),
                    "authority": authority, "grant": reissued}
        prior = adapter._forward_reissued_grant(raw(previous), raw(old), candidate, evidence, machine, None)
        return candidate, machine, evidence, old, previous, prior, authority, raw

    def test_terminal_grant_requires_distinct_authorization_and_exact_old_bytes(self):
        candidate, machine, evidence, old, previous, _, authority, raw = self.terminal_fixture()
        evidence = {**evidence, "recovery2_reissue_sha256": adapter._bounded_hash(raw(previous)),
                    "recovery2_result_sha256": "sha256:"+"f"*64}
        grant = {**old, **evidence, "issued_at": "2026-12-17T14:01:00Z", "expires_at": "2026-12-17T14:30:00Z"}
        envelope = {"kind": adapter.TERMINAL_RECOVERY_KIND, "authority": authority, "grant": grant}
        g = {"scratch_volume": "fixture-recovery2"}
        expiry = adapter._bounded_utc(previous["grant"]["expires_at"])
        now = adapter._bounded_utc(grant["issued_at"])
        def verify(doc=envelope, proof=authority, at=now):
            return adapter._terminal_grant(raw(doc), candidate, evidence, machine, g, expiry, at, authority=proof)
        with patch.object(adapter, "_bounded_raw", return_value=raw(previous)):
            binding = verify()
            self.assertEqual(binding["generation"], adapter.TERMINAL_RECOVERY)
            self.assertEqual(binding["grant_sha256"], adapter._bounded_hash(raw(envelope)))
            cases = (
                {"doc": {**envelope, "kind": adapter.FORWARD_REISSUE_KIND}},
                {"doc": {**envelope, "grant": {**grant, "issued_at": old["issued_at"]}}},
                {"doc": {**envelope, "grant": {**grant, "data_bytes": grant["data_bytes"]+1}}},
                {"proof": {**authority, "standing_sha256": "sha256:"+"9"*64}},
                {"proof": None},
                {"at": adapter._bounded_utc(grant["expires_at"])},
            )
            for kw in cases:
                with self.subTest(kw=kw), self.assertRaises(adapter.RotationRefused):
                    verify(**kw)
        with patch.object(adapter, "_bounded_raw", return_value=raw(previous)+b" "):
            with self.assertRaises(adapter.RotationRefused):
                verify()

    def test_terminal_history_refuses_altered_or_settled_recovery2(self):
        candidate, machine, evidence, old, previous, prior, _, raw = self.terminal_fixture()
        original = {"slot": "/fixture/slot", "recovery": "/fixture/recovery", "scratch_volume": "fixture",
                    "rotation_inputs_sha256": "sha256:"+"a"*64}
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "BOUNDED_POLICY", Path(tmp)/"policy"), \
             patch.object(adapter, "_bounded_raw", side_effect=lambda p: p.read_bytes()):
            original_path, marker, result, accepted = adapter.bounded_recovery_paths(forward=True)
            original_path.write_bytes(raw(old))
            adapter.forward_reissue_path().write_bytes(raw(previous))
            attempt = {"kind": "rcat.anyflip.stage.bounded-native-attempt.v1", "candidate": candidate,
                "rotation_inputs_sha256": original["rotation_inputs_sha256"],
                "generation": {**original, "slot": original["slot"]+"-recovery2",
                    "recovery": original["recovery"]+"-recovery2", "scratch_volume": "fixture-recovery2",
                    "reservation": str(marker)}, "prior_idle_verified": False,
                "prior_in_memory_work": "unknown", "recovery": prior}
            failed = {"kind": "rcat.anyflip.stage.bounded-native-result.v1",
                "reservation_sha256": adapter._digest(attempt), "source_commit": adapter.RECOVERY_SOURCE,
                "image_id": adapter.RECOVERY_IMAGE, "prior_idle_verified": False,
                "prior_in_memory_work": "unknown", "independent_runtime_verification": False,
                "production_execution_enabled": False, "recovery": prior,
                "status": "failed_operator_recovery_required", "running_identity_verified": False,
                "health_verified": False, "failure_phase": "secure_scratch", "failure_class": "unexpected"}
            marker.write_bytes(raw(attempt))
            result.write_bytes(raw(failed))
            _, evidence2, _ = adapter._terminal_history(candidate, original, evidence, machine)
            self.assertEqual(evidence2["recovery2_result_sha256"], adapter._bounded_hash(raw(failed)))
            for change in ({"failure_phase": "start_and_verify_candidate"}, {"health_verified": True},
                           {"reservation_sha256": "sha256:"+"0"*64}):
                result.write_bytes(raw({**failed, **change}))
                with self.subTest(change=change), self.assertRaises(adapter.RotationRefused):
                    adapter._terminal_history(candidate, original, evidence, machine)
            result.write_bytes(raw(failed))
            accepted.write_bytes(b"{}")
            with self.assertRaises(adapter.RotationRefused):
                adapter._terminal_history(candidate, original, evidence, machine)

    def test_terminal_execution_requires_fresh_facts_once_and_rechecks_live_authority(self):
        from contextlib import nullcontext
        candidate, machine, evidence, _, previous_reissue, _, authority, _ = self.terminal_fixture()
        extra = {"recovery2_reissue_sha256": adapter._digest(previous_reissue)}
        complete = {**evidence, **extra}
        original = {"slot": "/fixture/slot"}
        previous = {"scratch_volume": "fixture-recovery2"}
        end = adapter._bounded_utc(previous_reissue["grant"]["expires_at"])
        stopped = {"fixture": "stopped epoch"}
        binding = {"generation": adapter.TERMINAL_RECOVERY, "data_sha256": "fixture-data", "data_bytes": 5}
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as patches:
            def mock(key, **kw):
                return patches.enter_context(patch.object(adapter, key, **kw))
            mock("BOUNDED_POLICY", new=Path(tmp)/"policy")
            grant, marker, _, _ = adapter.bounded_recovery_paths(forward=adapter.TERMINAL_RECOVERY)
            grant.write_bytes(b"protected fixture")
            mock("_rotation_lock", side_effect=nullcontext)
            mock("_helpers", return_value=(FIXED, None, None))
            mock("_bounded_raw", side_effect=lambda p:p.read_bytes())
            mock("_recovery_machine", return_value=machine)
            mock("_terminal_facts_locked", return_value=(candidate, {}, stopped, complete, "fixture-data", 5, previous, end))
            mock("_terminal_grant", return_value=binding)
            gen = mock("_bounded_generation", return_value={"reservation": str(marker)})
            mock("_failed_recovery_evidence", return_value=(candidate, original, None, None, evidence))
            mock("_forward_history", return_value=(None, {}))
            mock("_terminal_history", return_value=(previous, extra, end))
            mock("_accepted_baseline", return_value=(adapter.ANCHOR, adapter.ANCHOR_SLOT, adapter.BOUNDED_PREFIX))
            mock("_bounded_cold_snapshot", return_value=stopped)
            mock("_read", side_effect=lambda p:json.loads(p.read_text()))
            check = Mock(return_value=authority)
            def execute(helpers, report, recheck, *, recovery):
                self.assertEqual(recovery, binding)
                recheck()
                marker.write_text("{}")
                recheck({})
                check.return_value = None
                with self.assertRaises(adapter.RotationRefused):
                    recheck({})
                return {"fixture": "attempt consumed; no activation in mock"}
            run = mock("_bounded_execute_locked", side_effect=execute)
            self.assertIn("fixture", adapter.bounded_terminal_recover(check_authority=check))
            gen.assert_called_once_with(FIXED, candidate, {}, recovery=True, forward=adapter.TERMINAL_RECOVERY)
            with self.assertRaises(adapter.RotationRefused):
                adapter.bounded_terminal_recover(check_authority=check)
            run.assert_called_once()
            self.assertEqual(grant.read_bytes(), b"protected fixture")

    def test_forward_dispatch_without_live_authority_callback_fails_before_native_load(self):
        with patch.object(adapter, "_helpers") as helpers:
            with self.assertRaises(adapter.RotationRefused):
                adapter.bounded_recover(forward=True)
            helpers.assert_not_called()

    def test_forward_failure_records_fixed_phase_without_error_text_and_never_starts(self):
        candidate = {"source_commit": adapter.RECOVERY_SOURCE, "stopped_epoch": EPOCH,
                     "execution_authorized": True, "image_id": adapter.RECOVERY_IMAGE}
        pair = {"from": adapter.ANCHOR, "to": {"source_commit": adapter.RECOVERY_SOURCE}}
        signed = {"rotation_inputs": pair, "rotation_inputs_sha256": adapter._digest(pair)}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root/(adapter.BOUNDED_PREFIX+".recovery2.native-attempt.json")
            outcome = root/(adapter.BOUNDED_PREFIX+".recovery2.native-result.json")
            gen = {"slot": str(root/"slot"), "recovery": str(root/"snapshot"),
                   "scratch_volume": "fixture2", "reservation": str(marker)}
            hooks = types.SimpleNamespace(_compose=Mock())
            with patch.object(adapter, "_bounded_generation", return_value=gen) as generate, \
                 patch.object(adapter, "_load", side_effect=[hooks, object(), object()]), \
                 patch.object(adapter, "_bounded_new_dir", side_effect=OSError("not-for-the-receipt")):
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_execute_locked(HELPERS, {
                        "candidate": candidate, "signed_pair": signed, "fresh_generation": gen,
                        "status": "custody_and_stopped_baseline_verified",
                    }, lambda *a, **kw: None, recovery={"generation": "recovery2"})
            generate.assert_called_once_with(FIXED, candidate, signed, recovery=True, forward=True)
            hooks._compose.assert_not_called()
            self.assertTrue(marker.exists())
            self.assertEqual(json.loads(outcome.read_text())["failure_phase"], "provision_directories")
            self.assertEqual(json.loads(outcome.read_text())["failure_class"], "local_io")
            self.assertNotIn("not-for-the-receipt", outcome.read_text())

    def test_loaded_scratch_policy_refusal_is_not_reported_as_unexpected(self):
        # The exact adapter is loaded into a second module instance in production.
        isolated_spec = importlib.util.spec_from_file_location("isolated_test_adapter", SCRIPT)
        child = importlib.util.module_from_spec(isolated_spec)
        isolated_spec.loader.exec_module(child)
        self.assertIsNot(child.RotationRefused, adapter.RotationRefused)
        candidate = {"source_commit": adapter.RECOVERY_SOURCE, "image_id": adapter.RECOVERY_IMAGE,
                     "pins_digest": "sha256:" + "3"*64, "bundle_digest": "sha256:"+"4"*64, "execution_authorized": True, "stopped_epoch": EPOCH}
        entry = {"filename": "fixture.tar", "archive_digest": "sha256:"+"5"*64}
        pair = {"from": entry, "to": entry}
        signed = {"rotation_inputs": pair, "rotation_inputs_sha256": adapter._digest(pair),
                  "baseline_bundle_digest": "sha256:"+"6"*64}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root/(adapter.BOUNDED_PREFIX+".recovery2.native-attempt.json")
            result = root/(adapter.BOUNDED_PREFIX+".recovery2.native-result.json")
            gen = {"slot": str(root/"slot"), "recovery": str(root/"checkpoint"), "reservation": str(marker),
                   "scratch_volume": "fixture-volume"}
            report = {"candidate": candidate, "signed_pair": signed, "fresh_generation": gen,
                      "status": "custody_and_stopped_baseline_verified"}
            importer = types.SimpleNamespace(_file=Mock(), LIMIT=100, BUNDLE_LIMIT=100)
            with patch.object(adapter, "_bounded_generation", return_value=gen), \
                 patch.object(adapter, "_load", side_effect=[child, object(), importer]), \
                 patch.object(adapter, "_bounded_new_dir"), patch.object(adapter, "_protected_dir"), \
                 patch.object(adapter, "_docker", side_effect=["", "fixture-volume", '[{"CreatedAt":"fixture"}]']), \
                 patch.object(child, "_write_once"), \
                 patch.object(child, "_prepare_bounded_scratch",
                              side_effect=child.RotationRefused("details must not leak")), \
                 patch.object(child, "_compose") as start:
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_execute_locked(HELPERS, report, lambda *_: None,
                                                    recovery={"generation": "recovery2"})
                start.assert_not_called()
            native = json.loads(result.read_text())
            self.assertTrue(marker.exists())
            self.assertEqual(native["failure_phase"], "secure_scratch")
            self.assertEqual(native["failure_class"], "policy_refused")
            self.assertNotIn("details must not leak", result.read_text())
            self.assertFalse(native["running_identity_verified"])

    def test_recovery_native_failure_preserves_both_reservations(self):
        candidate = {"source_commit":adapter.RECOVERY_SOURCE,"stopped_epoch":EPOCH,
                     "execution_authorized":True,"image_id":adapter.RECOVERY_IMAGE}
        pair = {"from":adapter.ANCHOR,"to":{"source_commit":adapter.RECOVERY_SOURCE}}
        signed = {"rotation_inputs":pair,"rotation_inputs_sha256":adapter._digest(pair)}
        binding = {"grant_sha256":"sha256:"+"1"*64,"data_sha256":"sha256:"+"2"*64,"data_bytes":5}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root/(adapter.BOUNDED_PREFIX+".native-attempt.json")
            old_result = root/(adapter.BOUNDED_PREFIX+".native-result.json")
            old.write_text("original attempt")
            old_result.write_text("original result")
            marker = root/(adapter.BOUNDED_PREFIX+".recovery1.native-attempt.json")
            result = root/(adapter.BOUNDED_PREFIX+".recovery1.native-result.json")
            gen = {"slot":str(root/"fresh"),"recovery":str(root/"snapshot"),
                   "scratch_volume":"fresh","reservation":str(marker)}
            report = {"candidate":candidate,"signed_pair":signed,"fresh_generation":gen,
                      "status":"custody_and_stopped_baseline_verified"}
            def refused(directory):
                self.assertEqual(json.loads(marker.read_text())["recovery"],binding)
                raise OSError("fixture failure")
            with patch.object(adapter,"_bounded_generation",return_value=gen), \
                 patch.object(adapter,"_load",side_effect=[types.SimpleNamespace(),object(),object()]), \
                 patch.object(adapter,"_bounded_new_dir",side_effect=refused), \
                 patch.object(adapter,"_compose") as compose:
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_execute_locked(HELPERS,report,lambda *a,**kw:None,recovery=binding)
                compose.assert_not_called()
            self.assertEqual(old.read_text(),"original attempt")
            self.assertEqual(old_result.read_text(),"original result")
            self.assertEqual(json.loads(result.read_text())["status"],"failed_operator_recovery_required")
            self.assertEqual(json.loads(result.read_text())["recovery"],binding)

    def test_no_grant_or_consumed_recovery_never_executes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter,"_helpers",return_value=HELPERS), \
             patch.object(adapter,"_rotation_lock"),patch.object(adapter,"BOUNDED_POLICY",Path(tmp)/"policy"), \
             patch.object(adapter,"_bounded_raw",side_effect=FileNotFoundError), \
             patch.object(adapter,"_bounded_execute_locked") as execute:
            with self.assertRaises(FileNotFoundError):
                adapter.bounded_recover()
            adapter.bounded_recovery_paths()[1].write_text("consumed")
            with self.assertRaises(adapter.RotationRefused):
                adapter.bounded_recover()
            execute.assert_not_called()


class BoundedCustodyTests(unittest.TestCase):
    """Only synthetic objects and mocked read-only native checks; no Host."""
    def test_successors_require_linked_native_and_independent_results(self):
        files={}
        tip=adapter.ANCHOR
        with patch.object(adapter,"_read",side_effect=files.__getitem__), \
             patch.object(adapter,"_protected_dir"), \
             patch.object(os.path,"lexists",side_effect=files.__contains__):
            for i,c in enumerate("abc",118):
                before=tip
                version="v0.2.0-rc."+str(i)
                tip=dict(filename="anyflip-web_"+version+"_linux_amd64.docker.tar",
                         source_commit=c*40,image_id="sha256:"+c*64,archive_digest="sha256:"+c*64)
                prefix="anyflip-bounded-"+before["source_commit"]
                slot=adapter.SLOT.parent/(prefix+"-"+tip["source_commit"])
                marker=adapter.BOUNDED_POLICY.with_name(prefix+".native-attempt.json")
                pair={"schema_version":1,"kind":"rcat.anyflip.stage.rotation_inputs",
                      "application":adapter.APP,"environment":"staging","from":before,"to":tip}
                files[slot/"inputs"/"rotation.json"]=pair
                reservation={"kind":"rcat.anyflip.stage.bounded-native-attempt.v1",
                     "candidate":dict(tip,version=version,execution_authorized=True),
                     "rotation_inputs_sha256":adapter._digest(pair),
                     "generation":{"slot":str(slot),"reservation":str(marker),
                                   "rotation_inputs_sha256":adapter._digest(pair)}}
                files[marker]=reservation
                result={"kind":"rcat.anyflip.stage.bounded-native-result.v1",
                        "status":"stage_rotation_passed","source_commit":tip["source_commit"],
                        "image_id":tip["image_id"],"reservation_sha256":adapter._digest(reservation),
                        "running_identity_verified":True,"health_verified":True,
                        "production_execution_enabled":False,"independent_runtime_verification":False,
                        "prior_idle_verified":False,"prior_in_memory_work":"unknown"}
                files[marker.with_name(prefix+".native-result.json")]=result
                self.assertEqual(adapter._accepted_baseline()[0],before)
                ack={"comment_id":i,"receipt":dict(result,independent_runtime_verification=True,
                     stage_app_actor_id=354878936,target="anyflip-downloader")}
                files[marker.with_name(prefix+".accepted.json")]=ack
                self.assertEqual(adapter._accepted_baseline()[:2],(tip,slot))
            ack["comment_id"]=118
            with self.assertRaises(adapter.RotationRefused):
                adapter._accepted_baseline()
            ack["comment_id"]=120
            result["health_verified"]=False
            with self.assertRaises(adapter.RotationRefused):
                adapter._accepted_baseline()

    def fixture(self):
        now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
        window = {"issued_at": "2026-12-08T00:00:00Z", "expires_at": "2026-12-09T00:00:00Z"}
        parent = {"kind": "rcat.stage.l3.intake.v1", "enabled": True, "pending": {}, **window}
        def raw(obj):
            return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("ascii")
        enrollment = {"baseline": adapter.BOUNDED_BASELINE["source_commit"],
                      "bridge": "a" * 40, "version": "v0.2.0-rc.118",
                      "anyflip_verifier": "/opt/reviewed/verify-attested-staging-archive.py"}
        companion = {"kind": "rcat.stage.l3.bounded-pilot.v1",
                     "intake_policy_digest": adapter._bounded_hash(raw(parent)),
                     "pending": {"anyflip": enrollment}, **window}
        machine = "b" * 32
        policy = {"kind": "rcat.anyflip.stage.bounded-rotation.v1", "enabled": True,
                  "machine_id": machine, "baseline": dict(adapter.BOUNDED_BASELINE),
                  "bridge": enrollment["bridge"], "version": enrollment["version"],
                  "authority_digest": adapter._bounded_hash(raw(companion)),
                  "maintenance": adapter.MAINTENANCE, **window}
        pin = {"source": "c" * 40, "run_id": 123, "artifact_id": 456, "event": "push",
               "wrapper_digest": "sha256:" + "d" * 64, "subject_digest": "sha256:" + "e" * 64,
               "image_id": "sha256:" + "f" * 64, "version": policy["version"],
               "anyflip_verifier": enrollment["anyflip_verifier"]}
        attempt = {"authority_digest": policy["authority_digest"], "source": pin["source"]}
        resolved = {"kind": "rcat.stage.l3.bounded-custody.v1",
                    "authority_digest": policy["authority_digest"], "pins": pin, "deployment_executed": False}
        receipt = {"kind": "rcat.stage.l3.custody.v1", "target": "anyflip",
                   "pins_digest": adapter._digest(pin), "source": pin["source"],
                   "run_id": pin["run_id"], "artifact_id": pin["artifact_id"],
                   "subject_digest": pin["subject_digest"], "bundle_digest": "sha256:" + "1" * 64,
                   "deployment_executed": False}
        return [policy, parent, companion, attempt, resolved, receipt], machine, now, raw

    def test_exact_candidate_and_no_execution_authority(self):
        rows, machine, now, raw = self.fixture()
        result = adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        self.assertEqual(result["source_commit"], rows[4]["pins"]["source"])
        self.assertEqual(result["archive_digest"], rows[4]["pins"]["subject_digest"])
        self.assertEqual(result["policy_digest"], adapter._bounded_hash(raw(rows[0])))
        self.assertNotIn("github_comment_id", result)
        self.assertNotIn("staging_execution_enabled", result)

    def exact_fixture(self, fields):
        rows, machine, now, raw = self.fixture()
        policy, _, companion, attempt, resolved, _ = rows
        companion["pending"]["anyflip"].update(fields)
        authority = adapter._bounded_hash(raw(companion))
        for obj in (policy, attempt, resolved):
            obj["authority_digest"] = authority
        return rows, machine, now, raw

    def test_reviewed_web_bootstrap_requires_exact_cold_projected_binding(self):
        baseline = dict(adapter.BOUNDED_BASELINE, source_commit=adapter.REVIEWED_WEB_BOOTSTRAP_BASE)
        with patch.object(adapter, "BOUNDED_BASELINE", baseline), \
             patch.object(adapter, "COMPOSE_DIGEST", adapter.HANDOFF_COMPOSE_DIGEST):
            rows, machine, now, raw = self.exact_fixture({"source": "c" * 40, "tree": "e" * 40})
            policy, _, companion, attempt, resolved, receipt = rows
            enrollment = companion["pending"]["anyflip"]
            version = "v0.2.0-rc.121"
            for item in (policy, enrollment, resolved["pins"]):
                item["version"] = version
            authority = adapter._bounded_hash(raw(companion))
            for item in (policy, attempt, resolved):
                item["authority_digest"] = authority
            receipt["pins_digest"] = adapter._digest(resolved["pins"])
            policy.update(kind=adapter.BOUNDED_COLD_KIND, execution_authorized=True,
                          stopped_epoch=EPOCH, prior_work_acknowledgement=adapter.PRESERVATION_ACK)
            binding = (baseline["source_commit"],policy["bridge"],enrollment["source"],
                       enrollment["tree"],authority)

            def parse(call_binding=binding):
                return adapter._bounded_candidate(*(raw(x) for x in rows), machine, now,
                                                  reviewed_web_bootstrap=call_binding)

            self.assertEqual(parse()["source_commit"], binding[2])
            for wrong in (None, ("0"*40,)+binding[1:], binding[:2]+("d"*40,)+binding[3:]):
                with self.subTest(wrong=wrong), self.assertRaises(adapter.RotationRefused):
                    parse(wrong)
            with patch.object(adapter, "COMPOSE_DIGEST", "sha256:"+"0"*64), \
                 self.assertRaises(adapter.RotationRefused):
                parse()
            policy["stopped_epoch"] = {"container_id": ID, "started_at": EPOCH["started_at"]}
            with self.assertRaises(adapter.RotationRefused):
                parse()

    def test_exact_companion_binds_source_to_independent_custody(self):
        rows, machine, now, raw = self.exact_fixture({"source": "c" * 40, "tree": "e" * 40})
        result = adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        self.assertEqual(result["source_commit"], "c" * 40)
        self.assertNotIn("execution_authorized", result)

        # A complete, otherwise consistent receipt for another signed source
        # must not unlock the native transaction under this enrollment.
        _, _, _, attempt, resolved, receipt = rows
        attempt["source"] = resolved["pins"]["source"] = receipt["source"] = "d" * 40
        receipt["pins_digest"] = adapter._digest(resolved["pins"])
        with self.assertRaises(adapter.RotationRefused):
            adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)

    def test_malformed_or_partial_exact_enrollment_fails_closed(self):
        for fields in ({"source": "c" * 40}, {"tree": "e" * 40},
                       {"source": None, "tree": "e" * 40},
                       {"source": "c" * 40, "tree": "0" * 40},
                       {"source": "c" * 40, "tree": "E" * 40},
                       {"source": "c" * 40, "tree": "e" * 40, "other": False}):
            with self.subTest(fields=fields), self.assertRaises(adapter.RotationRefused):
                rows, machine, now, raw = self.exact_fixture(fields)
                adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)

    def test_changed_policy_custody_replay_and_event_refuse(self):
        changes = [(0, "enabled", False), (0, "machine_id", "e" * 32),
                   (0, "baseline", {}), (0, "expires_at", "2026-12-10T00:00:00Z"),
                   (0, "bridge", "9" * 40), (1, "enabled", False),
                   (2, "pending", {}), (3, "source", "9" * 40),
                   (4, "deployment_executed", True), (5, "pins_digest", "sha256:" + "0" * 64)]
        for index, key, value in changes:
            rows, machine, now, raw = self.fixture()
            rows[index][key] = value
            with self.subTest(index=index, key=key), self.assertRaises(adapter.RotationRefused):
                adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        for key, value in (("event", "workflow_dispatch"), ("source", adapter.BOUNDED_BASELINE["source_commit"]),
                           ("source", "a" * 40), ("run_id", True),
                           ("subject_digest", adapter.BOUNDED_BASELINE["archive_digest"])):
            rows, machine, now, raw = self.fixture()
            rows[4]["pins"][key] = value
            with self.subTest(pin=key), self.assertRaises(adapter.RotationRefused):
                adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)

    def test_execution_grant_requires_explicit_cold_root_policy(self):
        rows, machine, now, raw = self.cold_fixture()
        rows[0]["execution_authorized"] = True
        result = adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        self.assertIs(result["execution_authorized"], True)
        rows[0]["execution_authorized"] = False
        with self.assertRaises(adapter.RotationRefused):
            adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        del rows[0]["execution_authorized"]
        self.assertNotIn("execution_authorized", adapter._bounded_candidate(*(raw(x) for x in rows), machine, now))
        with patch.object(adapter, "_bounded_generation") as generation, patch.object(adapter, "_write_once") as write:
            with self.assertRaises(adapter.RotationRefused):
                adapter._bounded_execute_locked(HELPERS, {"candidate": result | {"execution_authorized": False}}, lambda: None)
            generation.assert_not_called()
            write.assert_not_called()

    def test_expired_policy_refuses(self):
        rows, machine, now, raw = self.fixture()
        with self.assertRaises(adapter.RotationRefused):
            adapter._bounded_candidate(*(raw(x) for x in rows), machine, now + timedelta(days=2))

    def test_native_archive_reverification_binds_bytes_bundle_and_push(self):
        rows, machine, now, raw = self.fixture()
        bundle_bytes = b"synthetic signed bundle fixture"
        rows[5]["bundle_digest"] = adapter._bounded_hash(bundle_bytes)
        candidate = adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        with tempfile.TemporaryDirectory() as directory:
            custody = Path(directory)
            archive = custody / ("anyflip-web_" + candidate["version"] + "_linux_amd64.docker.tar")
            archive.write_bytes(b"synthetic archive")
            bundle = custody / "bundle.jsonl"
            bundle.write_bytes(bundle_bytes)
            (custody / "receipt.json").write_bytes(raw(rows[5]))
            expected = {"status": "signed_staging_archive_verified",
                        "source_commit": candidate["source_commit"],
                        "archive_digest": candidate["archive_digest"],
                        "image_id": candidate["image_id"],
                        "production_execution_enabled": False, "docker_image_loaded": False}
            verify = Mock(return_value=expected)
            verifier = types.SimpleNamespace(archive_verifier=types.SimpleNamespace(verify_archive=verify))
            with patch.object(adapter, "_protected_dir"), patch.object(adapter, "_protected_file"), \
                 patch.object(adapter, "_bounded_raw", side_effect=lambda p, **kw: p.read_bytes()):
                self.assertEqual(adapter._bounded_verified_archive(custody, candidate, verifier), expected)
                verify.assert_called_once_with(archive, candidate["source_commit"],
                    candidate["archive_digest"], candidate["image_id"],
                    require_svelte_only=True, protected_offline_bundle=bundle, expected_event="push")
                verify.reset_mock()
                bundle.write_bytes(b"tampered")
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_verified_archive(custody, candidate, verifier)
                verify.assert_not_called()
                bundle.write_bytes(bundle_bytes)
                verify.return_value = {**expected, "docker_image_loaded": True}
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_verified_archive(custody, candidate, verifier)

    def test_pair_uses_old_signed_bytes_not_old_approval(self):
        rows, machine, now, raw = self.fixture()
        candidate = adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        before = adapter.BOUNDED_BASELINE
        with tempfile.TemporaryDirectory() as directory:
            slot = Path(directory)
            inputs = slot / "inputs"
            inputs.mkdir()
            archive = inputs / before["filename"]
            archive.write_bytes(b"synthetic baseline archive")
            bundle = inputs / (before["filename"] + ".attestation.jsonl")
            bundle.write_bytes(b"synthetic baseline bundle")
            (slot / "attempt.json").write_text("consumed old attempt")
            expected = {"status": "signed_staging_archive_verified",
                        "source_commit": before["source_commit"], "archive_digest": before["archive_digest"],
                        "image_id": before["image_id"],
                        "production_execution_enabled": False, "docker_image_loaded": False}
            verify = Mock(return_value=expected)
            verifier = types.SimpleNamespace(ARTIFACT_KEYS=set(before), ROTATION_KIND="rcat.anyflip.stage.rotation_inputs",
                       _archive_entry=lambda x: x, _historical_baseline=lambda x: False,
                       archive_verifier=types.SimpleNamespace(verify_archive=verify))
            with patch.object(adapter, "SLOT", slot), patch.object(adapter, "_protected_dir"), \
                 patch.object(adapter, "_protected_file"), \
                 patch.object(adapter, "_bounded_raw", side_effect=lambda p, **kw: p.read_bytes()):
                result = adapter._bounded_signed_pair(candidate, verifier)
                self.assertEqual(result["rotation_inputs"]["from"], before)
                self.assertEqual(result["rotation_inputs"]["to"]["source_commit"], candidate["source_commit"])
                self.assertEqual(result["rotation_inputs_sha256"], adapter._digest(result["rotation_inputs"]))
                self.assertEqual(result["publication_events"], {"from": "workflow_dispatch", "to": "push"})
                verify.assert_called_once_with(archive, before["source_commit"], before["archive_digest"],
                    before["image_id"], require_svelte_only=True, protected_offline_bundle=bundle,
                    expected_event="workflow_dispatch")
                verify.return_value = {**expected, "image_id": candidate["image_id"]}
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_signed_pair(candidate, verifier)
            self.assertEqual((slot / "attempt.json").read_text(), "consumed old attempt")
            self.assertEqual(set(p.name for p in slot.iterdir()), {"inputs", "attempt.json"})

    def cold_fixture(self):
        rows, machine, now, raw = self.fixture()
        rows[0].update(kind=adapter.BOUNDED_COLD_KIND, stopped_epoch=EPOCH,
                       prior_work_acknowledgement=adapter.PRESERVATION_ACK)
        return rows, machine, now, raw

    def test_stopped_authority_is_domain_separated_and_never_claims_prior_idle(self):
        rows, machine, now, raw = self.cold_fixture()
        result = adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        self.assertEqual(result["stopped_epoch"], EPOCH)
        self.assertIs(result["prior_idle_verified"], False)
        self.assertEqual(result["prior_in_memory_work"], "unknown")
        for key, value in (("stopped_epoch", {}), ("prior_work_acknowledgement", "idle"),
                           ("kind", "rcat.anyflip.stage.bounded-rotation.v1")):
            rows, machine, now, raw = self.cold_fixture()
            rows[0][key] = value
            with self.subTest(key=key), self.assertRaises(adapter.RotationRefused):
                adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)

    def test_cold_snapshot_refuses_epoch_drift_without_idle_or_compose(self):
        candidate = {"stopped_epoch": EPOCH}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(adapter, "_stop_marker", return_value=EPOCH) as stopped, \
             patch.object(adapter, "_volume", return_value=Path(directory)), \
             patch.object(adapter, "_no_mount_below") as mounts, \
             patch.object(adapter, "_idle") as idle, patch.object(adapter, "_compose") as compose:
            snapshot = adapter._bounded_cold_snapshot(HELPERS[0], candidate)
            self.assertEqual(snapshot["stopped_epoch"], EPOCH)
            self.assertIs(snapshot["exclusive_maintenance_verified"], False)
            self.assertIs(snapshot["prior_idle_verified"], False)
            mounts.assert_called_once_with(Path(directory))
            stopped.side_effect = [EPOCH, {**EPOCH, "finished_at": "2026-11-30T16:00:00Z"}]
            with self.assertRaises(adapter.RotationRefused):
                adapter._bounded_cold_snapshot(HELPERS[0], candidate)
            idle.assert_not_called()
            compose.assert_not_called()

    def test_fresh_generation_never_reuses_historical_slot_or_scratch(self):
        rows, machine, now, raw = self.cold_fixture()
        candidate = adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        pair = {"from": adapter.BOUNDED_BASELINE, "to": {"source_commit": candidate["source_commit"]}}
        signed = {"rotation_inputs": pair, "rotation_inputs_sha256": adapter._digest(pair)}
        with tempfile.TemporaryDirectory() as directory, patch.object(adapter, "_protected_dir"), \
             patch.object(adapter, "_docker", return_value=adapter.SCRATCH_VOLUME) as docker:
            root = Path(directory)
            old_slot, old_recovery = root / "old-slot", root / "old-recovery"
            old_slot.mkdir()
            old_recovery.mkdir()
            (old_slot / "attempt.json").write_text("historical consumed slot")
            with patch.object(adapter, "SLOT", old_slot), patch.object(adapter, "RECOVERY", old_recovery), \
                 patch.object(adapter, "BOUNDED_POLICY", root / "policy.json"):
                planned = adapter._bounded_generation(HELPERS[0], candidate, signed)
                self.assertNotEqual(planned["slot"], str(old_slot))
                self.assertNotEqual(planned["recovery"], str(old_recovery))
                self.assertNotEqual(planned["scratch_volume"], adapter.SCRATCH_VOLUME)
                self.assertFalse(planned["provisioned"])
                self.assertFalse(planned["staging_execution_enabled"])
                docker.return_value = planned["scratch_volume"]
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_generation(HELPERS[0], candidate, signed)
                docker.return_value = adapter.SCRATCH_VOLUME
                Path(planned["reservation"]).write_text("consumed")
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_generation(HELPERS[0], candidate, signed)
                self.assertEqual((old_slot / "attempt.json").read_text(), "historical consumed slot")
                self.assertEqual(list(old_recovery.iterdir()), [])

    def test_bounded_reservation_precedes_generation_and_preserves_failure(self):
        rows, machine, now, raw = self.cold_fixture()
        rows[0]["execution_authorized"] = True
        candidate = adapter._bounded_candidate(*(raw(x) for x in rows), machine, now)
        pair = {"from": adapter.BOUNDED_BASELINE, "to": {"source_commit": candidate["source_commit"]}}
        signed = {"rotation_inputs": pair, "rotation_inputs_sha256": adapter._digest(pair)}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gen = {"slot": str(root / "fresh"), "recovery": str(root / "recovery"),
                   "scratch_volume": "rcat-anyflip-stage-bounded-" + candidate["source_commit"],
                   "reservation": str(root / "attempt.json")}
            report = {"candidate": candidate, "signed_pair": signed, "fresh_generation": gen,
                      "status": "custody_and_stopped_baseline_verified"}
            result_path = root / (adapter.BOUNDED_PREFIX + ".native-result.json")
            def refuse(directory):
                self.assertTrue(Path(gen["reservation"]).is_file())
                raise OSError("fixture provisioning refused")
            with patch.object(adapter, "_bounded_generation", return_value=gen), \
                 patch.object(adapter, "_load", side_effect=[types.SimpleNamespace(), object(), object()]), \
                 patch.object(adapter, "_bounded_new_dir", side_effect=refuse), \
                 patch.object(adapter, "_compose") as compose:
                with self.assertRaises(adapter.RotationRefused):
                    adapter._bounded_execute_locked(HELPERS, report, lambda *args, **kwargs: None)
                compose.assert_not_called()
            self.assertTrue(Path(gen["reservation"]).is_file())
            self.assertEqual(json.loads(result_path.read_text())["status"], "failed_operator_recovery_required")

    def test_preflight_refuses_consumed_marker_before_host_or_docker(self):
        with patch.object(adapter, "_helpers", return_value=HELPERS), \
             patch.object(adapter, "_rotation_lock") as lock, \
             patch.object(adapter, "_protected_dir"), \
             patch.object(adapter.os.path, "lexists", return_value=True), \
             patch.object(adapter, "_host") as host, patch.object(adapter, "_docker") as docker:
            lock.return_value.__enter__.return_value = None
            with self.assertRaises(adapter.RotationRefused):
                adapter.bounded_preflight()
            host.assert_not_called()
            docker.assert_not_called()


class SecureScratchTransactionTests(unittest.TestCase):
    def test_terminal_sequence_fixed_guard_ids_and_no_retry(self):
        from scratch_guard_sequence import run
        for case, expected in (
            ("stable", None), ("stable-observed-mode", None), ("parent-mode", "parent_mode"),
            ("label-drift", "volume_labels"), ("expire-after-create", "recheck_grant"),
            ("authority-drift", "recheck_authority"), ("label-transient", "volume_labels"),
            ("container-transient", "volume_in_use"), ("mount-transient", "data_mount_topology"),
            ("stopped-drift", "recheck_stopped_epoch"), ("moby-ctime", None),
            ("moby-timestamp-forged", "volume_created_at"), ("moby-drift-after-rebind", "volume_created_at"),
            ("fixed-continuation", None),
        ):
            with self.subTest(case=case):
                run(case, expected_guard=expected)



class SecureScratchDiagnosticTests(unittest.TestCase):
    def test_diagnostic_uses_separate_write_once_paths_and_refuses_drift(self):
        for fault in (None, "authority", "epoch", "cleanup", "nonempty", "mounted", "changed", "tampered"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                base = Path(temp)
                grant, r3a, r3r, accepted = (base / f for f in ("grant", "r3-attempt", "r3-result", "accepted"))
                pair = {"fixture": "retained rotation"}
                candidate = {"source_commit": adapter.RECOVERY_SOURCE, "image_id": adapter.RECOVERY_IMAGE}
                scope, stopped = {"scope": "existing standing"}, {"epoch": "unchanged"}
                original = {"slot": "/original", "recovery": "/snapshot", "scratch_volume": "old"}
                suffix = adapter._recovery_suffix(True, adapter.TERMINAL_RECOVERY)
                old = {"generation": {**original, "slot": original["slot"]+suffix,
                    "recovery": original["recovery"]+suffix, "scratch_volume": "old"+suffix, "reservation": str(r3a)},
                    "rotation_inputs_sha256": adapter._digest(pair), "recovery": {"terminal_authority": scope}}
                failed = {**candidate, "status": "failed_operator_recovery_required", "failure_phase": "secure_scratch",
                          "failure_class": "policy_refused", "running_identity_verified": False,
                          "health_verified": False, "production_execution_enabled": False}
                for p, v in ((grant, {}), (r3a, old), (r3r, failed)):
                    p.write_text(json.dumps(v))
                retained = {p: p.read_bytes() for p in (grant, r3a, r3r)}
                events, data, calls = [], {}, []
                real_hash = adapter._bounded_hash

                def mock(name, **kw):
                    return stack.enter_context(patch.object(adapter, name, **kw))

                def hash_raw(raw):
                    if fault != "tampered" and raw == retained[grant]:
                        return "sha256:36d8eb69d1208c6206281da5fdb2e96df5a7442fd6a8d23a79411338637eadca"
                    return real_hash(raw)

                def docker(fixed, args):
                    events.append(tuple(args[:2]))
                    if args[:2] == ["volume", "ls"]:
                        return data.get("Name", "")
                    if args[:2] == ["volume", "create"]:
                        self.assertFalse(data)
                        self.assertTrue(args[-1].startswith("rcat-anyflip-stage-scratch-diagnostic-"))
                        data.update(Name=args[-1], Labels={"rcat.stage.scratch": adapter.SCRATCH_LABEL,
                          "rcat.stage.rotation_inputs_sha256": adapter._digest(pair)}, Driver="local",
                          Scope="local", Options=None, CreatedAt="fixture")
                        return data["Name"]
                    if args[0] == "ps":
                        self.assertEqual(args[-1], "volume="+data["Name"])
                        return "in-use" if fault == "cleanup" else ""
                    self.assertEqual(args[-1], data["Name"])
                    if args[:2] == ["volume", "inspect"]:
                        return json.dumps([data])
                    if args[:2] == ["volume", "rm"]:
                        self.assertEqual(len(args), 3)
                        name = data["Name"]
                        data.clear()
                        return name
                    self.fail("external command not permitted")

                def observe(fixed, request, *, volume, recheck):
                    self.assertEqual(volume, data["Name"])
                    self.assertEqual(request["scratch_created_at"], data["CreatedAt"])
                    for i in range(3):
                        if i == 1 and fault == "authority":
                            check.return_value = {}
                        if i == 1 and fault == "epoch":
                            epoch.return_value = {}
                        recheck()
                        calls.append(i)

                stack.enter_context(patch.object(adapter, "LOCK_DIR", base))
                stack.enter_context(patch.object(adapter.os, "geteuid", return_value=0))
                mock("_rotation_lock", side_effect=lambda: ExitStack())
                mock("_helpers", return_value=HELPERS)
                mock("_terminal_facts_locked", return_value=(candidate, {"rotation_inputs": pair}, stopped, {}, "", 0, {}, None))
                mock("_failed_recovery_evidence", return_value=(candidate, original, pair, None, {}))
                mock("_recovery_machine", return_value="fixture")
                mock("bounded_recovery_paths", return_value=(grant, r3a, r3r, accepted))
                mock("_bounded_raw", side_effect=lambda p: p.read_bytes())
                mock("_bounded_hash", side_effect=hash_raw)
                mock("_verify_precheckpoint_workspace")
                mock("_recovery_history")
                mock("_accepted_baseline", return_value=(adapter.ANCHOR, adapter.ANCHOR_SLOT, adapter.BOUNDED_PREFIX))
                epoch = mock("_bounded_cold_snapshot", return_value=stopped)
                mock("_secure_new_scratch", side_effect=observe)
                cleanup_observations = []
                def identity(*args):
                    cleanup_observations.append(args)
                    if len(cleanup_observations) == 2:
                        if fault in ("nonempty", "mounted"):
                            raise adapter.RotationRefused("cleanup state differs")
                        if fault == "changed":
                            return ((99, 99), (99, 99))
                    return ((1, 2), (1, 3))
                mock("_diagnostic_scratch_identity", side_effect=identity)
                mock("_docker", side_effect=docker)
                executor = mock("_bounded_execute_locked", side_effect=AssertionError("must not execute"))
                check = Mock(return_value=scope)
                if fault == "tampered":
                    with self.assertRaises(adapter.RotationRefused):
                        adapter.bounded_secure_scratch_diagnostic(check_authority=check)
                    self.assertEqual(events, [])
                    continue
                result = adapter.bounded_secure_scratch_diagnostic(check_authority=check)
                expected = {"authority": "recheck_authority", "epoch": "recheck_stopped_epoch",
                            "cleanup": "diagnostic_cleanup", "nonempty": "diagnostic_cleanup",
                            "mounted": "diagnostic_cleanup", "changed": "diagnostic_cleanup"}.get(fault)
                self.assertEqual(result["status"], "REFUSED" if expected else "PASS")
                self.assertEqual(result["failure_guard"], expected)
                self.assertEqual(result["cleanup"], "HOLD_DO_NOT_REPEAT" if expected == "diagnostic_cleanup" else "REMOVED")
                if expected == "diagnostic_cleanup":
                    self.assertNotIn(("volume", "rm"), events)
                self.assertEqual(result["unexecuted_checks"], ["deployment_generation", "historical_grant_freshness"])
                self.assertFalse(result["deployment_executed"] or result["checkpoint_executed"])
                self.assertEqual({p: p.read_bytes() for p in retained}, retained)
                self.assertFalse(accepted.exists())
                executor.assert_not_called()
                if not fault:
                    self.assertEqual(calls, [0, 1, 2])
                before = events[:]
                with self.assertRaises(adapter.RotationRefused):
                    adapter.bounded_secure_scratch_diagnostic(check_authority=check)
                self.assertEqual(events, before)


    def test_readonly_cleanup_observation_refuses_nonempty_mount_and_replaced_inode(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)/"volume"
            data = parent/"_data"
            data.mkdir(parents=True)
            with patch.object(adapter, "_scratch_volume_path", return_value=data) as scan:
                with patch.object(adapter, "_no_mount_below"):
                    self.assertEqual(len(adapter._diagnostic_scratch_identity(FIXED, {}, "fixture")), 2)
                    (data/"unknown").touch()
                    with self.assertRaises(adapter.RotationRefused) as exc:
                        adapter._diagnostic_scratch_identity(FIXED, {}, "fixture")
                    self.assertEqual(exc.exception._scratch_guard_id, "not_empty")
                    (data/"unknown").unlink()
                with patch.object(adapter, "_no_mount_below", side_effect=adapter.RotationRefused("mount")):
                    with self.assertRaises(adapter.RotationRefused) as exc:
                        adapter._diagnostic_scratch_identity(FIXED, {}, "fixture")
                    self.assertEqual(exc.exception._scratch_guard_id, "parent_mount_topology")
                def replace_on_read(fixed, request, *, volume):
                    data.rename(parent/"held_old")
                    data.mkdir()
                    return data
                with patch.object(adapter, "_no_mount_below"):
                    n = 0
                    def scan_again(*a, **kw):
                        nonlocal n
                        n += 1
                        return data if n == 1 else replace_on_read(*a, **kw)
                    scan.side_effect = scan_again
                    with self.assertRaises(adapter.RotationRefused) as exc:
                        adapter._diagnostic_scratch_identity(FIXED, {}, "fixture")
                    self.assertEqual(exc.exception._scratch_guard_id, "unchanged_path")

if __name__ == "__main__":
    unittest.main()


class ExactHandoffComposeProfileTests(unittest.TestCase):
    def test_profile_is_only_exact_opt_in_and_no_default_edit(self):
        directory = SCRIPT.parent
        original = (directory/"compose.yaml").read_bytes()
        alternate = (directory/"compose.handoff.yaml").read_bytes()
        self.assertEqual("sha256:"+adapter.hashlib.sha256(original).hexdigest(),adapter.COMPOSE_DIGEST)
        self.assertEqual("sha256:"+adapter.hashlib.sha256(alternate).hexdigest(),adapter.HANDOFF_COMPOSE_DIGEST)
        self.assertEqual(alternate,original.replace(b"      ANYFLIP_AUTH_MODE: token\n",
            b"      ANYFLIP_AUTH_MODE: token\n      ANYFLIP_STAGE_HANDOFF: \"hda08-v1\"\n",1))
        with tempfile.TemporaryDirectory() as d, patch.object(adapter,"_protected_file"), \
                 patch.object(adapter,"COMPOSE_DIGEST",adapter.COMPOSE_DIGEST):
            path=Path(d)/"compose.yaml"
            fixed=types.SimpleNamespace(COMPOSE=path)
            path.write_bytes(original)
            with self.assertRaises(adapter.RotationRefused):
                adapter._bounded_enable_handoff_compose(fixed,digest=adapter.HANDOFF_COMPOSE_DIGEST)
            path.write_bytes(alternate)
            adapter._bounded_enable_handoff_compose(fixed,digest=adapter.HANDOFF_COMPOSE_DIGEST)
            self.assertEqual(adapter.COMPOSE_DIGEST,adapter.HANDOFF_COMPOSE_DIGEST)
