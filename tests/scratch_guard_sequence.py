"""Offline guard-transition fixture, not a replay or historical reproduction."""
import json, os, stat, tempfile, types
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "deploy/staging/anyflip-reusable-stage-adapter.py"
code = compile(SOURCE.read_bytes(), str(SOURCE), "exec")

def module():
    m = types.ModuleType("fixture_native")
    m.__file__ = str(SOURCE)
    exec(code, m.__dict__)
    return m

def run(case, *, expected_guard=None):
    with tempfile.TemporaryDirectory(prefix="anyflip-offline-") as d:
        d = Path(d)
        outer, child = module(), module()
        continuation = case == "fixed-continuation"
        verified = {"standing_sha256":"sha256:"+"1"*64,
                    "continuity_sha256":"sha256:"+"2"*64, "standing_expires":"2027-01-18T01:00:32Z"}
        fixed = types.SimpleNamespace(VOLUME="fixture-stopped-baseline")
        state = {"running": False, "vol": None, "inspect": 0, "filter": 0, "mountinfo": 0, "active": True}
        machine = "1"*32
        expiry = outer._bounded_utc("2026-12-19T04:10:50Z")
        candidate = {"source_commit":outer.RECOVERY_SOURCE, "image_id":outer.RECOVERY_IMAGE,
                     "stopped_epoch":{"fixture":"stopped"}, "execution_authorized":True,
                     "pins_digest":"sha256:"+"3"*64, "bundle_digest":"sha256:"+"4"*64, "archive_digest":"sha256:"+"5"*64}
        pair = {"from":outer.ANCHOR,"to":{"filename":"fixture.tar","source_commit":outer.RECOVERY_SOURCE,
                                        "archive_digest":"sha256:"+"5"*64}}
        if continuation:
            candidate["version"] = "v0.2.0-rc.119"
            pair = {"schema_version": 1, "kind": "rcat.anyflip.stage.rotation_inputs",
                    "application": outer.APP, "environment": "staging", **pair}
            pair["to"]["filename"] = "anyflip-web_v0.2.0-rc.119_linux_amd64.docker.tar"
            pair["to"]["image_id"] = candidate["image_id"]
        signed = {"rotation_inputs":pair,"rotation_inputs_sha256":outer._digest(pair),
                  "baseline_bundle_digest":"sha256:"+"6"*64, "publication_events":{"to":"fixture"}}
        prior = {"scratch_volume":"fixture-existing-recovery2"}
        stable = {"fixture":"stopped baseline volume"}
        hash1, hash2 = "sha256:"+"7"*64, "sha256:"+"8"*64
        base, newer = {"base_sha256":hash1}, {"r1_sha256":hash2}
        before = outer._bounded_utc("2026-12-19T07:05:00Z" if continuation else "2026-12-19T06:05:00Z")
        end = outer._bounded_utc("2026-12-19T06:33:37Z")
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):
                return (end if state["vol"] and case=="expire-after-create" else before).astimezone(tz)
        c0 = 1766124301
        c1 = c0 + 1
        ctime_cases = {"moby-ctime", "moby-timestamp-forged", "moby-drift-after-rebind"}
        def stamp(epoch):
            return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")
        def protected_stat(s, target):
            p = Path(target)
            if p == d or d in p.parents or p in d.parents and p != Path("/proc"):
                return types.SimpleNamespace(**{k: (0 if k in ("st_uid","st_gid") else
                    (c0 if stat.S_IMODE(s.st_mode) == 0o701 else c1) * 10**9
                        if k=="st_ctime_ns" and state["vol"] is not None and case in ctime_cases
                        and p == d/"volumes"/state["vol"] else
                    s.st_mode & ~0o022 if k=="st_mode" and p in d.parents else getattr(s,k))
                    for k in dir(s) if k.startswith("st_")})
            return s
        oldl, olds, oldf = Path.lstat, Path.stat, os.fstat
        def fstat(fd):
            return protected_stat(oldf(fd), os.readlink("/proc/self/fd/"+str(fd)))
        def docker(f, args, **_):
            if args == ["volume","ls","--format","{{.Name}}"]:
                return state["vol"] or ""
            if args[:2] == ["volume","create"]:
                name = args[-1]
                vd = d/"volumes"/name
                vd.mkdir(mode=0o755 if case=="parent-mode" else 0o700 if case=="stable-observed-mode" else 0o701)
                (vd/"_data").mkdir(mode=0o755)
                state["vol"] = name
                state["created"] = stamp(c0) if case in ctime_cases else "2026-12-19T06:05:01Z"
                state["postchmod_inspects"] = 0
                return name
            if args[:2] == ["volume","inspect"] and args[-1] == state["vol"]:
                name = state["vol"]
                state["inspect"] += 1
                bad_label = case == "label-drift" or (case == "label-transient" and state["active"] and state["inspect"] == 2)
                created = state["created"]
                if case in ctime_cases and stat.S_IMODE(oldl(d/"volumes"/name).st_mode) == 0o700:
                    state["postchmod_inspects"] += 1
                    created = stamp(c1 + int(case == "moby-timestamp-forged" or
                                  (case == "moby-drift-after-rebind" and state["postchmod_inspects"] > 1)))
                return json.dumps([{"Name":name,"Driver":"local","Options":{},"Scope":"local",
                  "CreatedAt":created, "Mountpoint":str(d/"volumes"/name/"_data"),
                  "Labels":{"rcat.stage.scratch":outer.SCRATCH_LABEL,
                  "rcat.stage.rotation_inputs_sha256":hash1 if bad_label else outer._digest(pair)}}])
            if args == ["info","--format","{{.DockerRootDir}}"]: return str(d)
            if args[:2] == ["ps","-aq"]:
                state["filter"] += 1
                if case == "container-transient" and state["active"] and state["filter"] == 1:
                    return "2"*64
                return ""
            raise AssertionError("unapproved fixture command " + repr(args))
        def copy_fixture(src,digest,limit,*,destination):
            destination.write_text("offline fixture: no OCI content")
        # These doubles are only at the irreversible external effects. Execute
        # the real transaction, write-once records and rechecks around them.
        effects = []
        receipt = {"data_sha256": hash1, "bytes": 3, "stopped_epoch": candidate["stopped_epoch"]}
        plan = {"fixture": "verified import plan"}

        def checked_effect(label, predecessor):
            assert effects == predecessor, effects
            effects.append(label)

        def produce(private, helpers, *, expected_stopped_epoch):
            assert expected_stopped_epoch == candidate["stopped_epoch"]
            assert oldl(d/"volumes"/state["vol"]).st_mode & 0o777 == 0o700
            intent = outer._read(private.SLOT/"checkpoint-intent.json")
            assert intent["scratch_volume"] == state["vol"]
            if case == "moby-ctime":
                assert intent["scratch_created_at"] == stamp(c1)
            if case == "stable-observed-mode":
                assert intent["scratch_created_at"] == state["created"]
            checked_effect("checkpoint", [])
            return receipt

        def verify(_):
            checked_effect("artifact_verify", ["checkpoint"])
            return {"fixture": "artifact verification"}

        def prepare(private, verifier):
            rec = outer._read(private.SLOT/"import-intent.json")
            assert rec["candidate_archive_digest"] == candidate["archive_digest"]
            assert rec["intent_sha256"] == outer._digest(outer._read(private.SLOT/"intent.json"))
            checked_effect("prepare", ["checkpoint", "artifact_verify"])
            return plan

        def load(private, helpers, digest):
            assert digest == outer._digest(plan)
            checked_effect("import", ["checkpoint", "artifact_verify", "prepare"])
            return {"host_image_import_verified": True}

        def start(fixed_arg, action, image):
            assert fixed_arg is fixed and action == "start" and image == pair["to"]
            checked_effect("start", ["checkpoint", "artifact_verify", "prepare", "import", "ready"])
            state["running"] = True

        def stage(fixed_arg, allowed):
            assert fixed_arg is fixed and allowed == [pair["to"]] and state["running"]
            checked_effect("runtime_identity", ["checkpoint", "artifact_verify", "prepare", "import", "ready", "start"])

        child._verify_local_artifacts = verify
        child._context = lambda _: ((pair), receipt)
        child._ready = lambda *_: checked_effect("ready", ["checkpoint", "artifact_verify", "prepare", "import"])
        child._compose = start
        child._stage = stage
        child._idle = lambda _: checked_effect("health_idle", ["checkpoint", "artifact_verify", "prepare", "import",
                                                             "ready", "start", "runtime_identity"])
        checkpoint = types.SimpleNamespace(_produce=produce)
        importer = types.SimpleNamespace(_file=copy_fixture,LIMIT=1,BUNDLE_LIMIT=1,_prepare=prepare,_load_prepared=load)
        def loader(_path,name):
            return {"bounded_rotation_generation":child,"bounded_checkpoint":checkpoint,
                    "bounded_import":importer}[name]
        for sub in ("volumes","locks","snapshots","baseline","custody"):
            (d/sub).mkdir(mode=0o700)
        (d/"baseline"/"inputs").mkdir(mode=0o700)
        (d/"custody"/("anyflip-"+candidate["pins_digest"][7:])).mkdir(mode=0o700)
        for m in (outer,child):
            m.BOUNDED_POLICY=d/"locks"/"policy"
            m.LOCK_DIR=d/"locks"
            m.SLOT=d/"baseline"
            m.RECOVERY=d/"snapshots"/"old"
            m.L3_ROOT=d/"custody"
            m._docker=docker
            m.datetime=Clock
        outer._load=loader
        outer._helpers=lambda:(fixed,None,None)
        outer._recovery_machine=lambda:machine
        accepted_baseline = outer._accepted_baseline
        if continuation:
            outer.ANCHOR_SLOT = outer.SLOT
        outer._accepted_baseline=lambda:(outer.ANCHOR,outer.ANCHOR_SLOT,outer.BOUNDED_PREFIX)
        def cold_snapshot(*_):
            if case == "stopped-drift" and state["active"] and state["vol"]:
                return {"fixture":"changed stopped volume"}
            return stable
        outer._bounded_cold_snapshot=cold_snapshot
        outer._failed_recovery_evidence=lambda:(candidate,{"fixture":"original"},pair,None,base.copy())
        outer._forward_history=lambda *_: ({"fixture":"r1"},newer.copy())
        old_ref={"authority":verified,"grant":{"data_sha256":hash1,"data_bytes":3}}
        outer._write_once(outer.forward_reissue_path(),old_ref)
        extra={"recovery2_reissue_sha256":outer._bounded_hash(outer.forward_reissue_path().read_bytes())}
        evidence={**base,**newer,**extra}
        outer._terminal_history=lambda *_:(prior,extra.copy(),expiry)
        outer._terminal_facts_locked=lambda _:(candidate,signed,stable,evidence,hash1,3,prior,expiry)
        grant_path, attempt_path, result_path, accepted = outer.bounded_recovery_paths(forward=outer.TERMINAL_RECOVERY)
        body={"kind":outer.FORWARD_RECOVERY_KIND,"target":"rcat-anyflip-stage","enabled":True,"revoked":False,
              "execution_authorized":True,"machine_id":machine,"baseline":outer.ANCHOR["source_commit"],
              "source":outer.RECOVERY_SOURCE,"stopped_epoch":candidate["stopped_epoch"],
              "maintenance":outer.MAINTENANCE,"prior_work_acknowledgement":outer.PRESERVATION_ACK,
              **evidence,"issued_at":"2026-12-19T06:03:37Z","expires_at":"2026-12-19T06:33:37Z",
              "data_sha256":hash1,"data_bytes":3}
        outer._write_once(grant_path,{"kind":outer.TERMINAL_RECOVERY_KIND,"authority":verified,"grant":body})
        old_records = None
        if continuation:
            with patch.object(Path,"lstat",lambda x:protected_stat(oldl(x),x)), patch.object(os,"fstat",fstat):
                prior_binding = outer._terminal_grant(grant_path.read_bytes(),candidate,evidence,machine,prior,expiry,None)
            r3 = outer._recovery_suffix(True, outer.TERMINAL_RECOVERY)
            name = outer.BOUNDED_PREFIX+"-"+candidate["source_commit"]
            original = {"slot":str(outer.SLOT.parent/name),"recovery":str(outer.RECOVERY.parent/name),
                        "scratch_volume":"rcat-anyflip-stage-bounded-"+candidate["source_commit"],
                        "reservation":str(outer.BOUNDED_POLICY.with_name(outer.BOUNDED_PREFIX+".native-attempt.json")),
                        "rotation_inputs_sha256":outer._digest(pair),"stopped_epoch":candidate["stopped_epoch"],
                        "provisioned":False,"checkpoint_executed":False,"staging_execution_enabled":False}
            outer._failed_recovery_evidence=lambda:(candidate,original,pair,None,base.copy())
            outer._verify_precheckpoint_workspace=lambda *a: None
            prior_attempt = {"kind":"rcat.anyflip.stage.bounded-native-attempt.v1","candidate":candidate,
                             "rotation_inputs_sha256":outer._digest(pair),
                             "generation":{**original,**{k:original[k]+r3 for k in ("slot","recovery","scratch_volume")},
                                           "reservation":str(attempt_path)},
                             "prior_idle_verified":False,"prior_in_memory_work":"unknown","recovery":prior_binding}
            prior_result = {"kind":"rcat.anyflip.stage.bounded-native-result.v1",
                            "reservation_sha256":outer._digest(prior_attempt),"source_commit":candidate["source_commit"],
                            "image_id":candidate["image_id"],"prior_idle_verified":False,"prior_in_memory_work":"unknown",
                            "independent_runtime_verification":False,"production_execution_enabled":False,
                            "recovery":prior_binding,"status":"failed_operator_recovery_required",
                            "running_identity_verified":False,"health_verified":False,"failure_phase":"secure_scratch",
                            "failure_class":"policy_refused"}
            outer._write_once(attempt_path,prior_attempt)
            outer._write_once(result_path,prior_result)
            gr, ar, rr = (outer._bounded_hash(p.read_bytes()) for p in (grant_path,attempt_path,result_path))
            outer.RC119_R3_GRANT=gr
            ap,rp=(outer.LOCK_DIR/(outer.BOUNDED_PREFIX+"-secure-scratch-diagnostic"+s)
                   for s in (".attempt.json", ".result.json"))
            diag={"kind":"rcat.anyflip.stage.secure-scratch-diagnostic-attempt.v1",
                  "source_commit":candidate["source_commit"],"image_id":candidate["image_id"],"machine":machine,
                  "standing":verified,"prior_grant":gr,"prior_attempt":ar,"prior_result":rr,
                  "prior_history":outer._digest(evidence),"rotation_inputs_sha256":outer._digest(pair),
                  "scratch":"rcat-anyflip-stage-scratch-diagnostic-"+ar[7:]}
            outer.RC119_DIAGNOSTIC_ATTEMPT=outer._digest(diag)
            outer._write_once(ap,diag)
            outer._write_once(rp,{"kind":"rcat.anyflip.stage.secure-scratch-diagnostic-result.v1",
                  "diagnostic_attempt_sha256":outer.RC119_DIAGNOSTIC_ATTEMPT,"source_commit":candidate["source_commit"],
                  "status":"REFUSED","failure_guard":"volume_created_at","cleanup":"HOLD_DO_NOT_REPEAT",
                  "unexecuted_checks":["deployment_generation","historical_grant_freshness"],
                  "checkpoint_executed":False,"deployment_executed":False,
                  "production_execution_enabled":False,"attributes_historical_failure":False})
            old_records = {p:p.read_bytes() for p in (grant_path,attempt_path,result_path,ap,rp)}
            grant_path,attempt_path,result_path,accepted=outer.bounded_recovery_paths(forward=outer.RC119_CONTINUATION)
            continuation_grant = {"kind":outer.RC119_CONTINUATION_KIND,"authority":verified,
                "grant":{**body,"issued_at":"2026-12-19T07:00:00Z","expires_at":"2026-12-19T07:30:00Z",
                         "recovery3_grant_sha256":gr,"recovery3_attempt_sha256":ar,"recovery3_result_sha256":rr,
                         "diagnostic_attempt_sha256":outer._bounded_hash(ap.read_bytes()),
                         "diagnostic_result_sha256":outer._bounded_hash(rp.read_bytes())}}
        def authority():
            return None if case=="authority-drift" and state["vol"] else verified
        original_read_text = Path.read_text
        def read_mountinfo(path, *args, **kwargs):
            # Isolated substitute only for mountinfo during this fixture.
            if path == Path("/proc/self/mountinfo"):
                state["mountinfo"] += 1
                if case == "mount-transient" and state["active"] and state["mountinfo"] == 1:
                    where = d/"volumes"/state["vol"]/"_data"
                    return "10 1 0:1 / " + str(where) + " rw - tmpfs tmpfs rw\n"
                return "1 0 0:1 / / rw - tmpfs tmpfs rw\n"
            return original_read_text(path,*args,**kwargs)
        with patch.object(Path,"read_text",read_mountinfo), patch.object(Path,"lstat",lambda x:protected_stat(oldl(x),x)), \
             patch.object(Path,"stat",lambda x,**kw:protected_stat(olds(x,**kw),x)), \
             patch.object(os,"fstat",fstat):
            execute = outer.bounded_continue_rc119 if continuation else outer.bounded_terminal_recover
            if continuation:
                try: execute(check_authority=authority)
                except (FileNotFoundError, outer.RotationRefused): pass
                else: raise AssertionError("continuation started without its own grant")
                assert not attempt_path.exists() and not state["vol"]
                outer._write_once(grant_path,continuation_grant)
                real_raw = outer._bounded_raw
                def forged_result(path, **kw):
                    raw = real_raw(path, **kw)
                    if path == rp:
                        changed = outer._bounded_json(raw)
                        changed["failure_guard"] = "unreviewed"
                        return json.dumps(changed).encode("ascii")
                    return raw
                with patch.object(outer, "_bounded_raw", side_effect=forged_result):
                    try: execute(check_authority=authority)
                    except outer.RotationRefused: pass
                    else: raise AssertionError("continuation accepted wrong spent diagnostic")
                assert not attempt_path.exists() and not state["vol"]
                def bad_r3_or_expired(path, **kw):
                    raw = real_raw(path, **kw)
                    if path == which:
                        value = outer._bounded_json(raw)
                        value["grant"]["expires_at"] = "2026-12-19T07:02:00Z"
                        return json.dumps(value).encode("ascii")
                    return raw
                for which in (next(iter(old_records)), grant_path):
                    with patch.object(outer, "_bounded_raw", side_effect=bad_r3_or_expired):
                        try: execute(check_authority=authority)
                        except outer.RotationRefused: pass
                        else: raise AssertionError("continuation accepted changed R3 or expired current Grant")
                    assert not attempt_path.exists() and not state["vol"]
            try:
                ret = execute(check_authority=authority)
            except outer.RotationRefused:
                assert expected_guard is not None and attempt_path.exists() and result_path.exists()
                a=json.loads(attempt_path.read_text()); out=json.loads(result_path.read_text())
                assert state["vol"] and not (Path(a["generation"]["slot"])/"checkpoint-intent.json").exists()
                assert out["failure_class"]=="policy_refused" and out["failure_phase"]=="secure_scratch", out
                assert out.get("failure_guard") == expected_guard, out
                assert out["reservation_sha256"]==outer._digest(a) and not accepted.exists()
                assert not effects and not state["running"]
                if case in {"label-transient", "container-transient", "mount-transient"}:
                    state["active"] = False
                    now = json.loads(docker(fixed, ["volume","inspect",state["vol"]]))[0]
                    request = {"scratch_created_at":now["CreatedAt"], "rotation_inputs_sha256":outer._digest(pair)}
                    assert child._scratch_volume_path(fixed,request).is_dir()
            else:
                assert expected_guard is None and ret["status"] == "stage_rotation_passed"
                assert ret["running_identity_verified"] and ret["health_verified"]
                assert ret["production_execution_enabled"] is False
                assert "failure_guard" not in ret and ret["independent_runtime_verification"] is False
                assert ret["checkpoint_receipt_sha256"] == outer._digest(receipt)
                assert attempt_path.exists() and result_path.exists() and not accepted.exists()
                assert outer._read(result_path) == ret and effects[-1] == "health_idle"
            before_retry = (attempt_path.read_bytes(),result_path.read_bytes(),tuple(effects))
            try: execute(check_authority=authority)
            except outer.RotationRefused: pass
            else: raise AssertionError("consumed native attempt replayed")
            assert before_retry == (attempt_path.read_bytes(),result_path.read_bytes(),tuple(effects))
            if continuation:
                assert {p:p.read_bytes() for p in old_records} == old_records
                assert ret["recovery"]["generation"] == outer.RC119_CONTINUATION
                # Model the independent caller's verified receipt, never a local health claim.
                receipt = dict(ret,independent_runtime_verification=True,stage_app_actor_id=354878936,
                               target="anyflip-downloader")
                outer._write_once(accepted,{"comment_id":1234,"receipt":receipt})
                entry,slot,prefix=accepted_baseline()
                assert entry==pair["to"] and slot==Path(outer._read(attempt_path)["generation"]["slot"])
                assert prefix=="anyflip-bounded-"+candidate["source_commit"]
