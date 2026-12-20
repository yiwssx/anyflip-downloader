#!/usr/bin/env python3
"""Validate the exact same-run build transport before the isolated signer uses it."""
import hashlib
import importlib.util
import re
import stat
import sys
from pathlib import Path


def validate(root, checkout, version, source):
    if (not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?", version)
            or not re.fullmatch(r"[0-9a-f]{40}", source) or source == "0" * 40):
        raise ValueError("invalid release identity")
    cli = [f"anyflip-downloader_{version}_{target}" for target in
           ("linux_amd64", "linux_arm64", "windows_amd64.exe", "darwin_arm64")]
    archive = f"anyflip-web_{version}_linux_amd64.docker.tar"
    stage = f"staging/{archive}"
    docs = {"RELEASE_CHECKLIST.md": "docs/RELEASE_CHECKLIST.md", "CHANGELOG.md": "CHANGELOG.md"}
    files = set(cli) | set(docs) | {"SHA256SUMS", stage, stage + ".sha256",
                                   stage + ".image-id", stage + ".source-sha"}
    if (not stat.S_ISDIR(root.lstat().st_mode) or
            {p.name for p in root.iterdir()} != ({f for f in files if "/" not in f} | {"staging"})
            or not stat.S_ISDIR((root / "staging").lstat().st_mode)
            or {p.name for p in (root / "staging").iterdir()} !=
            {f.split("/")[1] for f in files if "/" in f}):
        raise ValueError("unexpected release transport files")
    for file in files:
        info = (root / file).lstat()
        limit = ((1024 ** 3 if file == stage else 128 * 1024 ** 2) if file in {stage, *cli}
                 else 1024 * 1024)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
            raise ValueError("unsafe release transport file")
    for name, original in docs.items():
        if (root / name).read_bytes() != (checkout / original).read_bytes():
            raise ValueError("release documentation differs from source")
    if (root / (stage + ".source-sha")).read_bytes() != source.encode("ascii") + b"\n":
        raise ValueError("archive source differs from signer source")
    image = (root / (stage + ".image-id")).read_bytes()
    if re.fullmatch(rb"sha256:[0-9a-f]{64}\n", image) is None:
        raise ValueError("archive image ID is malformed")

    digests = {}
    for file in files:
        with (root / file).open("rb") as stream:
            digests[file] = hashlib.file_digest(stream, "sha256").hexdigest()

    expected = "".join(f"{digests[name]}  {name}\n" for name in sorted(cli)).encode("ascii")
    if (root / "SHA256SUMS").read_bytes() != expected:
        raise ValueError("CLI checksum manifest differs")
    expected = f"{digests[stage]}  {archive}\n".encode("ascii")
    if (root / (stage + ".sha256")).read_bytes() != expected:
        raise ValueError("archive checksum differs")

    # This parser is from the exact separate trusted checkout, not the artifact.
    spec = importlib.util.spec_from_file_location(
        "archive_guard", checkout / "scripts/verify-attested-staging-archive.py")
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    guard._inspect_frozen_archive(root / stage, source, image.decode("ascii").strip(),
                                  require_svelte_only=True)
    # The signer compares this independent build-job output, not a digest
    # carried alongside the downloaded files that it is meant to authenticate.
    canonical = "".join(f"{digests[file]}  {file}\n" for file in sorted(files))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


if __name__ == "__main__":
    print(validate(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
