#!/usr/bin/env python3
"""Generate platform-only SQL role bootstrap Job for the worker-owned Cluster."""
import argparse
import json
import pathlib

from dev import DNS, load, require, valid, runtime_only, apply_client_tls

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("config", type=pathlib.Path)
p.add_argument("--cluster", required=True)
p.add_argument("--credential-secret", required=True)
a = p.parse_args()
c = load(a.config)
if runtime_only(c):
    ns = c["smoke_namespace"]
    require(a.cluster == "pg-platform-smoke", "runtime bootstrap is limited to the platform smoke")
else:
    ns = c["project_namespace"]
    require(valid(a.cluster, r"db-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"), "supply the API-owned Cluster name")
admin = a.cluster + "-postgresql-account-postgres"
require(valid(a.credential_secret, DNS) and a.credential_secret != admin, "use separate SQL reader Secret")
if runtime_only(c):
    require(not a.credential_secret.startswith(a.cluster + "-postgresql-account-") and a.credential_secret != c["smoke_tls_secret"], "use a separate application login Secret")
name = "dbaas-dev-create-reader"
# Use psql's \password so the plaintext password is not sent as SQL.
cmd = r"""set +x
set -eu
[ "$READER_USERNAME" = dbaas_dev_reader ]
case "$READER_PASSWORD" in *[!a-f0-9]*|'') exit 2;; esac
[ "${#READER_PASSWORD}" -ge 32 ]
psql -X -w -v ON_ERROR_STOP=1 -c 'CREATE ROLE dbaas_dev_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
{ printf '\\password dbaas_dev_reader\n'; printf '%s\n%s\n' "$READER_PASSWORD" "$READER_PASSWORD"; } | psql -X -w -v ON_ERROR_STOP=1
psql -X -w -v ON_ERROR_STOP=1 -c 'ALTER ROLE dbaas_dev_reader LOGIN; GRANT CONNECT ON DATABASE postgres TO dbaas_dev_reader'
"""
def secret(n, s, k):
    return {"name":n,"valueFrom":{"secretKeyRef":{"name":s,"key":k}}}
env = {"PGHOST": f'{a.cluster}-postgresql-postgresql.{ns}.svc.{c["cluster_domain"]}', "PGPORT":"5432", "PGDATABASE":"postgres", "PGCONNECT_TIMEOUT":"5"}
ps = {"restartPolicy":"Never","automountServiceAccountToken":False,"imagePullSecrets":[{"name":c["pull_secret"]}],
    "securityContext":{"runAsUser":65532,"runAsGroup":65532,"runAsNonRoot":True,"seccompProfile":{"type":"RuntimeDefault"}},
    "containers":[{"name":"client","image":c["client_image"],"imagePullPolicy":"Always","command":["/bin/sh","-c"],"args":[cmd],
      "securityContext":{"allowPrivilegeEscalation":False,"readOnlyRootFilesystem":True,"capabilities":{"drop":["ALL"]}},
      "env":[]}]}
ctr = ps["containers"][0]
require(not a.credential_secret.startswith(a.cluster + "-postgresql-account-") and a.credential_secret != a.cluster + "-tls", "use an application-only login Secret")
apply_client_tls(c, ps, ctr, env, "smoke_ca_configmap" if runtime_only(c) else "tenant_ca_configmap")
ctr["env"] = [*({"name":k,"value":v} for k,v in env.items()), secret("PGUSER",admin,"username"),
              secret("PGPASSWORD",admin,"password"), secret("READER_USERNAME",a.credential_secret,"username"),
              secret("READER_PASSWORD",a.credential_secret,"password")]
print(json.dumps({"apiVersion":"batch/v1","kind":"Job","metadata":{"name":name,"namespace":ns},"spec":{"backoffLimit":0,"activeDeadlineSeconds":120,"template":{"metadata":{"labels":{"app":name}},"spec":ps}}},indent=2))
