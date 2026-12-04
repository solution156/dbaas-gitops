import pathlib,sys,json,copy,unittest,importlib
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'scripts'));dev=importlib.import_module('dev')
class Promotion(unittest.TestCase):
 def test_tls_smoke_to_separate_instance_identity_only(self):
  full=json.loads((ROOT/'tests/config.local.json').read_text());full['tenant_ca_configmap']='project-ca';rt={**full,'profile':'runtime','smoke_tls_secret':'fixture-smoke-tls','smoke_ca_configmap':'smoke-ca'};v=dev.smoke(rt);v['status']={'phase':'Running','observedGeneration':9};v['metadata']['generation']=9;v['spec']['componentSpecs'][0]['unowned']='not-product';out=dev.tenant_revision(rt,full,v);self.assertEqual(out['x-dbaas-tls'],'instance-v1');self.assertNotIn('fixture-smoke-tls',json.dumps(out));self.assertNotIn('unowned',json.dumps(out));v['spec']['componentSpecs'][0]['issuer']['secretRef']['namespace']='wrong';self.assertRaises(ValueError,dev.tenant_revision,rt,full,v)
