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

    def runtime_config(self):
        c = copy.deepcopy(self.c)
        for key in ('project_namespace', 'backend_namespace', 'backend_image', 'api', 'worker_db_secret', 'cluster_id'):
            del c[key]
        del c['gitlab']['backend']
        return dict(c, profile='runtime', smoke_tls_secret='pg-server-tls', smoke_ca_configmap='pg-client-ca')

    def test_runtime_without_backend(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / 'runtime.json'
            path.write_text(json.dumps(self.runtime_config()))
            # The actual CLI must work without any backend, tenant or IdP configuration.
            out = pathlib.Path(d) / 'out'
            r = subprocess.run([sys.executable, ROOT/'scripts/dev.py', path, '--output', out], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual({f.stem for f in out.iterdir()}, {'project-runtime','crds','operator','postgresql','smoke'})
            rt = load(path)
            apps = objs(rt)
            self.assertEqual(apps['operator']['spec']['source']['helm']['valuesObject']['managedNamespaces'], rt['smoke_namespace'])
            for key in ('crds','operator','postgresql'):
                self.assertEqual(apps[key]['metadata'], objs(self.c)[key]['metadata'])
                self.assertNotIn('automated', apps[key]['spec']['syncPolicy'])
            self.assertEqual(smoke(rt)['spec']['componentSpecs'][0]['issuer']['secretRef']['namespace'], rt['smoke_namespace'])
            with self.assertRaises(ValueError):
                offering(rt, {})  # never publish a smoke-only certificate reference
            for bad in (dict(rt, profile='typo'), dict(rt, api={}), dict(rt, gitlab=self.c['gitlab'])):
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    load(path)

    def test_runtime_reject_ambiguous_registry_and_cross_namespace_tls_reuse(self):
        rt = self.runtime_config()
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / 'bad.json'
            for host in ('harbor', 'docker.io:443'):
                path.write_text(json.dumps(dict(rt, harbor=host, client_image=rt['client_image'].replace(rt['harbor'], host))))
                with self.assertRaises(ValueError):
                    load(path)
        observed = smoke(rt)
        observed['metadata']['generation'] = 1
        observed['status'] = {'phase':'Running', 'observedGeneration':1}
        with self.assertRaises(ValueError):
            offering(self.c, observed)  # full profile must not drop or inherit smoke-specific TLS

    def test_runtime_harbor_plan_is_offline_and_locked(self):
        with tempfile.TemporaryDirectory() as d:
            rt = self.runtime_config()
            path = pathlib.Path(d) / 'runtime.json'
            path.write_text(json.dumps(rt))
            run = subprocess.run([sys.executable, ROOT/'scripts/check-harbor.py', path, '--plan'], text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            plan = json.loads(run.stdout)
            upstream = json.loads((ROOT/'environments/dev/upstream-images.json').read_text())
            expected = {rt['harbor'] + '/' + k.split('/',1)[1]:v for k,v in upstream.items()}
            expected[rt['client_image']] = rt['client_image'].split('@')[1]
            self.assertEqual(plan, expected)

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

    def test_runtime_smoke_uses_application_role_and_verified_ca(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / 'runtime.json'
            p.write_text(json.dumps(self.runtime_config()))
            def run(script, *args):
                return subprocess.run([sys.executable, ROOT/'scripts'/script, p, *args], capture_output=True, text=True)
            self.assertNotEqual(run('probe.py','smoke').returncode, 0)
            self.assertNotEqual(run('probe.py','smoke','--credential-secret','pg-platform-smoke-postgresql-account-postgres').returncode, 0)
            for script, args in [('probe.py', ['smoke']), ('bootstrap-reader.py', ['--cluster','pg-platform-smoke'])]:
                result = run(script, *args, '--credential-secret','smoke-reader')
                self.assertEqual(result.returncode, 0, result.stderr)
                obj = json.loads(result.stdout)
                job = obj['items'][-1] if obj['kind'] == 'List' else obj
                self.assertEqual(job['metadata']['namespace'], self.c['smoke_namespace'])
                pod = job['spec']['template']['spec']
                ctr = pod['containers'][0]
                self.assertEqual(next(e['value'] for e in ctr['env'] if e['name']=='PGSSLMODE'), 'verify-full')
                self.assertEqual(pod['volumes'][0]['configMap']['name'], 'pg-client-ca')
                if script == 'probe.py':
                    self.assertNotIn('account-postgres', result.stdout)
                    self.assertIn('rolsuper', ctr['args'][0])
                    self.assertIn('SELECT 1', ctr['args'][0])

    def test_cluster_preflight_scopes_namespaces_by_profile(self):
        # Stop at first kubectl call; no kubeconfig, network, or cluster is used.
        import os
        with tempfile.TemporaryDirectory() as d:
            stub = pathlib.Path(d) / 'kubectl'
            stub.write_text('#!/bin/sh\nexit 73\n')
            stub.chmod(0o700)
            env = dict(PATH=d+':'+os.defpath, DEV_CONTEXT='fixture', ARGO_NS='argo', KB_NS='operator',
                       SMOKE_NS='smoke', STORAGE_CLASS='test', PULL_SECRET='pull')
            cmd = ['bash', str(ROOT/'scripts/check-cluster.sh')]
            self.assertEqual(subprocess.run(cmd+['--runtime-only'], env=env, capture_output=True).returncode, 73)
            self.assertNotEqual(subprocess.run(cmd, env=env, capture_output=True).returncode, 73)
            self.assertNotEqual(subprocess.run(cmd+['--bad'], env=env, capture_output=True).returncode, 73)

    def test_sql_client_holds_only_secret_references(self):
        commands = [("probe.py", ["preflight"]), ("probe.py", ["smoke"]), ("probe.py", ["tenant", "--cluster", "db-12345678-1234-4234-8234-123456789abc", "--credential-secret", "reader"]), ("bootstrap-reader.py", ["--cluster", "db-12345678-1234-4234-8234-123456789abc", "--credential-secret", "reader"])]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        tenant = pathlib.Path(temp.name) / "tenant.json"
        tenant.write_text(json.dumps({**self.c, "tenant_ca_configmap": "fixture-tenant-ca"}))
        for script, args in commands:
            config = tenant if script == "bootstrap-reader.py" or args[0] == "tenant" else self.path
            obj = json.loads(subprocess.check_output([sys.executable, str(ROOT/"scripts"/script), str(config), *args]))
            job = obj["items"][-1] if obj["kind"] == "List" else obj
            pod = job["spec"]["template"]["spec"]
            self.assertFalse(pod["automountServiceAccountToken"])
            for env in pod["containers"][0]["env"]:
                if "PASSWORD" in env["name"]:
                    self.assertIn("secretKeyRef", env["valueFrom"])


if __name__ == "__main__":
    unittest.main()
