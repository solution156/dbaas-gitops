#!/usr/bin/env python3
"""Generate namespaced disposable active-preflight / SQL objects (no kubectl)."""
import argparse
import json
import pathlib

from dev import DNS, LABEL, load, require, valid

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("config", type=pathlib.Path)
p.add_argument("mode", choices=["preflight", "smoke", "tenant"])
p.add_argument("--cluster")
p.add_argument("--credential-secret")
a = p.parse_args()
c = load(a.config)
ns = c["project_namespace"] if a.mode == "tenant" else c["smoke_namespace"]
name = "dbaas-dev-" + a.mode
container = {"name":"client", "image":c["client_image"], "imagePullPolicy":"Always",
    "securityContext":{"allowPrivilegeEscalation":False,"readOnlyRootFilesystem":True,"capabilities":{"drop":["ALL"]}},
    "resources":{"requests":{"cpu":"50m","memory":"64Mi"},"limits":{"cpu":"250m","memory":"128Mi"}}}
pod = {"restartPolicy":"Never","automountServiceAccountToken":False,
    "imagePullSecrets":[{"name":c["pull_secret"]}],"securityContext":{"runAsUser":65532,"runAsGroup":65532,"runAsNonRoot":True,"fsGroup":65532,"seccompProfile":{"type":"RuntimeDefault"}},
    "containers":[container]}
md = {"name":name,"namespace":ns}
items = []
if a.mode == "preflight":
    container.update(command=["/bin/sh", "-ec"], args=['getent hosts "$DNS_NAME" >/dev/null; psql --version; f=$(mktemp /probe/dbaas.XXXXXX); trap \'rm -f "$f"\' EXIT; printf RWO > "$f"; test "$(cat "$f")" = RWO; printf "DNS and RWO OK\\n"'],
        env=[{"name":"DNS_NAME","value":"kubernetes.default.svc." + c["cluster_domain"]}],
        volumeMounts=[{"name":"storage","mountPath":"/probe"}])
    items.append({"apiVersion":"v1","kind":"PersistentVolumeClaim","metadata":md,
        "spec":{"storageClassName":c["storage_class"],"accessModes":["ReadWriteOnce"],"resources":{"requests":{"storage":"2Gi"}}}})
    pod["volumes"] = [{"name":"storage","persistentVolumeClaim":{"claimName":name}}]
else:
    cluster = "pg-platform-smoke" if a.mode == "smoke" else a.cluster
    require(valid(cluster, LABEL) and len(cluster) <= 40, "supply the tenant Cluster name")
    secret = (cluster + "-postgresql-account-postgres") if a.mode == "smoke" else a.credential_secret
    require(valid(secret, DNS) and (a.mode == "smoke" or secret != cluster + "-postgresql-account-postgres"), "use the restricted SQL client Secret")
    host = f'{cluster}-postgresql-postgresql.{ns}.svc.{c["cluster_domain"]}'
    env = {"PGHOST":host,"PGPORT":"5432","PGDATABASE":"postgres","PGCONNECT_TIMEOUT":"5"}
    # Assumes only synthetic data on the approved isolated dev network, no DB TLS claim.
    env["PGSSLMODE"] = "prefer"
    container.update(command=["/bin/sh", "-ec"], args=['test "$(psql -X -w -At -v ON_ERROR_STOP=1 -c \'SELECT 1\')" = 1; printf "SELECT 1 OK\\n"'],
        env=[*({"name":k,"value":v} for k,v in env.items()), *({"name":var,"valueFrom":{"secretKeyRef":{"name":secret,"key":key}}} for var,key in [("PGUSER","username"),("PGPASSWORD","password")])])
items.append({"apiVersion":"batch/v1","kind":"Job","metadata":md,
              "spec":{"backoffLimit":0,"activeDeadlineSeconds":300,"template":{"metadata":{"labels":{"app":"dbaas-dev-"+a.mode}},"spec":pod}}})
print(json.dumps({"apiVersion":"v1","kind":"List","items":items},indent=2))
