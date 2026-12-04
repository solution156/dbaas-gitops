#!/usr/bin/env python3
"""Generate manual-sync Argo objects and the separate PostgreSQL smoke Cluster."""
import argparse
import json
import pathlib
import re
import sys
from urllib.parse import urlsplit

IN_CLUSTER = "https://kubernetes.default.svc"
COMPONENT = "postgresql-17-1.0.2"
VERSION = "17.5.0"
PREFIX = "dbaas-talos-dev"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def valid(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DNS = rf"{LABEL}(?:[.]{LABEL})*"


def https(raw):
    p = urlsplit(raw)
    return p.scheme == "https" and p.hostname and not (p.username or p.password or p.query or p.fragment)


def runtime_only(c):
    return c.get("profile", "full") == "runtime"


def apply_client_tls(c, pod, container, env, key):
    """A public CA only. Never mount the database server's private key in clients."""
    require(valid(c.get(key), DNS), "configure a public CA ConfigMap for this scope")
    env.update(PGSSLMODE="verify-full", PGSSLROOTCERT="/run/pg-ca/ca.crt")
    pod["volumes"] = [{"name":"pg-ca", "configMap":{"name":c[key],
                        "items":[{"key":"ca.crt", "path":"ca.crt"}]}}]
    container["volumeMounts"] = [{"name":"pg-ca", "mountPath":"/run/pg-ca", "readOnly":True}]


def smoke_client_tls(c, pod, container, env):
    apply_client_tls(c, pod, container, env, "smoke_ca_configmap")


def watched(c):
    return c["smoke_namespace"] if runtime_only(c) else c["smoke_namespace"] + "," + c["project_namespace"]


def load(path):
    c = json.loads(path.read_text())
    require(c.get("profile", "full") in ("runtime", "full"), "unknown dev profile")
    rt = runtime_only(c)
    keys = ("argocd_namespace", "operator_namespace", "smoke_namespace")
    if rt:
        require(not ({"api", "backend_image", "worker_db_secret", "project_namespace", "backend_namespace", "cluster_id"} & c.keys()), "backend/tenant fields in runtime profile")
        require(set(c["gitlab"]) == {"runtime", "addons"}, "runtime profile uses only operator and addon repos")
        for k in ("smoke_tls_secret", "smoke_ca_configmap"):
            require(valid(c.get(k), DNS), f"configure {k}")
    else:
        keys += ("project_namespace", "backend_namespace")
    for k in keys:
        require(valid(c[k], LABEL), f"configure {k}")
    require(len({c[k] for k in keys}) == len(keys), "use distinct namespaces")
    require(not any(c[k] in {"default", "kube-system", "kube-public", "kube-node-lease"} for k in keys[1:]), "reserved Kubernetes namespace")
    require(valid(c["cluster_domain"], DNS), "set cluster_domain")
    if not rt:
        require(valid(c["cluster_id"], r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"), "set cluster_id UUID")
    require(valid(c["harbor"], rf"{DNS}(?::[1-9][0-9]{{0,4}})?") and c["harbor"].split(":")[0] not in {"docker.io", "index.docker.io", "registry-1.docker.io", "ghcr.io", "quay.io"}, "set internal Harbor host")
    require("." in c["harbor"] or ":" in c["harbor"], "use a qualified Harbor host, not a Docker Hub namespace")
    for k in (("storage_class", "pull_secret") if rt else ("storage_class", "pull_secret", "worker_db_secret")):
        require(valid(c[k], DNS), f"configure {k}")
    urls = []
    sources = {"runtime": "kubeblocks-runtime", "addons": "kubeblocks-addons"}
    if not rt:
        sources["backend"] = "dbaas-control-plane"
    for key, name in sources.items():
        r = c["gitlab"][key]
        require(https(r["url"]) and urlsplit(r["url"]).hostname not in {"github.com", "gitlab.com"}
                and valid(urlsplit(r["url"]).path, rf"/(?:[\w.-]+/)+{name}[.]git"), f"set the exact internal GitLab URL for {key}")
        require(valid(r["sha"], r"[a-f0-9]{40}"), f"pin {key} to full Git SHA")
        urls.append(r["url"])
    require(len({urlsplit(u).netloc for u in urls}) == 1, "use same GitLab instance")
    for k in (("client_image",) if rt else ("client_image", "backend_image")):
        require(valid(c[k], re.escape(c["harbor"]) + r"/[a-z0-9][a-z0-9._/-]*@sha256:[a-f0-9]{64}"), f"pin {k} to Harbor digest")
    if rt:
        return c
    a = c["api"]
    require(https(a["issuer"]) and isinstance(a["audience"], str) and a["audience"].strip(), "set API issuer and audience")
    for k in ("db_secret", "tls_secret", "oidc_ca_secret"):
        if k != "oidc_ca_secret" or a[k]:
            require(valid(a[k], DNS), f"configure api.{k}")
    if "authentik" in a:
        ak = a["authentik"]
        require(set(ak)=={"secretName","config"} and valid(ak["secretName"],DNS) and ak["secretName"] not in {a["db_secret"],a["tls_secret"],a["oidc_ca_secret"],c["worker_db_secret"]}, "separate introspection Secret required")
        ac=ak["config"]; clients=ac.get("clients",{}); origin=urlsplit(a["issuer"]).netloc
        require(set(ac)=={"clients","endpoint","scope","resourceClient"} and len(clients)==len(set(clients.values()))==2 and a["issuer"] in clients and all(https(u) and urlsplit(u).netloc==origin for u in [*clients,ac["endpoint"]]) and all(valid(v,r"[A-Za-z0-9._:-]{1,255}") for v in [*clients.values(),ac["scope"],ac["resourceClient"]]) and ac["resourceClient"] not in clients.values() and a["audience"] not in clients.values(), "invalid Authentik issuer/client/scope contract")
    require(a["db_secret"] != c["worker_db_secret"], "API and worker need separate DB Secrets")
    return c


def objs(c):
    repos = c["gitlab"]
    ns = c["operator_namespace"]
    addons = [dict(group=g, kind=k) for g, k in (
        ("apps.kubeblocks.io", "ClusterDefinition"), ("apps.kubeblocks.io", "ComponentDefinition"),
        ("apps.kubeblocks.io", "ComponentVersion"), ("operations.kubeblocks.io", "OpsDefinition"),
        ("parameters.kubeblocks.io", "ParamConfigRenderer"), ("parameters.kubeblocks.io", "ParametersDefinition"))]
    infra = [dict(group="apiextensions.k8s.io", kind="CustomResourceDefinition"),
             dict(group="rbac.authorization.k8s.io", kind="ClusterRole"),
             dict(group="rbac.authorization.k8s.io", kind="ClusterRoleBinding"), *addons]
    data = {"runtime": ("runtime", [ns], infra, [("", "ConfigMap"), ("", "Service"), ("", "ServiceAccount"), ("apps", "Deployment"), ("rbac.authorization.k8s.io", "Role"), ("rbac.authorization.k8s.io", "RoleBinding")])}
    if not runtime_only(c):
        data["backend"] = ("backend", [c["backend_namespace"], c["project_namespace"]], [], [("", "Service"), ("", "ServiceAccount"), ("apps", "Deployment"), ("rbac.authorization.k8s.io", "Role"), ("rbac.authorization.k8s.io", "RoleBinding")])
    def meta(name):
        return {"name": f"{PREFIX}-{name}", "namespace": c["argocd_namespace"]}
    out = {}
    for key, (repo, namespaces, cluster, scope) in data.items():
        allowed = [repos[repo]["url"]]
        if key == "runtime":
            allowed.append(repos["addons"]["url"])
        out[f"project-{key}"] = {"apiVersion": "argoproj.io/v1alpha1", "kind": "AppProject",
            "metadata": meta(key), "spec": {"sourceRepos": allowed,
            "destinations": [{"server": IN_CLUSTER, "namespace": n} for n in namespaces],
            "clusterResourceWhitelist": cluster, "namespaceResourceWhitelist": [dict(group=g,kind=k) for g,k in scope]}}
    def app(name, project, repo, path, namespace, helm=None):
        source = {"repoURL": repos[repo]["url"], "targetRevision": repos[repo]["sha"], "path": path}
        if helm:
            source["helm"] = helm
        # SSA for large CRDs, no client-side last-applied annotation. No auto/prune/delete finalizer.
        opts = ["FailOnSharedResource=true"]
        if name == "crds":
            opts.extend(["ServerSideApply=true", "ClientSideApplyMigration=false"])
        out[name] = {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
            "metadata": meta(name), "spec": {"project": f"{PREFIX}-{project}", "source": source,
            "destination": {"server": IN_CLUSTER, "namespace": namespace}, "syncPolicy": {"syncOptions": opts}}}
    def helm(values, profile=None):
        return {"skipCrds": True, "valueFiles": [profile] if profile else [], "valuesObject": values}
    app("crds", "runtime", "runtime", "deploy/crd-release", ns)
    app("operator", "runtime", "runtime", "deploy/helm", ns, helm({
        "image": {"registry": c["harbor"], "imagePullSecrets": [{"name": c["pull_secret"]}]},
        "managedNamespaces": watched(c),
        "extraEnvs": [{"name":"KUBERNETES_CLUSTER_DOMAIN","value":c["cluster_domain"]}]
    }, "values-talos-dev.yaml"))
    app("postgresql", "runtime", "addons", "addons/postgresql", ns, helm({"image":{"registry": c["harbor"]}, "clusterDomain": c["cluster_domain"]}, "values-talos-dev.yaml"))
    if runtime_only(c):
        return out
    a = c["api"]
    bn, pn = c["backend_namespace"], c["project_namespace"]
    app("backend", "backend", "backend", "charts/dbaas-control-plane", bn, helm({
        "image": c["backend_image"], "imagePullSecret": c["pull_secret"],
        "api": {"dbSecret": a["db_secret"], "tlsSecret": a["tls_secret"], "oidcCASecret": a["oidc_ca_secret"], "issuer": a["issuer"], "audience": a["audience"], **({"authentik":a["authentik"]} if "authentik" in a else {})},
        "worker": {"dbSecret": c["worker_db_secret"], "clusterId": c["cluster_id"], "namespaces": [pn]}}))
    return out


def smoke(c):
    resources = {"cpu": "500m", "memory": "512Mi"}
    db = {"apiVersion": "apps.kubeblocks.io/v1", "kind": "Cluster",
        "metadata": {"name": "pg-platform-smoke", "namespace": c["smoke_namespace"]},
        "spec": {"terminationPolicy": "Delete", "clusterDef": "postgresql", "topology": "replication",
                 "componentSpecs": [{"name": "postgresql", "componentDef": COMPONENT, "serviceVersion": VERSION,
                     "replicas": 1, "resources": {"requests": resources, "limits": resources},
                     "volumeClaimTemplates": [{"name": "data", "spec": {"storageClassName": c["storage_class"],
                         "accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "2Gi"}}}}]}]}}


    if runtime_only(c):
        db["spec"]["componentSpecs"][0].update(tls=True, issuer={"name": "UserProvided", "secretRef": {
            "namespace": c["smoke_namespace"], "name": c["smoke_tls_secret"],
            "ca": "ca.crt", "cert": "tls.crt", "key": "tls.key"}})
    return db


def offering(c, observed):
    require(not runtime_only(c), "WP1 smoke is not a tenant offering")
    want = smoke(c)
    meta, status = observed["metadata"], observed["status"]
    require(all(meta.get(k) == v for k, v in want["metadata"].items()), "not the platform smoke Cluster")
    require(not meta.get("deletionTimestamp") and status.get("phase") == "Running" and meta.get("generation", 0) > 0
            and status.get("observedGeneration") == meta["generation"], "smoke not reconciled")
    got = observed["spec"]
    require(not any(s.get("tls") or s.get("issuer") for s in got["componentSpecs"]),
            "smoke TLS identity is not portable to a tenant offering")
    for k in ("clusterDef", "topology", "componentSpecs"):
        # Compare exactly what was specified; ignore server defaults, not drift.
        def includes(w, g):
            if isinstance(w, dict):
                return isinstance(g, dict) and all(k in g and includes(v, g[k]) for k, v in w.items())
            if isinstance(w, list):
                return isinstance(g, list) and len(w) == len(g) and all(includes(x, y) for x, y in zip(w, g))
            return w == g
        require(k in got and includes(want["spec"][k], got[k]), f"smoke spec drift: {k}")
    result = {k: want["spec"][k] for k in ("clusterDef", "topology", "componentSpecs")}
    if "tenant_ca_configmap" in c:
        require(valid(c["tenant_ca_configmap"], DNS), "set project public CA ConfigMap")
        result["x-dbaas-tls"] = "instance-v1"
    return result


def tenant_revision(runtime, full, observed):
    require(runtime_only(runtime) and not runtime_only(full), "runtime -> full profile required")
    require(valid(full.get("tenant_ca_configmap"), DNS), "supply a project public CA")
    for k in ("smoke_namespace", "operator_namespace", "cluster_domain", "storage_class", "harbor"):
        require(runtime[k] == full[k], "smoke and tenant substrate differ: " + k)
    require(all(runtime["gitlab"][k] == full["gitlab"][k] for k in ("runtime", "addons")), "chart sources differ")
    want = smoke(runtime); meta = observed["metadata"]
    require(observed.get("apiVersion")==want["apiVersion"] and observed.get("kind")=="Cluster" and all(meta.get(k)==v for k,v in want["metadata"].items()) and not meta.get("deletionTimestamp"), "invalid runtime smoke identity")
    require(observed.get("status",{}).get("phase")=="Running" and meta.get("generation",0)>0 and meta["generation"]==observed["status"].get("observedGeneration"), "stale smoke")
    def includes(w,g):
        if isinstance(w,dict):return isinstance(g,dict) and all(k in g and includes(v,g[k]) for k,v in w.items())
        if isinstance(w,list):return isinstance(g,list) and len(w)==len(g) and all(includes(a,b) for a,b in zip(w,g))
        return w==g
    require(includes(want["spec"],observed["spec"]), "smoke fields or certificate binding drifted")
    # Reconstruct from the approved product template, never ingest observed defaults or a server identity.
    intent=smoke(full)["spec"]
    return {**{k:intent[k] for k in ("clusterDef","topology","componentSpecs")},"x-dbaas-tls":"instance-v1"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=pathlib.Path)
    p.add_argument("--output", type=pathlib.Path)
    p.add_argument("--offering-from", type=pathlib.Path)
    p.add_argument("--runtime-config",type=pathlib.Path,help="with --offering-from, validate the separately verified TLS smoke")
    a = p.parse_args()
    c = load(a.config)
    if a.offering_from:
        observed=json.loads(a.offering_from.read_text())
        print(json.dumps(tenant_revision(load(a.runtime_config),c,observed) if a.runtime_config else offering(c, observed)))
        return
    require(a.output is not None, "set --output")
    a.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for k, doc in {**objs(c), "smoke": smoke(c)}.items():
        (a.output / f"{k}.json").write_text(json.dumps(doc, indent=2) + "\n")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"dev configuration rejected: {exc}")
