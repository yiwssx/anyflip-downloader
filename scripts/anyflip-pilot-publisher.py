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



# Only this owner-reviewed Web change may bootstrap the handoff-capable lane.
# The entire edge is pinned, including test changes; paths are not an allowlist.
REVIEWED_WEB_PR = 168
REVIEWED_WEB_PARENT = "51081dc08d9a7d86bf3c6a893dfe7b4f95efa10d"
REVIEWED_WEB_BRIDGE_EDITS = {b"scripts/anyflip-pilot-publisher.py",
                             b"tests/test_anyflip_pilot_publisher.py",
                             b"deploy/staging/anyflip-reusable-stage-adapter.py",
                             b"tests/test_reusable_stage_adapter.py"}
REVIEWED_WEB_EDGE = {
    "frontend/src/App.svelte": ("2ba5b44d1f1496aae0bc96ceafcc645d6ed834d3", "055a3ca10bd4168c6f9557f1de2b60493b9a1b28"),
    "frontend/src/FunctionalApp.svelte": ("8165acbddb55653e4229857f6fe5e8b27cb49a3a", "170ea3ebd9cf96b0088e4f24f26b60031f718a08"),
    "frontend/src/lib/admin/AdminPanel.svelte": ("5c195c2c3602f84c3feddf69857a8715c12ea643", "aa0e32752e8a6559082f8b6f412136f4f230a778"),
    "frontend/src/lib/api/client.ts": ("9416eaf42ea9a8314049a80c82336ff86b0b75d0", "3a6fc6a714bd3c4f7e0002401779d51212b0b0f6"),
    "frontend/src/lib/api/contracts.ts": ("912a17dfb527d092abff02b5a3887d7fa2f95a8f", "5616e2af775a46ffc2d079cea58093f1f53f201f"),
    "frontend/src/lib/jobs/workspace.svelte.ts": ("45267c20a45d9836e274932f6ca4f3488c9b9b22", "f22063a4d3ecde5ee951f6fd4c248deac2d54e54"),
    "frontend/tests/go-embed.mjs": ("ad1e07368116c516dce9678e2c0ab84f0df043c8", "1522244c115ad67a7dc0b671ace071cac183952e"),
    "frontend/tests/preview.mjs": ("54477e02be21efd00d321b99b55e91d6130bf4b6", "c1e7584faba914346fa3a2e4ec93d5d742dda08f"),
    "frontend/tests/user-workflows.mjs": ("7393d5d7e224ee0e49968fd1854104cd9bc6c738", "c024fed55ce7686befcb2b543c089291bc161480"),
    "frontend/token.html": ("74a81d8b0c6da73c17c845f1f22d5be32560459e", "09077b481121fcae6b757cbd9dc5d8423f1e9c65"),
    "pdf_output_label_test.go": ("7ad0a45075ee3da899807367823933c9e40a70e8", "47ae1fffd78167263cfbc9180a6bbf69c3fa35fe"),
    "tests/browser-e2e.mjs": ("0afe9ccdb26452a54926fee53042f5caf769d598", "09189cb1468acb116c8453352be5a9607a9de4f4"),
    "web/admin.js": ("6594a7ae3612cb2bdac35c4ce5c78b5ec2962401", "08ee92ecd549e2343ac3dae7b8de0421e9bba5a9"),
    "web/app.js": ("75c5ebe505689aaffcf854e1274c3ddfdbf50f11", "121df7a54d7431582dbc1d937840373dee2a9d3a"),
    "web/google.html": ("8454f451728405fc72ba9f0fd517a4c523f1a18e", "2fd1e23d1d0bda292988debd05080f25d872b306"),
    "web/google.js": ("182740244bfcad16d86522ec8f381f251ecf46b9", "652fa45a1e2bf42b54305586b26085a70c29731c"),
    "web/index.html": ("a7b7f7cfbce92e1b8a561e42d15bd12c472ae27d", "cf93e59135e1811e03ec9f8a53cbba15e460430b"),
    "web/workspace.js": ("138b1321ce86a1c1c234556fbe3f3e7c114c7036", "75ec7e45ebad3fddbbf223bca2edef9205de43b2"),
}
WEB_PRESENTATION = {b"frontend/src/app.css", b"frontend/public/favicon.svg",
    b"frontend/public/logo.svg", b"web/readability.css", b"web/style.css", b"web/tokens.css"}
REGULAR_EDIT = re.compile(rb":100644 100644 ([0-9a-f]{40}) ([0-9a-f]{40}) M")

