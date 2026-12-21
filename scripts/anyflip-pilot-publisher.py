#!/usr/bin/env python3
"""Bounded AnyFlip publisher with separate exact, pilot and product modes."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import datetime, timedelta, timezone

PATH = b"frontend/src/app.css"
TOKEN = re.compile(rb"  --radius: (0\.[0-9]{1,3}|1(?:\.0{1,3})?)rem;\n")


# AnyFlip #153 exact reviewed before/after bytes; no generic color mode.
REVIEWED_BASE = "1c1878362add5646991948c867adcbecdbe95a26"
REVIEWED_BLOBS = (b"dd1ac1e5db5d7021c789cd0ab6faed94cbd71865",
                  b"133dcb56651df0702df31e91d5692da482b6ee1e")
REVIEWED_SHA256 = ("52d12a12e1116b4a6869716014a7edd6b79d3ab351113b53924c631ba4920be7",
                   "8b1da32ca5e9c5fd472f579873efd49d1e4d4692627b31cf6219d1ba7c1f17a4")
GUARD_PATHS = {b".github/workflows/release.yml", b"scripts/anyflip-pilot-publisher.py",
               b"tests/test_anyflip_pilot_publisher.py",
               b"deploy/staging/anyflip-reusable-stage-adapter.py",
               b"tests/test_reusable_stage_adapter.py"}


def need(ok):
    if not ok:
        raise ValueError("AnyFlip bounded publisher refused")


def utc(value):
    need(type(value) is str and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value))
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def delta(old, new):
    need(0 < len(old) <= 65536 and 0 < len(new) <= 65536)
    a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
    need(len(a) == len(b))
    changes = [(x,y) for x,y in zip(a,b) if x != y]
    need(len(changes) == 1 and old.count(b"--radius:") == 1)
    before, after = (TOKEN.fullmatch(x) for x in changes[0])
    need(before is not None and after is not None and 0.5 <= float(after[1]) <= 1.0
         and float(before[1]) != float(after[1]))


def reviewed_delta(git, base, pair):
    # The pre-existing trusted workflow must be reviewed and merged first.
    # The new enrolled base may only be one control-only child of #153's
    # original parent; the final product commit remains a single CSS child.
    need(git("rev-list","--parents","-n","1",base).split()
         == [base.encode(),REVIEWED_BASE.encode()])
    rows = git("diff-tree","--no-commit-id","--raw","-r","-z","--no-renames",
               "--no-abbrev",REVIEWED_BASE,base,"--").split(b"\0")
    need(len(rows) == 1 + 2 * len(GUARD_PATHS) and not rows[-1] and set(rows[1:-1:2]) == GUARD_PATHS)
    need(all(re.fullmatch(rb":100644 100644 [0-9a-f]{40} [0-9a-f]{40} M", x)
             for x in rows[:-1:2]))
    need(pair == REVIEWED_BLOBS)
    data = [git("cat-file","blob",oid.decode()) for oid in pair]
    need(all(0 < len(x) <= 65536 for x in data)
         and tuple(hashlib.sha256(x).hexdigest() for x in data) == REVIEWED_SHA256)


REPOSITORY = "yiwssx/anyflip-downloader"
REPOSITORY_ID = 1426390606
OWNER_ID = 48784420
REVIEWED_PR = 153
CI_ID = 393061502
CI_JOBS = {"build", "Docker Compose smoke test"}
OID = re.compile(r"[0-9a-f]{40}")
PRODUCT_GO = frozenset(b"""anyflip.go configjs.go image_download.go image_quality.go job.go
pdf_exif.go pdf_output.go resume.go web_error.go webp_color.go workspace.go""".split())
PRODUCT_WEB = frozenset(b"""web/app.js web/favicon.svg web/index.html web/logo.svg
web/readability.css web/style.css web/tokens.css web/workspace.js""".split())
PRODUCT_SEGMENT = re.compile(rb"[A-Za-z0-9_-][A-Za-z0-9_.-]*")
PROTECTED_PREFIXES = (b"admin", b"auth", b"config", b"credential", b"deploy", b"google",
                      b"policy", b"rbac", b"secret", b"security")
RAW_EDGE = re.compile(rb":([0-7]{6}) ([0-7]{6}) ([0-9a-f]{40}) ([0-9a-f]{40}) ([AMD])")


def product_delta(rows):
    """Require a genuine regular-file delta within the existing Stage product."""
    need(len(rows) >= 3 and len(rows) % 2 == 1 and rows[-1] == b"")
    seen = set()
    for header, path in zip(rows[:-1:2], rows[1:-1:2]):
        edge = RAW_EDGE.fullmatch(header)
        need(edge is not None and path not in seen)
        seen.add(path)
        old_mode, new_mode, old_oid, new_oid, status = edge.groups()
        zero, regular, absent = b"0"*40, b"100644", b"000000"
        need(old_oid != new_oid and (
            status == b"M" and (old_mode, new_mode) == (regular, regular)
            and zero not in (old_oid, new_oid)
            or status == b"A" and (old_mode, new_mode) == (absent, regular)
            and old_oid == zero and new_oid != zero
            or status == b"D" and (old_mode, new_mode) == (regular, absent)
            and old_oid != zero and new_oid == zero
        ))
        if path in PRODUCT_GO or path in PRODUCT_WEB:
            need(status == b"M")
        else:
            need(path.startswith(b"frontend/src/") and path.endswith((b".svelte", b".ts", b".css")))
            parts = path[len(b"frontend/src/"):].split(b"/")
            need(all(PRODUCT_SEGMENT.fullmatch(part) and not part.lower().startswith(PROTECTED_PREFIXES)
                     for part in parts))



def api_get(path):
    # Public pinned repository metadata only; no new token or permissions.
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    opener = build_opener(NoRedirect())
    with opener.open(Request("https://api.github.com/repos/" + REPOSITORY + path,
                             headers={"Accept": "application/vnd.github+json",
                                      "X-GitHub-Api-Version": "2022-11-28",
                                      "User-Agent": "rcat-anyflip-exact-publication"}),
                     timeout=12) as reply:
        data = reply.read(2097153)
    need(0 < len(data) <= 2097152)
    return json.loads(data)


def reviewed_main(anchor, base, source, start, now, git, api, *, product=False):
    """Explicit opt-in only. Check every edge since the approved main anchor."""
    need(all(OID.fullmatch(v) and v != "0"*40 for v in (anchor, base, source)))
    history = git("rev-list", "--reverse", "--parents", anchor+".."+source).splitlines()
    previous = anchor
    for line in history:
        edge = line.split()
        need(len(edge) == 2 and edge[1] == previous.encode())
        child = edge[0].decode("ascii")
        need(OID.fullmatch(child) and child != previous)
        rows = git("diff-tree", "--no-commit-id", "--raw", "-r", "-z",
                   "--no-renames", "--no-abbrev", previous, child, "--").split(b"\0")
        if product:
            product_delta(rows)
        else:
            need(len(rows) == 3 and rows[1:] == [PATH, b""])
            pair = re.fullmatch(rb":100644 100644 ([0-9a-f]{40}) ([0-9a-f]{40}) M", rows[0])
            need(pair is not None and pair[1] != pair[2])
            delta(*(git("cat-file", "blob", oid.decode()) for oid in pair.groups()))
        matches = api("/commits/"+child+"/pulls?per_page=100")
        need(type(matches) is list and len(matches) == 1)
        number = matches[0]["number"]
        need(type(number) is int and number > 0)
        pins = dict(PILOT_REVIEWED_PR_HEAD=matches[0]["head"]["sha"],
                    PILOT_REVIEWED_PR_TREE=git("rev-parse", child+"^{tree}").strip().decode("ascii"))
        reviewed_merge(pins, child, start, now, git, api, number=number, current=source)
        previous = child
    need(history and history[-1].split() == [source.encode(), base.encode()])
    return len(history)


def reviewed_merge(env, source, start, now, git, api, *, number=REVIEWED_PR, current=None):
    approved_head = env.get("PILOT_REVIEWED_PR_HEAD", "")
    approved_tree = env.get("PILOT_REVIEWED_PR_TREE", "")
    need(OID.fullmatch(approved_head) and OID.fullmatch(approved_tree)
         and all(x != "0" * 40 for x in (approved_head, approved_tree))
         and not env.get("PILOT_REVIEWED_SOURCE", "") and api is not None)
    pr = api("/pulls/" + str(number))
    need(pr.get("number") == number and pr.get("state") == "closed"
         and pr.get("merged") is True and pr.get("draft") is False
         and pr.get("merge_commit_sha") == source
         and (pr.get("merged_by") or {}).get("id") == OWNER_ID
         and start <= utc(pr.get("merged_at")) <= now)
    head, base = pr.get("head") or {}, pr.get("base") or {}
    need(head.get("sha") == approved_head and base.get("ref") == "main"
         and all((ref.get("repo") or {}).get("id") == REPOSITORY_ID
                 and (ref.get("repo") or {}).get("full_name") == REPOSITORY
                 and (ref.get("repo") or {}).get("private") is False
                 for ref in (head, base)))
    reviewed = api("/git/commits/" + approved_head)
    need(reviewed.get("sha") == approved_head
         and (reviewed.get("tree") or {}).get("sha") == approved_tree)
    need(git("rev-parse", source + "^{tree}").strip() == approved_tree.encode())
    need(api("/git/ref/heads/main")["object"]["sha"] == (current or source))


def required_push_ci(source, api):
    data = api("/actions/workflows/" + str(CI_ID) + "/runs?head_sha=" + source
               + "&branch=main&event=push&per_page=5")
    rows = data["workflow_runs"]
    need(type(rows) is list and data["total_count"] == len(rows) <= 1)
    if not rows:
        return False
    r = rows[0]
    need(r["head_sha"] == source and r["head_branch"] == "main" and r["event"] == "push"
         and r["workflow_id"] == CI_ID and type(r["id"]) is int and r["id"] > 0
         and r["run_attempt"] == 1
         and all(r[k]["id"] == REPOSITORY_ID for k in ("repository", "head_repository")))
    if r["status"] != "completed":
        return False
    need(r["conclusion"] == "success")
    response = api("/actions/runs/" + str(r["id"]) + "/jobs?filter=latest&per_page=30")
    jobs = response["jobs"]
    need(type(jobs) is list and response["total_count"] == len(jobs) <= 30)
    for name in CI_JOBS:
        matches = [job for job in jobs if job["name"] == name]
        need(len(matches) == 1)
        job = matches[0]
        need(job["run_id"] == r["id"] and job["head_sha"] == source
             and job["status"] == "completed" and job["conclusion"] == "success")
    return True


def validate(env, event, git, now, api=None):
    base, source = env.get("PILOT_BASE",""), env.get("GITHUB_SHA","")
    product = base.startswith("reviewed-product:")
    recurring = product or base.startswith("reviewed-main:")
    if recurring:
        anchor, base = base.split(":", 1)[1], event["before"]
    start, end = utc(env.get("PILOT_ISSUED_AT")), utc(env.get("PILOT_EXPIRES_AT"))
    need(start <= now < end <= start + timedelta(days=30))
    need(all(re.fullmatch(r"[0-9a-f]{40}", x) for x in (base,source)) and base != source)
    version = env.get("CANDIDATE_VERSION","")
    need(re.fullmatch(r"v0\.2\.0-rc\.[1-9][0-9]{0,8}",version) and int(version.rsplit(".",1)[1]) > 117)
    need(env.get("GITHUB_EVENT_NAME")=="push" and env.get("GITHUB_REF")=="refs/heads/main"
         and env.get("GITHUB_ACTOR")=="yiwssx" and env.get("GITHUB_ACTOR_ID")=="48784420"
         and env.get("GITHUB_TRIGGERING_ACTOR")=="yiwssx" and env.get("GITHUB_RUN_ATTEMPT")=="1")
    need(event.get("before")==base and event.get("after")==source and event.get("ref")=="refs/heads/main"
         and event.get("forced") is False and event.get("deleted") is False
         and event.get("repository",{}).get("id")==1426390606 and event.get("sender",{}).get("id")==48784420)
    need(git("rev-parse","HEAD").strip()==source.encode()
         and git("rev-list","--parents","-n","1",source).split()==[source.encode(),base.encode()]
         and git("status","--porcelain")==b"")
    if recurring:
        need(not any(env.get(k) for k in ('PILOT_REVIEWED_SOURCE', 'PILOT_REVIEWED_PR_HEAD', 'PILOT_REVIEWED_PR_TREE')))
        depth = reviewed_main(anchor, base, source, start, now, git, api, product=product)
        rc = int(version.rsplit(".", 1)[1]) + depth - 1
        need(rc <= 999999999)
        return "v0.2.0-rc." + str(rc)
    raw=git("diff-tree","--no-commit-id","--raw","-r","-z","--no-renames","--no-abbrev",base,source,"--").split(b"\0")
    need(len(raw)==3 and raw[1]==PATH and raw[2]==b"")
    pair=re.fullmatch(rb":100644 100644 ([0-9a-f]{40}) ([0-9a-f]{40}) M",raw[0])
    need(pair is not None and pair[1]!=pair[2])
    reviewed = env.get("PILOT_REVIEWED_SOURCE","")
    if any(env.get(k, "") for k in ("PILOT_REVIEWED_PR_HEAD", "PILOT_REVIEWED_PR_TREE")):
        reviewed_merge(env, source, start, now, git, api)
        reviewed_delta(git, base, pair.groups())
        return "merged-pr"
    if reviewed:
        need(reviewed == source)
        reviewed_delta(git, base, pair.groups())
    else:
        delta(*(git("cat-file","blob",oid.decode()) for oid in pair.groups()))


if __name__=="__main__":
    with Path(os.environ["GITHUB_EVENT_PATH"]).open("rb") as f:
        raw=f.read(1048577)
    need(0<len(raw)<=1048576)
    def git(*args):
        result=subprocess.run(["git","--no-replace-objects",*args],stdout=subprocess.PIPE,check=True,timeout=20)
        need(len(result.stdout)<=65536)
        return result.stdout
    mode = validate(os.environ, json.loads(raw), git, datetime.now(timezone.utc), api_get)
    if mode == "merged-pr" or not os.environ.get("PILOT_REVIEWED_SOURCE", ""):
        import time
        deadline = time.monotonic() + 480
        while not required_push_ci(os.environ["GITHUB_SHA"], api_get):
            need(time.monotonic() < deadline)
            time.sleep(30)
        need(validate(os.environ, json.loads(raw), git, datetime.now(timezone.utc), api_get) == mode)
    version = mode if mode and mode.startswith("v0.2.0-rc.") else os.environ["CANDIDATE_VERSION"]
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="ascii") as output:
        print("version=" + version, file=output)
    print("ANYFLIP_BOUNDED_PUBLISHER=PASS")
