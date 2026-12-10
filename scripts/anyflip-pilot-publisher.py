#!/usr/bin/env python3
"""One-base publisher; separately pinned reviewed AnyFlip #153 CSS candidate."""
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
    need(len(changes) == 1 and sum(TOKEN.fullmatch(x) is not None for x in a) == 1)
    before, after = (TOKEN.fullmatch(x) for x in changes[0])
    need(before is not None and after is not None and 0.5 <= float(after[1]) <= 1.0)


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


def validate(env, event, git, now):
    base, source = env.get("PILOT_BASE",""), env.get("GITHUB_SHA","")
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
    raw=git("diff-tree","--no-commit-id","--raw","-r","-z","--no-renames","--no-abbrev",base,source,"--").split(b"\0")
    need(len(raw)==3 and raw[1]==PATH and raw[2]==b"")
    pair=re.fullmatch(rb":100644 100644 ([0-9a-f]{40}) ([0-9a-f]{40}) M",raw[0])
    need(pair is not None and pair[1]!=pair[2])
    reviewed = env.get("PILOT_REVIEWED_SOURCE","")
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
    validate(os.environ,json.loads(raw),git,datetime.now(timezone.utc))
    print("ANYFLIP_BOUNDED_PUBLISHER=PASS")
