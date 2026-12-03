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


def load(path):
    c = json.loads(path.read_text())
    keys = ("argocd_namespace", "operator_namespace", "smoke_namespace", "project_namespace", "backend_namespace")
    for k in keys:
        require(valid(c[k], LABEL), f"configure {k}")
    require(len({c[k] for k in keys}) == len(keys), "use five distinct namespaces")
    require(not any(c[k] in {"default", "kube-system", "kube-public", "kube-node-lease"} for k in keys[1:]), "reserved Kubernetes namespace")
    require(valid(c["cluster_domain"], DNS), "set cluster_domain")
    require(valid(c["cluster_id"], r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"), "set cluster_id UUID")
    require(valid(c["harbor"], rf"{DNS}(?::[1-9][0-9]{{0,4}})?") and c["harbor"] not in {"docker.io", "ghcr.io", "quay.io"}, "set internal Harbor host")
    for k in ("storage_class", "pull_secret", "worker_db_secret"):
        require(valid(c[k], DNS), f"configure {k}")
    urls = []
    for key, name in (("runtime", "kubeblocks-runtime"), ("addons", "kubeblocks-addons"), ("backend", "dbaas-control-plane")):
        r = c["gitlab"][key]
        require(https(r["url"]) and urlsplit(r["url"]).hostname not in {"github.com", "gitlab.com"}
                and valid(urlsplit(r["url"]).path, rf"/(?:[\w.-]+/)+{name}[.]git"), f"set the exact internal GitLab URL for {key}")
        require(valid(r["sha"], r"[a-f0-9]{40}"), f"pin {key} to full Git SHA")
        urls.append(r["url"])
    require(len({urlsplit(u).netloc for u in urls}) == 1, "use same GitLab instance")
    for k in ("backend_image", "client_image"):
        require(valid(c[k], re.escape(c["harbor"]) + r"/[a-z0-9][a-z0-9._/-]*@sha256:[a-f0-9]{64}"), f"pin {k} to Harbor digest")
    a = c["api"]
    require(https(a["issuer"]) and isinstance(a["audience"], str) and a["audience"].strip(), "set API issuer and audience")
    for k in ("db_secret", "tls_secret", "oidc_ca_secret"):
        if k != "oidc_ca_secret" or a[k]:
            require(valid(a[k], DNS), f"configure api.{k}")
    require(a["db_secret"] != c["worker_db_secret"], "API and worker need separate DB Secrets")
    return c


def objs(c):
    repos = c["gitlab"]
    ns = c["operator_namespace"]
    bn, pn = c["backend_namespace"], c["project_namespace"]
    addons = [dict(group=g, kind=k) for g, k in (
        ("apps.kubeblocks.io", "ClusterDefinition"), ("apps.kubeblocks.io", "ComponentDefinition"),
        ("apps.kubeblocks.io", "ComponentVersion"), ("operations.kubeblocks.io", "OpsDefinition"),
        ("parameters.kubeblocks.io", "ParamConfigRenderer"), ("parameters.kubeblocks.io", "ParametersDefinition"))]
    infra = [dict(group="apiextensions.k8s.io", kind="CustomResourceDefinition"),
             dict(group="rbac.authorization.k8s.io", kind="ClusterRole"),
             dict(group="rbac.authorization.k8s.io", kind="ClusterRoleBinding"), *addons]
    data = {"runtime": ("runtime", [ns], infra, [("", "ConfigMap"), ("", "Service"), ("", "ServiceAccount"), ("apps", "Deployment"), ("rbac.authorization.k8s.io", "Role"), ("rbac.authorization.k8s.io", "RoleBinding")]),
            "backend": ("backend", [bn, pn], [], [("", "Service"), ("", "ServiceAccount"), ("apps", "Deployment"), ("rbac.authorization.k8s.io", "Role"), ("rbac.authorization.k8s.io", "RoleBinding")])}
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
            opts.extend(["ServerSideApply=true", "DisableClientSideApplyMigration=true", "ClientSideApplyMigration=false"])
        out[name] = {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
            "metadata": meta(name), "spec": {"project": f"{PREFIX}-{project}", "source": source,
            "destination": {"server": IN_CLUSTER, "namespace": namespace}, "syncPolicy": {"syncOptions": opts}}}
    def helm(values, profile=None):
        return {"skipCrds": True, "valueFiles": [profile] if profile else [], "valuesObject": values}
    app("crds", "runtime", "runtime", "deploy/crd-release", ns)
    app("operator", "runtime", "runtime", "deploy/helm", ns, helm({
        "image": {"registry": c["harbor"], "imagePullSecrets": [{"name": c["pull_secret"]}]},
        "managedNamespaces": f'{c["smoke_namespace"]},{pn}',
        "extraEnvs": [{"name":"KUBERNETES_CLUSTER_DOMAIN","value":c["cluster_domain"]}]
    }, "values-talos-dev.yaml"))
    app("postgresql", "runtime", "addons", "addons/postgresql", ns, helm({"image":{"registry": c["harbor"]}, "clusterDomain": c["cluster_domain"]}, "values-talos-dev.yaml"))
    a = c["api"]
    app("backend", "backend", "backend", "charts/dbaas-control-plane", bn, helm({
        "image": c["backend_image"], "imagePullSecret": c["pull_secret"],
        "api": {"dbSecret": a["db_secret"], "tlsSecret": a["tls_secret"], "oidcCASecret": a["oidc_ca_secret"], "issuer": a["issuer"], "audience": a["audience"]},
        "worker": {"dbSecret": c["worker_db_secret"], "clusterId": c["cluster_id"], "namespaces": [pn]}}))
    return out


def smoke(c):
    resources = {"cpu": "500m", "memory": "512Mi"}
    return {"apiVersion": "apps.kubeblocks.io/v1", "kind": "Cluster",
        "metadata": {"name": "pg-platform-smoke", "namespace": c["smoke_namespace"]},
        "spec": {"terminationPolicy": "Delete", "clusterDef": "postgresql", "topology": "replication",
                 "componentSpecs": [{"name": "postgresql", "componentDef": COMPONENT, "serviceVersion": VERSION,
                     "replicas": 1, "resources": {"requests": resources, "limits": resources},
                     "volumeClaimTemplates": [{"name": "data", "spec": {"storageClassName": c["storage_class"],
                         "accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "2Gi"}}}}]}]}}


def offering(c, observed):
    want = smoke(c)
    meta, status = observed["metadata"], observed["status"]
    require(all(meta.get(k) == v for k, v in want["metadata"].items()), "not the platform smoke Cluster")
    require(not meta.get("deletionTimestamp") and status.get("phase") == "Running" and meta.get("generation", 0) > 0
            and status.get("observedGeneration") == meta["generation"], "smoke not reconciled")
    got = observed["spec"]
    for k in ("clusterDef", "topology", "componentSpecs"):
        # Compare exactly what was specified; ignore server defaults, not drift.
        def includes(w, g):
            if isinstance(w, dict):
                return isinstance(g, dict) and all(k in g and includes(v, g[k]) for k, v in w.items())
            if isinstance(w, list):
                return isinstance(g, list) and len(w) == len(g) and all(includes(x, y) for x, y in zip(w, g))
            return w == g
        require(k in got and includes(want["spec"][k], got[k]), f"smoke spec drift: {k}")
    return {k: want["spec"][k] for k in ("clusterDef", "topology", "componentSpecs")}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=pathlib.Path)
    p.add_argument("--output", type=pathlib.Path)
    p.add_argument("--offering-from", type=pathlib.Path)
    a = p.parse_args()
    c = load(a.config)
    if a.offering_from:
        print(json.dumps(offering(c, json.loads(a.offering_from.read_text()))))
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