# #170 was owner-reviewed and merged, but its first signed publication failed
# before build (GitHub public metadata API 403); no candidate artifact exists.
# Admit only its direct, separately reviewed publication repair. Do not count
# the failed source as an accepted release or replay that workflow.
PUBLICATION_FAILED_BASE = "0d018b4017687d99365062f0abaffcf12acba6f6"
PUBLICATION_FAILED_SOURCE = "0d25430c60b5bc247b7a7401eb2cfdf8523640d4"
PUBLICATION_FAILED_TREE = "5acaac26720a33e1a34eea01a97947316ee3cbc2"
PUBLICATION_FAILED_RUN = 50996270033
PUBLICATION_REPAIR_OLD = {
    b".github/workflows/release.yml": "88f5b72a05129e7b4cd4f7abbe56627f00278393",
    b"scripts/anyflip-pilot-publisher.py": "5c957417664eed5fea41eda633c4d43a3541724f",
    b"tests/test_anyflip_pilot_publisher.py": "37793efb1b7b3d9203ffcbd6c63dcdbfa27aba86",
}
PUBLICATION_FAILED_CSS = ("1ef907fa002a3d7d9f91e19af7550adeef4eef60",
                          "d570aa0427a0fac59ecedade94f1e4bc7404f6b3")


# Explicit opt-in after the last accepted rc.122, not a reinterpretation of
# reviewed-product. The anchor is the separately owner-reviewed tooling child.
COMPONENTS_BASE = "275951e237c73e69b3d3131c811a540469720d87"
COMPONENTS_BRIDGE_OLD = {
    b".github/workflows/release.yml": "5c2a32e6c97d6cffbfd2e76a6e7e782693143628",
    b"scripts/anyflip-pilot-publisher.py": "c4251448d531532a91dcb316942d7b51ee487954",
    b"tests/test_anyflip_pilot_publisher.py": "0f72065fbeb591fa683c1643fc40a2d111982f54",
}
# Go is still a flat package; new Go code and security-sensitive download,
# workspace, network and auth paths need explicit review, not filename guesses.
COMPONENTS_GO = frozenset((b"pdf_output.go", b"pdf_exif.go", b"webp_color.go"))
COMPONENTS_PROTECTED = (b"admin", b"auth", b"credential", b"config", b"cookie",
    b"deploy", b"google", b"login", b"logout", b"network", b"oauth", b"payment",
    b"policy", b"quota", b"rbac", b"secret", b"security", b"session", b"token")


def component_path(path, status):
    parts = path.split(b"/")
    if not all(PRODUCT_SEGMENT.fullmatch(part)
               and not any(token in part.lower() for token in COMPONENTS_PROTECTED)
               for part in parts):
        return False
    if path in COMPONENTS_GO:
        return status == b"M"
    if b"/" not in path and path.endswith(b"_test.go"):
        return any(path == go[:-3] + b"_test.go" or path.startswith(go[:-3] + b"_")
                   for go in COMPONENTS_GO)
    if path == b"frontend/src/app.css":
        return status == b"M"
    if path.startswith(b"frontend/src/lib/components/"):
        return path.endswith((b".svelte", b".ts", b".js", b".css"))
    if path.startswith(b"frontend/public/"):
        return path.endswith((b".svg", b".png", b".jpg", b".jpeg", b".webp",
                              b".ico", b".woff", b".woff2", b".ttf"))
    if path.startswith(b"frontend/tests/"):
        return path.endswith((b".mjs", b".js", b".ts"))
    return False


def component_delta(rows):
    need(3 <= len(rows) <= 201 and len(rows) % 2 == 1 and rows[-1] == b"")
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
        need(component_path(path, status))


def component_bridge(git, api, anchor, start, now, source):
    need(git("rev-list", "--parents", "-n", "1", anchor).split()
         == [anchor.encode(), COMPONENTS_BASE.encode()])
    rows = git("diff-tree", "--no-commit-id", "--raw", "-r", "-z",
               "--no-renames", "--no-abbrev", COMPONENTS_BASE, anchor, "--").split(bytes(1))
    edits = regular_edits(rows)
    need(set(edits) == set(COMPONENTS_BRIDGE_OLD) and all(
        edits[path][0] == old for path, old in COMPONENTS_BRIDGE_OLD.items()))
    matches = api("/commits/"+anchor+"/pulls?per_page=100")
    need(type(matches) is list and len(matches) == 1)
    number = matches[0]["number"]
    need(type(number) is int and number > 0)
    pins = dict(PILOT_REVIEWED_PR_HEAD=matches[0]["head"]["sha"],
                PILOT_REVIEWED_PR_TREE=git("rev-parse", anchor+"^{tree}").strip().decode("ascii"))
    reviewed_merge(pins, anchor, start, now, git, api, number=number, current=source)


