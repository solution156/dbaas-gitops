import json,pathlib,subprocess,sys,tempfile,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
class TenantTLS(unittest.TestCase):
 def test_no_tenant_password_without_ca(self):
  c=json.loads((ROOT/'tests/config.local.json').read_text());cluster='db-40000000-0000-4000-8000-000000000001'
  with tempfile.TemporaryDirectory() as tmp:
   p=pathlib.Path(tmp)/'fixture.json'
   for have_ca in (False,True):
    if have_ca:c['tenant_ca_configmap']='tenant-public-ca'
    p.write_text(json.dumps(c))
    for script,args in [('probe.py',['tenant']),('bootstrap-reader.py',[])]:
     x=subprocess.run([sys.executable,str(ROOT/'scripts'/script),str(p),*args,'--cluster',cluster,'--credential-secret','app-login'],capture_output=True)
     if not have_ca:self.assertNotEqual(x.returncode,0);continue
     self.assertEqual(x.returncode,0,x.stderr);o=json.loads(x.stdout);job=o['items'][0] if 'items' in o else o;pod=job['spec']['template']['spec'];self.assertEqual(pod['volumes'][0]['configMap']['name'],'tenant-public-ca');self.assertEqual({i['name']:i.get('value') for i in pod['containers'][0]['env']}['PGSSLMODE'],'verify-full');self.assertFalse(pod['automountServiceAccountToken']);self.assertNotIn('tls.key',json.dumps(pod))
