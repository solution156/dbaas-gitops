#!/usr/bin/env python3
"""Read-only target evidence: each tag equals its approved upstream manifest digest."""
import argparse
import hashlib
import json
import pathlib
import subprocess

from dev import load, runtime_only

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("config", type=pathlib.Path)
p.add_argument("--plan", action="store_true", help="offline expected digests only; not Harbor evidence")
p.add_argument("--arch", choices=("amd64", "arm64"))
p.add_argument("--authfile", type=pathlib.Path)
a = p.parse_args()
c = load(a.config)
locked = json.loads((pathlib.Path(__file__).resolve().parents[1] / "environments/dev/upstream-images.json").read_text())
locked = {c["harbor"] + "/" + k.split("/", 1)[1]: v for k, v in locked.items()}
for k in (("client_image",) if runtime_only(c) else ("backend_image", "client_image")):
    locked[c[k]] = c[k].split("@", 1)[1]
if a.plan:
    if a.authfile or a.arch:
        p.error("--plan is offline; omit live options")
    print(json.dumps(locked, indent=2, sort_keys=True))
    raise SystemExit(0)
if not a.arch or not a.authfile:
    p.error("live check requires --arch and --authfile")
out = {}
for ref, want in locked.items():
    base = ["skopeo", "inspect", "--authfile", str(a.authfile), "--override-os", "linux", "--override-arch", a.arch]
    raw = subprocess.check_output([*base, "--raw", f"docker://{ref}"])
    got = "sha256:" + hashlib.sha256(raw).hexdigest()
    if got != want:
        raise SystemExit(f"digest mismatch for {ref}: {got} != {want}")
    manifest = json.loads(raw)
    runtime_digest = want
    if "manifests" in manifest:
        children = [x for x in manifest["manifests"] if x.get("platform", {}).get("os") == "linux" and x["platform"].get("architecture") == a.arch]
        if len(children) != 1:
            raise SystemExit(f"no unique linux/{a.arch} manifest for {ref}")
        runtime_digest = children[0]["digest"]
    repository = ref.split("@", 1)[0].rsplit("/", 1)[0] + "/" + ref.split("@", 1)[0].rsplit("/", 1)[1].split(":", 1)[0]
    config = json.loads(subprocess.check_output([*base, "--config", f"docker://{repository}@{runtime_digest}"]))
    if config.get("architecture") != a.arch or config.get("os") != "linux":
        raise SystemExit(f"architecture mismatch for {ref}")
    if not runtime_only(c) and ref == c["backend_image"] and config.get("config", {}).get("Labels", {}).get("org.opencontainers.image.revision") != c["gitlab"]["backend"]["sha"]:
        raise SystemExit("backend image source SHA mismatch")
    out[ref] = {"manifest": want, "linux_" + a.arch: runtime_digest, "config": json.loads(subprocess.check_output([*base, "--raw", f"docker://{repository}@{runtime_digest}"])).get("config", {}).get("digest")}
print(json.dumps(out, indent=2, sort_keys=True))