def publication_repair(git, api, rows):
    # Bind the failed source/parent/tree, product bytes, exact old tooling and
    # independently recorded first-attempt failure with no published artifact.
    need(git("rev-list", "--parents", "-n", "1", PUBLICATION_FAILED_SOURCE).split()
         == [PUBLICATION_FAILED_SOURCE.encode(), PUBLICATION_FAILED_BASE.encode()])
    need(git("rev-parse", PUBLICATION_FAILED_SOURCE+"^{tree}").strip().decode()
         == PUBLICATION_FAILED_TREE)
    delta = git("diff-tree", "--no-commit-id", "--raw", "-r", "-z", "--no-renames",
                "--no-abbrev", PUBLICATION_FAILED_BASE, PUBLICATION_FAILED_SOURCE, "--").split(bytes(1))
    need(regular_edits(delta) == {PATH: PUBLICATION_FAILED_CSS})
    edits = regular_edits(rows)
    need(set(edits) == set(PUBLICATION_REPAIR_OLD) and
         all(edits[path][0] == old for path, old in PUBLICATION_REPAIR_OLD.items()))
    path = "/actions/runs/" + str(PUBLICATION_FAILED_RUN)
    run = api(path)
    need(run["id"] == PUBLICATION_FAILED_RUN and run["workflow_id"] == 393061503
         and run["head_sha"] == PUBLICATION_FAILED_SOURCE and run["head_branch"] == "main"
         and run["event"] == "push" and run["run_attempt"] == 1
         and run["status"] == "completed" and run["conclusion"] == "failure"
         and all(run[k]["id"] == REPOSITORY_ID for k in ("repository", "head_repository")))
    artifacts = api(path + "/artifacts?per_page=20")
    need(artifacts["total_count"] == 0 and artifacts["artifacts"] == [])



def regular_edits(rows):
    need(len(rows) >= 3 and len(rows) % 2 == 1 and rows[-1] == b"")
    edits = {}
    for header, path in zip(rows[:-1:2], rows[1:-1:2]):
        pair = REGULAR_EDIT.fullmatch(header)
        need(path and path not in edits and pair is not None and pair[1] != pair[2])
        edits[path] = tuple(x.decode("ascii") for x in pair.groups())
    return edits


def reviewed_web_delta(rows):
    need(regular_edits(rows) == {path.encode("ascii"): pair for path, pair in REVIEWED_WEB_EDGE.items()})


def reviewed_web_bridge(git, anchor):
    need(git("rev-list", "--parents", "-n", "1", anchor).split() ==
         [anchor.encode(), REVIEWED_WEB_PARENT.encode()])
    edits = git("diff-tree", "--no-commit-id", "--raw", "-r", "-z",
                "--no-renames", "--no-abbrev", REVIEWED_WEB_PARENT, anchor, "--").split(bytes(1))
    need(set(regular_edits(edits)) == REVIEWED_WEB_BRIDGE_EDITS)


def api_get(path):
    # Use the job-scoped existing GitHub Actions token for repository-limited
    # read-only metadata; the token is never supplied to build or signing tools.
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    token = os.environ.get("RCAT_PUBLISHER_READ_TOKEN", "")
    need(bool(token) and not any(c.isspace() for c in token))
    need(type(path) is str and path.startswith("/") and not path.startswith("//")
         and ".." not in path and "\\" not in path)
    opener = build_opener(NoRedirect())
    with opener.open(Request("https://api.github.com/repos/" + REPOSITORY + path,
                             headers={"Accept": "application/vnd.github+json",
                                      "X-GitHub-Api-Version": "2022-11-28",
                                      "User-Agent": "rcat-anyflip-exact-publication",
                                       "Authorization": "Bearer " + token}),
                     timeout=12) as reply:
        data = reply.read(2097153)
    need(0 < len(data) <= 2097152)
    return json.loads(data)


