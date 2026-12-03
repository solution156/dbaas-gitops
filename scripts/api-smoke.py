#!/usr/bin/env python3
"""Check same operation on replay, cross-project 404, and one worker-owned Cluster."""
import argparse
import json
import pathlib
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import uuid

from dev import load, require

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("config", type=pathlib.Path)
p.add_argument("--api-url", required=True, help="certificate-valid HTTPS origin")
p.add_argument("--api-ca", required=True)
p.add_argument("--token-file", type=pathlib.Path, required=True)
p.add_argument("--project-id", type=uuid.UUID, required=True)
p.add_argument("--denied-project-id", type=uuid.UUID, required=True)
p.add_argument("--idempotency-key", type=uuid.UUID, required=True, help="generate once, reuse on retry")
p.add_argument("--context", required=True)
a = p.parse_args()
c = load(a.config)
from urllib.parse import urlsplit
u = urlsplit(a.api_url)
require(u.scheme == "https" and u.hostname and not (u.username or u.password or u.query or u.fragment) and u.path in ("", "/"), "use a clean HTTPS API origin")
require(a.project_id != a.denied_project_id, "need a different project ID")
require(a.token_file.is_file() and a.token_file.stat().st_mode & 0o077 == 0, "protect token file (0600)")
token = a.token_file.read_text().strip()
require(bool(token) and token.isascii() and not any(x.isspace() for x in token), "invalid token file")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
    urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=a.api_ca)))

def request(path, status, payload=None):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if payload is not None:
        headers.update({"Content-Type": "application/json", "Idempotency-Key": str(a.idempotency_key)})
    req = urllib.request.Request(a.api_url.rstrip("/") + path, data=payload, headers=headers)
    try:
        r = opener.open(req, timeout=15)
    except urllib.error.HTTPError as e:
        r = e
    with r:
        require(r.code == status, f"unexpected API status: {r.code}, expected {status}")
        return json.load(r)

prefix = f"/v1/projects/{a.project_id}"
payload = b'{"name":"pg-api-smoke","offering":"postgresql-dev@1"}'
first = request(prefix + "/instances", 202, payload)
second = request(prefix + "/instances", 202, payload)
operation = str(uuid.UUID(first["id"]))
instance = str(uuid.UUID(first["instanceId"]))
require((operation, instance) == (second["id"], second["instanceId"]), "idempotency mismatch")
request(f"/v1/projects/{a.denied_project_id}/operations/{operation}", 404)
request(f"/v1/projects/{a.denied_project_id}/instances", 404, payload)
for _ in range(90):
    state = request(prefix + f"/operations/{operation}", 200)["state"]
    if state == "succeeded":
        break
    require(state != "blocked", f"worker blocked for {operation}")
    time.sleep(5)
else:
    raise SystemExit(f"timeout waiting for operation {operation}")
result = json.loads(subprocess.check_output(["kubectl", "--context", a.context, "-n", c["project_namespace"],
    "get", "clusters.apps.kubeblocks.io", "-o", "json"]))
require(len(result["items"]) == 1, "project dev namespace must contain exactly one Cluster")
obj = result["items"][0]
require(obj["metadata"]["name"] == "db-" + instance and obj["metadata"].get("labels", {}).get("dbaas.platform/instance") == instance,
        "the sole Cluster is not owned by this API intent")
require(obj["status"]["phase"] == "Running" and obj["status"]["observedGeneration"] == obj["metadata"]["generation"], "Cluster not reconciled")
print(json.dumps({"operation": operation, "instance": instance, "cluster": obj["metadata"]["name"], "apiGate":"passed; run SQL next"}))
