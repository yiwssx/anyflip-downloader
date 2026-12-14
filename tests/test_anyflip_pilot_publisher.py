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
