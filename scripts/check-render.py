#!/usr/bin/env python3
"""Render clean checkouts using the generated Argo inputs; assert ownership and inventory."""
import argparse
import json
import pathlib
import subprocess
import tempfile

import yaml

from dev import COMPONENT, VERSION, load, objs, smoke, runtime_only, watched


def docs(s):
    return [x for x in yaml.safe_load_all(s) if x]


def check(c, root, kube_version, fixture=False):
    apps = objs(c)
    namespaces, cluster_scope, seen, refs = {}, {}, set(), set()
    names = dict(runtime="kubeblocks-runtime", addons="kubeblocks-addons")
    stages = [("crds", "runtime"), ("operator", "runtime"), ("postgresql", "addons")]
    if not runtime_only(c):
        names["backend"] = "dbaas-control-plane"
        stages.append(("backend", "backend"))
    assert set(apps) == {key for key, _ in stages} | {"project-runtime"} | ({"project-backend"} if "backend" in names else set())
    if not fixture:
        for repo, name in names.items():
            checkout = root / name
            rev = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
            status = subprocess.check_output(["git", "-C", str(checkout), "status", "--porcelain"], text=True)
            assert rev == c["gitlab"][repo]["sha"] and not status.strip(), f"not a clean pinned checkout: {name}"
    crd_path = root / names["runtime"] / apps["crds"]["spec"]["source"]["path"] / "kubeblocks_crds.yaml"
    import hashlib
    assert hashlib.sha256(crd_path.read_bytes()).hexdigest() == "95dab292d5e9c55547bae1eeddbc7ac66e9e823b36b9026f62860ef0be354885"
    crds = docs(crd_path.read_text())
    assert len(crds) == 28
    for obj in crds:
        sp = obj["spec"]
        assert obj["kind"] == "CustomResourceDefinition" and sp.get("conversion", {}).get("strategy", "None") == "None"
        cluster_scope[(sp["group"], sp["names"]["kind"])] = sp["scope"] == "Cluster"
    cl = next(x for x in crds if x["metadata"]["name"] == "clusters.apps.kubeblocks.io")
    assert any(x["name"] == "v1" and x["served"] and x["storage"] for x in cl["spec"]["versions"])
    assert smoke(c)["spec"]["componentSpecs"][0]["componentDef"] == COMPONENT
    builtin_cluster = {"ClusterRole", "ClusterRoleBinding", "CustomResourceDefinition"}
    forbidden = {"Cluster", "StorageProvider", "ActionSet", "BackupPolicyTemplate", "Addon", "Secret", "Job"}
    for key, repo in stages:
        app = apps[key]
        spec = app["spec"]
        assert "automated" not in spec["syncPolicy"] and "finalizers" not in app["metadata"]
        src, ns = spec["source"], spec["destination"]["namespace"]
        path = root / names[repo] / src["path"]
        helm = src.get("helm")
        if helm:
            with tempfile.TemporaryDirectory() as tmp:
                value = pathlib.Path(tmp) / "values.json"
                value.write_text(json.dumps(helm["valuesObject"]))
                flags = ["-n", ns, "--kube-version", kube_version]
                for x in helm["valueFiles"]:
                    flags.extend(["-f", str(path / x)])
                flags.extend(["-f", str(value)])
                subprocess.run(["helm", "lint", str(path), *flags], check=True)
                args = ["helm", "template", app["metadata"]["name"], str(path), *flags, "--skip-crds"]
                rendered = subprocess.check_output(args, text=True)
                assert rendered == subprocess.check_output(args, text=True), "non-deterministic render"
                objects = docs(rendered)
        else:
            objects = crds
        project = apps["project-" + ("backend" if key == "backend" else "runtime")]["spec"]
        for obj in objects:
            md = obj["metadata"]
            k = obj["kind"]
            g = obj["apiVersion"].partition("/")[0] if "/" in obj["apiVersion"] else ""
            is_cluster = k in builtin_cluster or cluster_scope.get((g, k), False)
            ident = (g, k, "" if is_cluster else md.get("namespace", ns), md["name"])
            assert ident not in seen, f"duplicate ownership: {ident}"
            seen.add(ident)
            assert {"group": g, "kind": k} in project["clusterResourceWhitelist" if is_cluster else "namespaceResourceWhitelist"], ident
            if not is_cluster:
                assert ident[2] in {x["namespace"] for x in project["destinations"]}, ident
            assert k not in forbidden and (k != "CustomResourceDefinition" or key == "crds"), ident
            assert "helm.sh/hook" not in md.get("annotations", {}), ident
            if k == "ComponentDefinition":
                assert md["name"] == COMPONENT and obj["spec"]["serviceVersion"] == VERSION
                namespaces["component"] = md["name"]
            if k == "ComponentVersion":
                assert [r["serviceVersion"] for r in obj["spec"]["releases"]] == [VERSION]
                refs.update(obj["spec"]["releases"][0]["images"].values())
            if k == "Deployment":
                ps = obj["spec"]["template"]["spec"]
                for container in ps.get("initContainers", []) + ps["containers"]:
                    refs.add(container["image"])
                    refs.update(e["value"] for e in container.get("env", []) if e["name"] == "KUBEBLOCKS_TOOLS_IMAGE")
                assert ps["imagePullSecrets"] == [{"name": c["pull_secret"]}]
                if key == "operator":
                    args = ps["containers"][0]["args"]
                    assert "--extensions=false" in args and f"--managed-namespaces={watched(c)}" in args
            if k == "ConfigMap":
                assert len(json.dumps(obj).encode()) < 256 * 1024, f"client-side apply oversized: {ident}"
        print(f"{key}: {len(objects)} resources")
    assert namespaces["component"] == COMPONENT
    upstream = json.loads((pathlib.Path(__file__).resolve().parents[1] / "environments/dev/upstream-images.json").read_text())
    expected = {c["harbor"] + "/" + ref.split("/", 1)[1] for ref in upstream}
    if not runtime_only(c):
        expected.add(c["backend_image"])
    assert refs == expected, f"unexpected/missing refs: {refs ^ expected}"
    return sorted(refs | {c["client_image"]})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=pathlib.Path)
    p.add_argument("checkouts", type=pathlib.Path)
    p.add_argument("--kube-version", required=True)
    p.add_argument("--image-list", type=pathlib.Path)
    p.add_argument("--fixture", action="store_true", help="offline test fixture only; not deployment evidence")
    a = p.parse_args()
    refs = check(load(a.config), a.checkouts, a.kube_version, a.fixture)
    text = "\n".join(refs) + "\n"
    if a.image_list:
        a.image_list.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
