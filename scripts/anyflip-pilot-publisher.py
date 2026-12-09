#!/usr/bin/env python3
"""Proposed one-base, one-radius-token signed candidate publisher guard."""
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import datetime, timedelta, timezone

PATH = b"frontend/src/app.css"
TOKEN = re.compile(rb"  --radius: (0\.[0-9]{1,3}|1(?:\.0{1,3})?)rem;\n")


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
