import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location("guard",Path(__file__).resolve().parents[1]/"scripts/anyflip-pilot-publisher.py")
guard=importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class PilotTokenTests(unittest.TestCase):
    def test_exact_radius(self):
        guard.delta(b":root {\n  --radius: 0.875rem;\n}\n",b":root {\n  --radius: 0.9rem;\n}\n")

    def test_format_only_refused(self):
        with self.assertRaises(ValueError):
            guard.delta(b"  --radius: 0.9rem;\n",b"  --radius: 0.90rem;\n")

    def test_other_changes_refused(self):
        old=b":root {\n  --radius: 0.875rem;\n}\n"
        for new in (old,b":root {\n  --radius: 0.1rem;\n}\n",
                    b":root {\n  --radius: 0.9rem;\n  color: red;\n}\n",
                    b":root {\n  --radius: 0.9rem;\n} evil\n"):
            with self.subTest(new=new),self.assertRaises(ValueError):
                guard.delta(old,new)


class ReviewedColorTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        self.base, self.source = "a"*40, "b"*40
        self.now = datetime(2026, 12, 10, 4, tzinfo=timezone.utc)
        self.env = dict(PILOT_BASE=self.base, GITHUB_SHA=self.source,
                        PILOT_REVIEWED_SOURCE=self.source,
                        PILOT_ISSUED_AT="2026-12-10T00:00:00Z",
                        PILOT_EXPIRES_AT="2026-12-11T00:00:00Z",
                        CANDIDATE_VERSION="v0.2.0-rc.118",
                        GITHUB_EVENT_NAME="push", GITHUB_REF="refs/heads/main",
                        GITHUB_ACTOR="yiwssx", GITHUB_ACTOR_ID="48784420",
                        GITHUB_TRIGGERING_ACTOR="yiwssx", GITHUB_RUN_ATTEMPT="1")
        self.event = dict(before=self.base, after=self.source, ref="refs/heads/main",
                          forced=False, deleted=False, repository={"id":1426390606},
                          sender={"id":48784420})
        self.old = b"reviewed old bytes\n"
        self.new = b"reviewed new bytes\n"
        self.ids = guard.REVIEWED_BLOBS
        changed = b":100644 100644 " + b" ".join(self.ids) + b" M\0"
        self.calls = {
            ("rev-parse","HEAD"): self.source.encode(),
            ("rev-list","--parents","-n","1",self.base):
                (self.base + " " + guard.REVIEWED_BASE).encode(),
            ("rev-list","--parents","-n","1",self.source):
                (self.source + " " + self.base).encode(),
            ("status","--porcelain"): b"",
            self.diff(self.base,self.source): changed + guard.PATH + b"\0",
            self.diff(guard.REVIEWED_BASE,self.base):
                b"".join(changed + path + b"\0" for path in sorted(guard.GUARD_PATHS)),
            ("cat-file","blob",self.ids[0].decode()): self.old,
            ("cat-file","blob",self.ids[1].decode()): self.new,
        }

    @staticmethod
    def diff(a,b):
        return ("diff-tree","--no-commit-id","--raw","-r","-z","--no-renames",
                "--no-abbrev",a,b,"--")

    def call(self, env=None, event=None, api=None):
        from hashlib import sha256
        from unittest.mock import patch
        pins = tuple(sha256(x).hexdigest() for x in (self.old,self.new))
        with patch.object(guard,"REVIEWED_SHA256",pins):
            return guard.validate(env or self.env,event or self.event,lambda *args:self.calls[args],self.now,api)

    def test_exact_enrolled_commit_with_exact_paths_passes(self):
        self.call()

    def test_owner_event_window_and_exact_source_retained(self):
        for fields in (
            {"PILOT_REVIEWED_SOURCE": "c"*40}, {"PILOT_REVIEWED_SOURCE": ""},
            {"PILOT_EXPIRES_AT": "2026-12-10T01:00:00Z"},
            {"GITHUB_RUN_ATTEMPT": "2"}, {"GITHUB_ACTOR_ID": "00000000"},
            {"GITHUB_TRIGGERING_ACTOR": "other"}, {"GITHUB_REF":"refs/heads/not-main"},
            {"CANDIDATE_VERSION":"v0.2.0-rc.117"},
        ):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                self.call(env=dict(self.env,**fields))
        for fields in ({"forced":True}, {"deleted":True}, {"sender":{"id":1}}):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                self.call(event=dict(self.event,**fields))

    def test_extra_prep_paths_veto(self):
        k = self.diff(guard.REVIEWED_BASE,self.base)
        self.calls[k] += self.calls[self.diff(self.base,self.source)]
        with self.assertRaises(ValueError):
            self.call()

    def test_extra_candidate_paths_veto(self):
        k = self.diff(self.base,self.source)
        self.calls[k] += self.calls[k].replace(guard.PATH,b"README.md")
        with self.assertRaises(ValueError):
            self.call()

    def test_git_mode_or_drift_veto(self):
        k = self.diff(self.base,self.source)
        self.calls[k] = self.calls[k].replace(b":100644 100644",b":100644 120000")
        with self.assertRaises(ValueError):
            self.call()

    def test_bytes_not_merely_git_metadata(self):
        self.calls[("cat-file","blob",self.ids[1].decode())] += b"x"
        with self.assertRaises(ValueError):
            self.call()

    def test_exact_squash_checks_github_merge_and_tree_without_pid_or_token(self):
        head, tree = "d"*40, "e"*40
        env = dict(self.env, PILOT_REVIEWED_SOURCE="", PILOT_REVIEWED_PR_HEAD=head,
                   PILOT_REVIEWED_PR_TREE=tree)
        self.calls["rev-parse", self.source + "^{tree}"] = tree.encode()
        repo = {"id":guard.REPOSITORY_ID,"full_name":guard.REPOSITORY,"private":False}
        pr = dict(number=153, state="closed", merged=True, draft=False,
                  merge_commit_sha=self.source, merged_by={"id":guard.OWNER_ID},
                  merged_at="2026-12-10T03:59:00Z",
                  head={"sha":head,"repo":repo}, base={"ref":"main","repo":repo})
        rows = {"/pulls/153":pr, "/git/ref/heads/main":{"object":{"sha":self.source}},
                "/git/commits/"+head:{"sha":head,"tree":{"sha":tree}}}
        self.assertNotEqual(head, self.source)
        self.assertEqual(self.call(env=env, api=rows.__getitem__), "merged-pr")
        for changes in (
            {"PILOT_REVIEWED_PR_HEAD":""}, {"PILOT_REVIEWED_PR_TREE":""},
            {"PILOT_REVIEWED_SOURCE":self.source},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.call(env=dict(env, **changes), api=rows.__getitem__)
        for changes in (
            {"number":154}, {"merged":False}, {"draft":True}, {"merged_by":{"id":1}},
            {"merge_commit_sha":head}, {"merged_at":"2026-12-09T00:00:00Z"},
            {"head":dict(pr["head"], sha=self.source)}, {"base":dict(pr["base"], ref="other")},
            {"head":dict(pr["head"], repo=dict(repo,id=1))},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.call(env=env, api=dict(rows, **{"/pulls/153":dict(pr, **changes)}).__getitem__)
        for path, row in (
            ("/git/ref/heads/main",{"object":{"sha":head}}),
            ("/git/commits/"+head,{"sha":head,"tree":{"sha":head}}),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.call(env=env, api=dict(rows, **{path:row}).__getitem__)
        self.calls["rev-parse", self.source + "^{tree}"] = head.encode()
        with self.assertRaises(ValueError):
            self.call(env=env, api=rows.__getitem__)

    def test_required_ci_binds_exact_source_and_both_jobs(self):
        row = dict(head_sha=self.source, head_branch="main", event="push",
                   workflow_id=guard.CI_ID, id=1, run_attempt=1,
                   repository={"id":guard.REPOSITORY_ID},
                   head_repository={"id":guard.REPOSITORY_ID},
                   status="completed", conclusion="success")
        jobs = [dict(name=n, head_sha=self.source, run_id=1,
                     status="completed",conclusion="success") for n in sorted(guard.CI_JOBS)]
        def api(rows, checks):
            return lambda path: (dict(total_count=len(rows),workflow_runs=rows)
                                  if "/workflows/" in path
                                  else dict(total_count=len(checks),jobs=checks))
        self.assertTrue(guard.required_push_ci(self.source, api([row],jobs)))
        self.assertFalse(guard.required_push_ci(self.source, api([],jobs)))
        self.assertFalse(guard.required_push_ci(self.source, api([dict(row,status="in_progress")],jobs)))
        for runs, checks in (
            ([dict(row,run_attempt=2)],jobs), ([dict(row,head_sha=self.base)],jobs),
            ([dict(row,conclusion="failure")],jobs), ([row,row],jobs),
            ([row],jobs[:1]), ([row],[dict(jobs[0],head_sha=self.base),jobs[1]]),
            ([row],[dict(jobs[0],conclusion="skipped"),jobs[1]]),
        ):
            with self.subTest(runs=runs,checks=checks), self.assertRaises(ValueError):
                guard.required_push_ci(self.source, api(runs,checks))


class ReviewedMainTests(unittest.TestCase):
    def test_two_releases_bind_history_and_owner_merge(self):
        from datetime import datetime, timezone
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        anchor, prior, source, head, tree = (x*40 for x in "12345")
        history = f"{prior} {anchor}\n{source} {prior}\n".encode()
        rows = b":100644 100644 "+b"6"*40+b" "+b"7"*40+b" M\0"+guard.PATH+b"\0"
        repo = dict(id=guard.REPOSITORY_ID, full_name=guard.REPOSITORY, private=False)
        pr = dict(number=71, state="closed", merged=True, draft=False,
                  merged_at="2026-12-01T03:00:00Z", merged_by={"id":48784420},
                  head=dict(sha=head,repo=repo), base=dict(ref="main",repo=repo),
                  merge_commit_sha=source)
        earlier = dict(pr,number=70,merge_commit_sha=prior,head=dict(sha="8"*40,repo=repo))
        api = {"/commits/"+prior+"/pulls?per_page=100":[earlier], "/pulls/70":earlier,
               "/git/commits/"+"8"*40:dict(sha="8"*40,tree=dict(sha=tree)),
               "/commits/"+source+"/pulls?per_page=100":[pr], "/pulls/71":pr,
               "/git/commits/"+head:dict(sha=head,tree=dict(sha=tree)),
               "/git/ref/heads/main":dict(object=dict(sha=source))}
        def check(chain=history, change=rows):
            def git(*args):
                if args[0]=="rev-list":
                    return chain
                if args[0]=="rev-parse":
                    return tree.encode()
                if args[0]=="cat-file":
                    return b"  --radius: 0.75rem;\n" if args[-1]=="6"*40 else b"  --radius: 0.8rem;\n"
                return change
            return guard.reviewed_main(anchor,prior,source,start,now,git,api.__getitem__)
        self.assertEqual(check(),2)
        for bad in (dict(chain=history.splitlines()[1]),dict(change=rows+rows),
                    dict(chain=history.replace(anchor.encode(),head.encode()))):
            with self.assertRaises(ValueError):
                check(**bad)
        earlier["merged_by"]={"id":1}
        with self.assertRaises(ValueError):
            check()
        earlier["merged_by"]=pr["merged_by"]
        pr["merged_by"]={"id":1}
        with self.assertRaises(ValueError):
            check()


class ReviewedProductTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        from subprocess import run
        from tempfile import TemporaryDirectory

        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)

        def git(*args):
            return run(("git", "--no-replace-objects", *args), cwd=self.root,
                       check=True, capture_output=True, timeout=20).stdout

        self.git = git
        git("init", "--initial-branch=main")
        git("config", "user.email", "stage-test@example.invalid")
        git("config", "user.name", "stage regression")
        self.write("pdf_output.go", "before")
        self.write("frontend/src/App.svelte", "<p>Before</p>")
        self.write("frontend/src/app.css", ":root { color: black; }")
        self.anchor = self.commit("accepted setup")
        self.write("frontend/src/App.svelte", "<p>After</p>")
        self.write("frontend/src/JobProgress.svelte", "<progress value={0} />")
        (self.root / "frontend/src/app.css").unlink()
        self.first = self.commit("frontend update")
        self.write("pdf_output.go", "after")
        self.source = self.commit("PDF formatting update")
        self.now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        self.repo = dict(id=guard.REPOSITORY_ID, full_name=guard.REPOSITORY, private=False)

    def write(self, name, contents):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)

    def commit(self, name):
        self.git("add", "--all")
        self.git("commit", "-m", name)
        return self.git("rev-parse", "HEAD").strip().decode()

    def fixture(self, mode="reviewed-product:", *, owner=guard.OWNER_ID, tree_override=None,
              **changes):
        env = dict(PILOT_BASE=mode+self.anchor, GITHUB_SHA=self.source,
                   PILOT_ISSUED_AT="2026-12-01T00:00:00Z",
                   PILOT_EXPIRES_AT="2026-12-03T00:00:00Z",
                   CANDIDATE_VERSION="v0.2.0-rc.120", GITHUB_EVENT_NAME="push",
                   GITHUB_REF="refs/heads/main", GITHUB_ACTOR="yiwssx",
                   GITHUB_ACTOR_ID=str(guard.OWNER_ID), GITHUB_TRIGGERING_ACTOR="yiwssx",
                   GITHUB_RUN_ATTEMPT="1")
        env.update(changes)
        base = self.git("rev-parse", self.source+"^").strip().decode()
        event = dict(before=base, after=self.source, ref="refs/heads/main", forced=False,
                     deleted=False, repository=self.repo, sender={"id": guard.OWNER_ID})
        rows = {"/git/ref/heads/main": {"object": {"sha": self.source}}}
        for number, raw in enumerate(self.git("rev-list", self.anchor+".."+self.source).splitlines(), 1):
            source = raw.decode()
            head = f"{number:040x}"
            merged = dict(number=number, state="closed", merged=True, draft=False,
                          merged_at="2026-12-01T03:00:00Z", merged_by={"id": owner},
                          head=dict(sha=head, repo=self.repo),
                          base=dict(ref="main", repo=self.repo), merge_commit_sha=source)
            rows["/commits/"+source+"/pulls?per_page=100"] = [merged]
            rows["/pulls/"+str(number)] = merged
            rows["/git/commits/"+head] = {
                "sha": head, "tree": {"sha": tree_override or self.git("rev-parse", source+"^{tree}").strip().decode()},
            }
        return env, event, rows

    def check(self, **kwargs):
        env, event, rows = self.fixture(**kwargs)
        return guard.validate(env, event, self.git, self.now, rows.__getitem__)

    def test_real_git_two_edges_and_exact_rc_sequence(self):
        self.assertEqual(self.check(), "v0.2.0-rc.121")
        self.git("reset", "--hard", self.first)
        self.source = self.first
        self.assertEqual(self.check(), "v0.2.0-rc.120")

    def test_real_git_legacy_pilot_cannot_use_product_scope(self):
        with self.assertRaises(ValueError):
            self.check(mode="reviewed-main:")

    def test_real_git_owner_tree_replay_and_window_required(self):
        for changes in (dict(owner=1), dict(tree_override="e"*40),
                        dict(GITHUB_RUN_ATTEMPT="2"), dict(PILOT_REVIEWED_PR_HEAD="d"*40),
                        dict(PILOT_EXPIRES_AT="2026-12-01T05:59:00Z")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(**changes)

    def test_real_git_protected_mixed_change_refused(self):
        base = self.source
        for path in (".github/workflows/release.yml", "deploy/staging/compose.yaml",
                     "frontend/package-lock.json", "frontend/src/lib/admin/client.ts",
                     "frontend/src/lib/AuthPage.svelte", "frontend/src/.secret.css",
                     "frontend/src/token.pem", "network_policy.go", "web_google.go",
                     "go.mod", "Dockerfile.svelte", "README.md"):
            self.git("reset", "--hard", base)
            self.write("web/readability.css", "p { line-height: 1.8; }")
            self.write(path, "protected content")
            self.source = self.commit("mixed change")
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.check()

    def test_real_git_symlink_and_executable_refused(self):
        base = self.source
        app = self.root / "frontend/src/App.svelte"
        app.unlink()
        app.symlink_to("/some/other/file")
        self.source = self.commit("symlink")
        with self.assertRaises(ValueError):
            self.check()
        self.git("reset", "--hard", base)
        app.chmod(0o755)
        self.source = self.commit("executable")
        with self.assertRaises(ValueError):
            self.check()

    def test_modes_cannot_be_armed_by_this_publisher_patch(self):
        # The source-only publisher patch must not itself make a product release.
        self.write(".github/workflows/release.yml", "control-only change")
        self.write("scripts/anyflip-pilot-publisher.py", "control-only change")
        self.source = self.commit("control-only")
        with self.assertRaises(ValueError):
            self.check()

    def test_actual_publisher_cli_with_exact_ci(self):
        import io
        import json
        import os
        import runpy
        from datetime import timedelta
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        env, event, rows = self.fixture()
        actual_now = guard.datetime.now(guard.timezone.utc)
        start = actual_now - timedelta(minutes=2)
        end = actual_now + timedelta(minutes=2)
        timestamp = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        env.update(PILOT_ISSUED_AT=timestamp(start), PILOT_EXPIRES_AT=timestamp(end))
        for row in rows.values():
            if isinstance(row, dict) and "merged_at" in row:
                row["merged_at"] = timestamp(start + timedelta(minutes=1))
        query = ("/actions/workflows/" + str(guard.CI_ID) + "/runs?head_sha=" + self.source
                 + "&branch=main&event=push&per_page=5")
        jobs = "/actions/runs/11/jobs?filter=latest&per_page=30"
        rows[query] = dict(total_count=1, workflow_runs=[
            dict(head_sha=self.source, head_branch="main", event="push", workflow_id=guard.CI_ID,
                 id=11, run_attempt=1, repository=self.repo, head_repository=self.repo,
                 status="completed", conclusion="success"),
        ])
        rows[jobs] = dict(total_count=2, jobs=[
            dict(name=name, head_sha=self.source, run_id=11, status="completed", conclusion="success")
            for name in sorted(guard.CI_JOBS)
        ])
        calls = []

        class FixtureOpener:
            def open(opener, request, *, timeout):
                prefix = "https://api.github.com/repos/" + guard.REPOSITORY
                self.assertTrue(request.full_url.startswith(prefix))
                self.assertEqual(request.get_header("Authorization"), "Bearer fixture-read-token")
                path = request.full_url[len(prefix):]
                calls.append(path)
                return io.BytesIO(json.dumps(rows[path]).encode("ascii"))

        with TemporaryDirectory() as temp:
            event_file = Path(temp)/"event.json"
            output_file = Path(temp)/"output"
            event_file.write_text(json.dumps(event))
            env.update(GITHUB_EVENT_PATH=str(event_file), GITHUB_OUTPUT=str(output_file),
                       RCAT_PUBLISHER_READ_TOKEN="fixture-read-token")
            cwd = Path.cwd()
            try:
                os.chdir(self.root)
                with patch.dict(os.environ, env, clear=False), patch("urllib.request.build_opener", return_value=FixtureOpener()):
                    runpy.run_path(guard.__file__, run_name="__main__")
                    self.assertEqual(output_file.read_text(), "version=v0.2.0-rc.121\n")
                    self.assertEqual(calls.count(query), 1)
                    self.assertEqual(calls.count(jobs), 1)
                    # The CLI revalidates owner/tree/history after CI.
                    self.assertEqual(calls.count("/pulls/1"), 2)
                    output_file.unlink()
                    rows[jobs]["jobs"][0]["conclusion"] = "failure"
                    with self.assertRaises(ValueError):
                        runpy.run_path(guard.__file__, run_name="__main__")
                    self.assertFalse(output_file.exists())
            finally:
                os.chdir(cwd)


class ReviewedWebEdgeTests(unittest.TestCase):
    def setUp(self):
        self.rows = []
        for path, (old, new) in guard.REVIEWED_WEB_EDGE.items():
            self.rows += [f":100644 100644 {old} {new} M".encode(), path.encode()]
        self.rows += [b""]

    def test_exact_reviewed_web_bytes(self):
        self.assertEqual(len(guard.REVIEWED_WEB_EDGE), 18)
        guard.reviewed_web_delta(self.rows)

    def test_missing_extra_or_privileged_edits_are_refused(self):
        extra = [b":100644 100644 " + b"a"*40 + b" " + b"b"*40 + b" M",
                 b"deploy/staging/anyflip-reusable-stage-adapter.py"]
        changed = self.rows.copy()
        changed[0] = changed[0][:-42] + b"a"*40 + b" M"
        symlink = self.rows.copy()
        symlink[0] = symlink[0].replace(b" 100644 ", b" 120000 ")
        for rows in [self.rows[2:], self.rows[:-1] + extra + [b""], changed, symlink,
                     self.rows[:-1] + self.rows[:2] + [b""]]:
            with self.subTest(rows=rows[:2]), self.assertRaises(ValueError):
                guard.reviewed_web_delta(rows)


class ReviewedWebPublisherSequenceTests(ReviewedProductTests):
    """Use actual Git ancestry/modes/trees, with a disposable GitHub review fixture."""

    def test_exact_bootstrap_then_only_presentation_successor(self):
        from unittest.mock import patch
        self.git("reset", "--hard", self.anchor)
        base = self.anchor
        paths = ("frontend/src/App.svelte", "web/app.js")
        self.write(paths[1], "before")
        for path in guard.REVIEWED_WEB_BRIDGE_EDITS:
            self.write(path.decode(), "previous tooling")
        base = self.commit("review base")
        for path in guard.REVIEWED_WEB_BRIDGE_EDITS:
            self.write(path.decode(), "exact guarded bridge update")
        self.anchor = self.commit("tooling bridge")
        self.write(paths[0], "<p>Approved</p>")
        self.write(paths[1], "approved exact UX edit")
        self.source = self.commit("verified Web PR")
        exact = {p: tuple(self.git("rev-parse", commit+":"+p).strip().decode()
                         for commit in (base, self.source)) for p in paths}
        bootstrap = self.source

        def verify(**kwargs):
            env, event, rows = self.fixture(**kwargs)
            key = "/commits/"+bootstrap+"/pulls?per_page=100"
            merged = rows[key][0]
            merged["number"] = guard.REVIEWED_WEB_PR
            rows["/pulls/"+str(guard.REVIEWED_WEB_PR)] = merged
            return guard.validate(env, event, self.git, self.now, rows.__getitem__)

        with patch.multiple(guard, REVIEWED_WEB_PARENT=base, REVIEWED_WEB_EDGE=exact):
            self.assertEqual(verify(), "v0.2.0-rc.120")
            self.write("frontend/src/app.css", ":root { color: green; }")
            self.source = self.commit("second reviewed presentation change")
            self.assertEqual(verify(), "v0.2.0-rc.121")
            with self.assertRaises(ValueError):
                verify(owner=7)
            self.write(paths[1], "different unchecked executable edit")
            self.source = self.commit("outside reviewed successor scope")
            with self.assertRaises(ValueError):
                verify()


class PublicationRepairTests(unittest.TestCase):
    def setUp(self):
        self.failed = guard.PUBLICATION_FAILED_SOURCE
        self.base = guard.PUBLICATION_FAILED_BASE
        self.run_path = "/actions/runs/" + str(guard.PUBLICATION_FAILED_RUN)
        def header(old, new):
            return f":100644 100644 {old} {new} M".encode()
        self.css = [header(*guard.PUBLICATION_FAILED_CSS), guard.PATH, b""]
        self.edits = [row for path, old in guard.PUBLICATION_REPAIR_OLD.items()
                      for row in (header(old, "a"*40), path)] + [b""]
        self.calls = {
            ("rev-list", "--parents", "-n", "1", self.failed):
                f"{self.failed} {self.base}".encode(),
            ("rev-parse", self.failed+"^{tree}"): guard.PUBLICATION_FAILED_TREE.encode(),
            ("diff-tree", "--no-commit-id", "--raw", "-r", "-z", "--no-renames",
             "--no-abbrev", self.base, self.failed, "--"): bytes(1).join(self.css),
        }
        self.api = {
            self.run_path: dict(id=guard.PUBLICATION_FAILED_RUN, workflow_id=393061503,
                                head_sha=self.failed, head_branch="main", event="push", run_attempt=1,
                                status="completed", conclusion="failure", repository={"id":guard.REPOSITORY_ID},
                                head_repository={"id":guard.REPOSITORY_ID}),
            self.run_path+"/artifacts?per_page=20": dict(total_count=0, artifacts=[]),
        }

    def repair(self, edits=None):
        guard.publication_repair(lambda *cmd: self.calls[cmd], self.api.__getitem__,
                                 self.edits if edits is None else edits)

    def test_exact_failed_source_and_artifact_absence_pass(self):
        self.repair()

    def test_replayed_successful_or_published_run_refused(self):
        original = self.api[self.run_path]
        for fields in (dict(run_attempt=2), dict(conclusion="success"), dict(head_sha="f"*40)):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.api[self.run_path] = dict(original, **fields)
                self.repair()
        self.api[self.run_path] = original
        self.api[self.run_path+"/artifacts?per_page=20"] = dict(total_count=1, artifacts=[{}])
        with self.assertRaises(ValueError):
            self.repair()

    def test_nonexact_tooling_edits_and_failed_delta_refused(self):
        with self.assertRaises(ValueError):
            self.repair(self.edits[:-2] + [b"README.md", b""])
        with self.assertRaises(ValueError):
            self.repair(self.edits[:-3] + [b""])
        key = ("rev-parse", self.failed+"^{tree}")
        self.calls[key] = b"f"*40
        with self.assertRaises(ValueError):
            self.repair()

    def test_repair_counts_one_release_not_two(self):
        from unittest.mock import patch
        from datetime import datetime, timezone
        anchor, repaired, future = "1"*40, "2"*40, "3"*40
        bootstrap = self.base
        history = chr(10).encode().join(f"{child} {parent}".encode() for child, parent in
                                 ((bootstrap, anchor), (self.failed, bootstrap),
                                  (repaired, self.failed), (future, repaired)))
        def git(*cmd):
            if cmd[:3] == ("rev-list", "--reverse", "--parents"):
                return history if cmd[-1].endswith(future) else chr(10).encode().join(history.splitlines()[:3])
            if cmd[:4] == ("rev-list","--parents","-n","1"):
                return f"{anchor} {guard.REVIEWED_WEB_PARENT}".encode()
            if cmd[0] == "diff-tree":
                if cmd[-2] == future: return bytes(1).join(self.css)
                if cmd[-2] == self.failed and cmd[-3] == bootstrap: return bytes(1).join(self.css)
                return bytes(1).join(self.edits)
            if cmd[0] == "rev-parse":
                return b"4"*40
            raise AssertionError(cmd)
        def api(path):
            sha=path.split("/")[2]
            return [dict(number=guard.REVIEWED_WEB_PR if sha==bootstrap else 171,
                         head={"sha":"5"*40})]
        now=datetime(2026,12,22,tzinfo=timezone.utc)
        with (patch.object(guard,"reviewed_web_bridge"), patch.object(guard,"reviewed_web_delta"),
             patch.object(guard,"publication_repair") as repair, patch.object(guard,"reviewed_merge")):
            self.assertEqual(guard.reviewed_main(anchor,self.failed,repaired,now,now,git,api,product=True),2)
            self.assertEqual(guard.reviewed_main(anchor,repaired,future,now,now,git,api,product=True),3)
            self.assertEqual(repair.call_count,2)

    def test_metadata_token_required_without_request(self):
        import os
        from unittest.mock import patch
        with (patch.dict(os.environ, {"RCAT_PUBLISHER_READ_TOKEN":""}),
             patch("urllib.request.build_opener") as opener, self.assertRaises(ValueError)):
            guard.api_get("/pulls/1")
        opener.assert_not_called()


class ComponentScopeTests(unittest.TestCase):
    def row(self, path, status=b"M", *, mode=b"100644"):
        old, new, zero = b"a"*40, b"b"*40, b"0"*40
        if status == b"A":
            return [b":000000 "+mode+b" "+zero+b" "+new+b" A", path]
        if status == b"D":
            return [b":"+mode+b" 000000 "+old+b" "+zero+b" D", path]
        return [b":100644 "+mode+b" "+old+b" "+new+b" M", path]

    def test_component_families(self):
        rows = []
        for path, status in (
            (b"frontend/src/app.css", b"M"),
            (b"frontend/src/lib/components/ui/card/new-card.svelte", b"A"),
            (b"frontend/src/lib/components/ui/card/theme.ts", b"D"),
            (b"frontend/public/fonts/new.woff2", b"A"),
            (b"frontend/tests/feature-journey.mjs", b"A"),
            (b"pdf_output.go", b"M"),
            (b"pdf_exif_orientation_test.go", b"A"),
        ):
            rows += self.row(path,status)
        guard.component_delta(rows + [b""])

    def test_protected_boundary_mixed_edges_and_modes(self):
        safe = self.row(b"frontend/src/app.css")
        for path in (
            b"frontend/src/FunctionalApp.svelte", b"frontend/src/lib/jobs/workspace.svelte.ts",
            b"frontend/src/lib/api/client.ts", b"frontend/src/lib/components/AuthBox.svelte",
            b"frontend/src/lib/components/.evil.ts", b"frontend/src/lib/components/../entry.ts",
            b"frontend/public/worker.js", b"frontend/tests/token.mjs", b"frontend/package.json",
            b"frontend/package-lock.json", b"anyflip.go", b"new_feature.go",
            b"image_quality.go", b"new_feature_test.go", b"web/app.js", b"Dockerfile.svelte",
            b".github/workflows/release.yml", b"scripts/check-anyflip-release-handoff.py",
            b"deploy/staging/anyflip-reusable-stage-adapter.py",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                guard.component_delta(safe+self.row(path)+[b""])
        for rows in (
            safe+safe, self.row(b"pdf_output.go",b"A"),
            self.row(b"frontend/src/lib/components/X.svelte",mode=b"120000"),
            self.row(b"frontend/public/logo.svg",mode=b"100755"),
        ):
            with self.assertRaises(ValueError):
                guard.component_delta(rows+[b""])


class ComponentHistoryTests(ReviewedProductTests):
    def test_explicit_component_enrollment_and_actual_history(self):
        from unittest.mock import patch

        self.git("reset", "--hard", self.anchor)
        for path in guard.COMPONENTS_BRIDGE_OLD:
            self.write(path.decode(), "old reviewed tooling")
        initial = self.commit("accepted product source")
        old = {p:self.git("rev-parse", initial+":"+p.decode()).strip().decode()
               for p in guard.COMPONENTS_BRIDGE_OLD}
        for path in old:
            self.write(path.decode(), "new reviewed tooling")
        self.anchor = self.commit("reviewed component bridge")
        self.write("frontend/src/lib/components/ui/card/Card.svelte", "<p>Card</p>")
        self.source = self.commit("reviewed component")
        env,event,rows = self.fixture(mode="reviewed-components:")
        head = "9"*40
        bridge = dict(number=444,state="closed",merged=True,draft=False,
                      merged_at="2026-12-01T03:00:00Z",merged_by={"id":guard.OWNER_ID},
                      head=dict(sha=head,repo=self.repo),base=dict(ref="main",repo=self.repo),
                      merge_commit_sha=self.anchor)
        key = "/commits/"+self.anchor+"/pulls?per_page=100"
        rows[key] = [bridge]
        rows["/pulls/444"] = bridge
        rows["/git/commits/"+head] = {"sha":head,"tree":{"sha":self.git(
            "rev-parse", self.anchor+"^{tree}").strip().decode()}}
        with patch.multiple(guard,COMPONENTS_BASE=initial,COMPONENTS_BRIDGE_OLD=old):
            self.assertEqual(guard.validate(env,event,self.git,self.now,rows.__getitem__),
                             "v0.2.0-rc.120")
            for changes in (dict(PILOT_BASE="reviewed-components:"+initial),
                            dict(GITHUB_RUN_ATTEMPT="2"),
                            dict(PILOT_EXPIRES_AT="2026-12-01T01:00:00Z")):
                with self.assertRaises(ValueError):
                    guard.validate(dict(env,**changes),event,self.git,self.now,rows.__getitem__)
            bridge["merged_by"]={"id":1}
            with self.assertRaises(ValueError):
                guard.validate(env,event,self.git,self.now,rows.__getitem__)



class ExactDependency175PublicationTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        self.base = guard.DEPENDENCY_175_PARENT
        self.source, self.head, self.tree = "a"*40, "b"*40, "c"*40
        self.now = datetime(2027, 1, 1, 12, 30, tzinfo=timezone.utc)
        self.env = dict(PILOT_BASE=self.base, GITHUB_SHA=self.source,
                        PILOT_REVIEWED_SOURCE="", PILOT_REVIEWED_PR_HEAD=self.head,
                        PILOT_REVIEWED_PR_TREE=self.tree,
                        PILOT_ISSUED_AT="2027-01-01T12:00:00Z",
                        PILOT_EXPIRES_AT="2027-01-01T14:00:00Z",
                        CANDIDATE_VERSION=guard.DEPENDENCY_175_VERSION,
                        GITHUB_EVENT_NAME="push", GITHUB_REF="refs/heads/main",
                        GITHUB_ACTOR="yiwssx", GITHUB_ACTOR_ID="48784420",
                        GITHUB_TRIGGERING_ACTOR="yiwssx", GITHUB_RUN_ATTEMPT="1")
        self.event = dict(before=self.base, after=self.source, ref="refs/heads/main",
                          forced=False, deleted=False, repository={"id":guard.REPOSITORY_ID},
                          sender={"id":guard.OWNER_ID})
        rows = b"".join(b":100644 100644 " + old.encode() + b" " + b"9"*40 + b" M\x00"
                        + path + b"\x00" for path, old in guard.DEPENDENCY_PUBLICATION_OLD.items())
        self.raw_key = ReviewedColorTests.diff(self.base, self.source)
        self.calls = {
            ("rev-parse", "HEAD"): self.source.encode(),
            ("rev-parse", self.base + "^{tree}"): guard.DEPENDENCY_175_TREE.encode(),
            ("rev-parse", self.source + "^{tree}"): self.tree.encode(),
            ("rev-list", "--parents", "-n", "1", self.source):
                (self.source + " " + self.base).encode(),
            ("status", "--porcelain"): b"",
            self.raw_key: rows,
        }
        repo = dict(id=guard.REPOSITORY_ID, full_name=guard.REPOSITORY, private=False)
        pr = dict(number=176, state="closed", merged=True, draft=False,
                  merged_at="2027-01-01T12:20:00Z", merged_by={"id":guard.OWNER_ID},
                  head=dict(sha=self.head, repo=repo), base=dict(ref="main", repo=repo),
                  merge_commit_sha=self.source)
        self.api = {"/commits/"+self.source+"/pulls?per_page=100": [pr],
                    "/pulls/176": pr,
                    "/git/commits/"+self.head: dict(sha=self.head, tree=dict(sha=self.tree)),
                    "/git/ref/heads/main": dict(object=dict(sha=self.source))}

    def call(self, env=None, event=None):
        return guard.validate(env or self.env, event or self.event,
            lambda *args: self.calls[args], self.now, self.api.__getitem__)

    def test_exact_owner_publication(self):
        self.assertEqual(self.call(), "merged-pr")

    def test_refuse_scope_run_and_window_changes(self):
        for change in (dict(CANDIDATE_VERSION="v0.2.0-rc.124"), dict(GITHUB_RUN_ATTEMPT="2"),
                       dict(PILOT_REVIEWED_PR_HEAD=""), dict(PILOT_REVIEWED_PR_TREE=""),
                       dict(PILOT_REVIEWED_SOURCE=self.source), dict(PILOT_EXPIRES_AT="2027-01-01T14:00:01Z")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.call(env=dict(self.env, **change))
        with self.assertRaises(ValueError):
            self.call(event=dict(self.event, forced=True))

    def test_refuse_extra_or_changed_old_blob_and_parent_tree(self):
        rows = self.calls[self.raw_key]
        for altered in (rows + b":100644 100644 " + b"7"*40 + b" " + b"8"*40 + b" M\x00go.mod\x00",
                        rows.replace(next(iter(guard.DEPENDENCY_PUBLICATION_OLD.values())).encode(), b"7"*40)):
            self.calls[self.raw_key] = altered
            with self.assertRaises(ValueError):
                self.call()
        self.calls[self.raw_key] = rows
        self.calls[("rev-parse",self.base+"^{tree}")] = b"7"*40
        with self.assertRaises(ValueError):
            self.call()

    def test_refuse_wrong_owner_head_current_main_and_ambiguous_pr(self):
        pr = self.api["/pulls/176"]
        for changes in (dict(merged_by={"id":1}), dict(head=dict(pr["head"],sha="7"*40))):
            self.api["/pulls/176"] = dict(pr, **changes)
            with self.assertRaises(ValueError):
                self.call()
        self.api["/pulls/176"] = pr
        self.api["/git/ref/heads/main"] = dict(object=dict(sha="7"*40))
        with self.assertRaises(ValueError):
            self.call()
        self.api["/git/ref/heads/main"] = dict(object=dict(sha=self.source))
        self.api["/commits/"+self.source+"/pulls?per_page=100"] = [pr, pr]
        with self.assertRaises(ValueError):
            self.call()