def reviewed_main(anchor, base, source, start, now, git, api, *, product=False, components=False):
    """Explicit opt-in only. Check every edge since the approved main anchor."""
    need(all(OID.fullmatch(v) and v != "0"*40 for v in (anchor, base, source)))
    history = git("rev-list", "--reverse", "--parents", anchor+".."+source).splitlines()
    previous = anchor
    repair_count = 0
    web_lane = product and git("rev-list", "--parents", "-n", "1", anchor).split() == [anchor.encode(), REVIEWED_WEB_PARENT.encode()]
    if components:
        component_bridge(git, api, anchor, start, now, source)
    if web_lane:
        reviewed_web_bridge(git, anchor)
    for line in history:
        edge = line.split()
        need(len(edge) == 2 and edge[1] == previous.encode())
        child = edge[0].decode("ascii")
        need(OID.fullmatch(child) and child != previous)
        rows = git("diff-tree", "--no-commit-id", "--raw", "-r", "-z",
                   "--no-renames", "--no-abbrev", previous, child, "--").split(b"\0")
        if web_lane:
            if previous == anchor:
                reviewed_web_delta(rows)
            elif previous == PUBLICATION_FAILED_SOURCE:
                need(repair_count == 0)
                publication_repair(git, api, rows)
                repair_count += 1
            else:
                need(set(regular_edits(rows)) <= WEB_PRESENTATION)
        elif components:
            component_delta(rows)
        elif product:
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
        if web_lane:
            need((number == REVIEWED_WEB_PR) == (previous == anchor))
        else:
            need(number != REVIEWED_WEB_PR)
        pins = dict(PILOT_REVIEWED_PR_HEAD=matches[0]["head"]["sha"],
                    PILOT_REVIEWED_PR_TREE=git("rev-parse", child+"^{tree}").strip().decode("ascii"))
        reviewed_merge(pins, child, start, now, git, api, number=number, current=source)
        previous = child
    need(history and history[-1].split() == [source.encode(), base.encode()])
    return len(history) - repair_count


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



# One owner-reviewed publication of maintenance #175. The runtime tree already
# merged before a publication window was opened; this direct child changes
# only the signing admission and its tests. This does not extend component
# recurrence to manifests, lockfiles or Docker recipes.
DEPENDENCY_175_PARENT = "1972989fee06b613f3e7a82edffd49fb61a6d0b6"
DEPENDENCY_175_TREE = "3efccc0959848ad09e60bdf67979553147b82585"
DEPENDENCY_175_VERSION = "v0.2.0-rc.123"
DEPENDENCY_PUBLICATION_OLD = {
    b".github/workflows/release.yml": "1ddeb57229d60fdc9ca597c8dfc60c6a7beff9cc",
    b"scripts/anyflip-pilot-publisher.py": "08e66da509f4637f4dd95b339c224e9e327b2290",
    b"tests/test_anyflip_pilot_publisher.py": "1975da16773ebe081602c232ef55ef2ddd1374c2",
}


def dependency_publication(env, base, source, start, end, now, git, api, rows):
    # An exact direct-parent owner enrollment only. The existing branch,
    # event, actor, attempt, unforced push and clean-tree checks have run.
    need(base == DEPENDENCY_175_PARENT
         and env.get("CANDIDATE_VERSION") == DEPENDENCY_175_VERSION
         and end <= start + timedelta(hours=2)
         and git("rev-parse", base + "^{tree}").strip() == DEPENDENCY_175_TREE.encode())
    edits = regular_edits(rows)
    need(set(edits) == set(DEPENDENCY_PUBLICATION_OLD)
         and all(edits[path][0] == old for path, old in DEPENDENCY_PUBLICATION_OLD.items()))
    need(api is not None)
    prs = api("/commits/" + source + "/pulls?per_page=100")
    need(type(prs) is list and len(prs) == 1 and type(prs[0]) is dict)
    number = prs[0].get("number")
    need(type(number) is int and number > 175)
    # The caller-provided independently reviewed head/tree, not information
    # derived from the just-pushed candidate, must match the actual owner merge.
    reviewed_merge(env, source, start, now, git, api, number=number)
    return "merged-pr"


def validate(env, event, git, now, api=None):
    base, source = env.get("PILOT_BASE",""), env.get("GITHUB_SHA","")
    product = base.startswith("reviewed-product:")
    components = base.startswith("reviewed-components:")
    recurring = product or components or base.startswith("reviewed-main:")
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
        depth = reviewed_main(anchor, base, source, start, now, git, api, product=product, components=components)
        rc = int(version.rsplit(".", 1)[1]) + depth - 1
        need(rc <= 999999999)
        return "v0.2.0-rc." + str(rc)
    raw=git("diff-tree","--no-commit-id","--raw","-r","-z","--no-renames","--no-abbrev",base,source,"--").split(b"\0")
    if base == DEPENDENCY_175_PARENT:
        return dependency_publication(env, base, source, start, end, now, git, api, raw)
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
