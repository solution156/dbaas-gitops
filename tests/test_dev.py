import copy
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from dev import load, objs, smoke, offering  # pyright: ignore[reportMissingImports]


class DevTest(unittest.TestCase):
    def setUp(self):
        self.path = ROOT / "tests/config.local.json"
        self.c = load(self.path)

    def test_reject_unconfigured_and_unsafe_inputs(self):
        with self.assertRaises(ValueError):
            load(ROOT / "environments/dev/config.example.json")
        for field, v in {"project_namespace":"kube-system", "backend_image":"docker.io/dev/api:latest", "harbor":"docker.io"}.items():
            with self.subTest(field=field), tempfile.TemporaryDirectory() as d:
                path = pathlib.Path(d) / "bad.json"
                path.write_text(json.dumps({**self.c, field:v}))
                with self.assertRaises(ValueError):
                    load(path)

    def test_manual_no_cluster_ownership_for_backend(self):
        apps = objs(self.c)
        self.assertEqual(len([x for x in apps.values() if x["kind"] == "Application"]),4)
        self.assertEqual(apps["project-backend"]["spec"]["clusterResourceWhitelist"], [])
        self.assertNotIn("helm", apps["crds"]["spec"]["source"])
        self.assertTrue(all("automated" not in x["spec"].get("syncPolicy", {}) for x in apps.values()))

    def test_refuse_catalog_from_unreconciled_or_drifted(self):
        obs = smoke(self.c)
        obs["metadata"]["generation"] = 2
        obs["status"] = {"phase":"Running","observedGeneration":1}
        with self.assertRaises(ValueError):
            offering(self.c, obs)
        obs["status"]["observedGeneration"] = 2
        good = offering(self.c, obs)
        self.assertNotIn("terminationPolicy", good)
        bad = copy.deepcopy(obs)
        bad["spec"]["componentSpecs"][0]["serviceVersion"] = "18.1.0"
        with self.assertRaises(ValueError):
            offering(self.c, bad)

    def test_sql_client_holds_only_secret_references(self):
        commands = [("probe.py", ["preflight"]), ("probe.py", ["smoke"]), ("probe.py", ["tenant", "--cluster", "db-12345678-1234-4234-8234-123456789abc", "--credential-secret", "reader"]), ("bootstrap-reader.py", ["--cluster", "db-12345678-1234-4234-8234-123456789abc", "--credential-secret", "reader"])]
        for script, args in commands:
            obj = json.loads(subprocess.check_output([sys.executable, str(ROOT/"scripts"/script), str(self.path), *args]))
            job = obj["items"][-1] if obj["kind"] == "List" else obj
            pod = job["spec"]["template"]["spec"]
            self.assertFalse(pod["automountServiceAccountToken"])
            for env in pod["containers"][0]["env"]:
                if "PASSWORD" in env["name"]:
                    self.assertIn("secretKeyRef", env["valueFrom"])


if __name__ == "__main__":
    unittest.main()
