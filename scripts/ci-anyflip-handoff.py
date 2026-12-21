"""Disposable CI only: exercise the actual Stage profile and private handoff."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import subprocess as sp
import sys
import time

if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("CI") != "true":
    raise SystemExit("disposable GitHub runner only")

container = sys.argv[1]
binary = "/usr/local/bin/anyflip-downloader"

def docker(*args, data=None, check=True):
    return sp.run(["docker", *args], input=data, stdout=sp.PIPE, stderr=sp.PIPE,
                  timeout=8, check=check)

def inspect():
    return json.loads(docker("inspect", container).stdout)[0]

def pack(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")

def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()

def stamp(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")

early = inspect()
start = early["State"]["StartedAt"]
assert early["HostConfig"]["Tmpfs"] == {"/tmp": "rw,nosuid,nodev,size=64m,mode=1777"}
assert early["Config"]["User"] == "10001:10001" and early["Config"]["Hostname"] == container[:12]
assert early["HostConfig"]["CapDrop"] == ["ALL"] and early["HostConfig"]["ReadonlyRootfs"]
for i in range(15):
    probe = docker("exec", "--user", "10001:10001", container, "test", "-S",
                   "/tmp/anyflip-stage-drain/control.sock", check=False)
    if probe.returncode == 0:
        break
    time.sleep(0.5)
else:
    raise SystemExit("disposable Stage socket unavailable")

now = datetime.now(timezone.utc).replace(microsecond=0)
expires = now + timedelta(seconds=45)
scope_end = now + timedelta(minutes=60)
standing = "sha256:" + "a"*64
candidate = dict(target="rcat-anyflip-stage",runtime_base="b"*40,bridge="b"*40,bridge_tree="c"*40,
                 source="d"*40,source_tree="e"*40,receipt_digest="sha256:"+"f"*64)
binding = dict(container=container,image=early["Image"],started=start,successor=candidate["source"],
               receipt="f"*64,hold_nonce="1"*64)

def action(op, check=True, **fields):
    return docker("exec","-i","--user","0:10001",container,binary,"--internal-stage-drain-client",
                  data=pack(dict(operation=op,binding=binding,**fields)),check=check)

assert action("enroll", expires=stamp(expires), enrollment={
    "authority_digest":standing,"authority_issued":stamp(now-timedelta(minutes=1)),
    "authority_expires":stamp(scope_end),"candidate":candidate}).stdout == b"enrolled\n"
assert action("acquire").stdout == b"drained\n"
assert action("status").stdout == b"drained\n"
# Synthetic host-journal bytes exercise the runtime boundary only. Actual
# exclusive filesystem durability is independently exercised in Control CI.
issued = datetime.now(timezone.utc).replace(microsecond=0)
lanes = {"anyflip-web": candidate}
exact = dict(kind="rcat.hda08.exact-native-stage.v1",issued=stamp(issued),
             expires=stamp(issued+timedelta(minutes=30)),lanes=lanes)
release = digest(pack(exact))
record = pack(dict(kind="rcat.hda08.anyflip-handoff-reservation.v1",authority_digest=standing,
    release_digest=release,issued=exact["issued"],expires=exact["expires"],lanes=lanes,
    deployment_executed=False,handoff=dict(container_id=container,image_id=early["Image"],started_at=start,
    hold_nonce=binding["hold_nonce"],source=candidate["source"],receipt_digest=candidate["receipt_digest"],
    lease_expires=stamp(expires))))
proof = digest(record)
envelope = dict(Raw=base64.b64encode(record).decode("ascii"),
    Reservation=dict(Binding=binding,JournalDigest=proof,Expires=stamp(expires)),
    Expectation=dict(AuthorityDigest=standing,ReleaseDigest=release,Candidate=candidate))
assert docker("exec", "-i", "--user", "0:10001", "--env", "ANYFLIP_STAGE_PROOF_WRITER=hda08-v1",
    container,binary,"--internal-stage-proof-write",data=pack(envelope)).stdout == ("stage-proof-written:"+proof+"\n").encode()
commit = action("commit", check=False, expires=stamp(expires), journal_digest=proof)
assert commit.stdout in (b"committed\n", b"")
for i in range(25):
    late=inspect()
    if not late["State"]["Running"]:
        break
    time.sleep(0.2)
assert late["Id"] == container and late["State"]["Status"] == "exited"
assert late["State"]["Pid"] == 0 and late["State"]["ExitCode"] == 0
assert late["State"]["StartedAt"] == start and late["State"]["FinishedAt"] != start
print("PASS disposable Stage private enrollment, exact proof, in-process commit and stopped epoch")
