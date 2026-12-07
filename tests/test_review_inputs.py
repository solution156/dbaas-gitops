import hashlib,json,pathlib,subprocess,sys,tempfile,unittest
from copy import deepcopy
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'release'))
from review_inputs import copy_review_inputs

def h(data):return hashlib.sha256(data).hexdigest()
def elf(name='api'):
 paths={'api':b'github.com/solution156/dbaas-control-plane/cmd/api','worker':b'dbaas.local/cluster-worker/cmd/worker'}
 return b'\x7fELF\x02\x01\x01'+bytes(9)+b'\x02\x00\x3e\x00'+bytes(32)+b'path\t'+paths[name]+b'\n'
class ReviewInputTest(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.r=pathlib.Path(self.temp.name);self.inp=self.r/'input';self.inp.mkdir()
  identity={'version':'0.1.0-local','commit':'a'*40,'patchSha256':'b'*64}
  catalog=b'{"schemaVersion":1,"code":"postgresql-dev@1"}\n';(self.inp/'catalog.json').write_bytes(catalog)
  self.m={'schema':'dbaas-review-inputs/v1','catalog':{'commit':'c'*40,'revision':'postgresql-dev@1','path':'catalog.json','sha256':h(catalog)},'api':dict(identity,path='api',sha256=h(elf('api'))),'worker':dict(identity,path='worker',sha256=h(elf('worker')))}
  for n in ('api','worker'):(self.inp/n).write_bytes(elf(n))
  for n in ('portal','admin'):
   html=b'<script type="module" src="./assets/main.js"></script><link rel="stylesheet" href="./assets/style.css">';js=b'console.log("test")';css=b'@font-face{src:url(./geist.woff2)}';font=b'fontbytes'
   files={'index.html':html,'assets/main.js':js,'assets/style.css':css,'assets/geist.woff2':font}
   for path,data in files.items():p=self.inp/n/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
   notices={}
   for filename in ('ATTRIBUTION.md','LICENSE.upstream'):
    content=('synthetic '+filename).encode();source=self.inp/(n+'-notices')/filename;source.parent.mkdir(exist_ok=True);source.write_bytes(content);notices[filename]={'path':source.relative_to(self.inp).as_posix(),'sha256':h(content)}
   self.m[n]=dict(identity,directory=n,files={path:h(data) for path,data in files.items()},notices=notices)
  self.path=self.inp/'manifest.json';self.write()
 def write(self):self.path.write_text(json.dumps(self.m))
 def copy(self):return copy_review_inputs(self.path,self.r/'out')
 def test_exact_manifest_materializes_executable_binaries_and_web(self):
  bom=self.copy();self.assertEqual(bom['api']['sha256'],self.m['api']['sha256']);self.assertNotIn('path',bom['api']);self.assertNotIn('path',bom['catalog']);self.assertEqual((self.r/'out/catalog/revision.json').read_bytes(),(self.inp/'catalog.json').read_bytes());self.assertEqual((self.r/'out/backend/web/portal/assets/main.js').read_bytes(),b'console.log("test")');self.assertEqual((self.r/'out/backend/bin/worker').stat().st_mode & 0o777,0o755);self.assertTrue((self.r/'out/backend/notices/portal/LICENSE.upstream').is_file())
 def test_wrong_catalog_hash_rejected(self):
  (self.inp/'catalog.json').write_text('{}')
  with self.assertRaisesRegex(ValueError,'hash'):self.copy()
 def test_missing_notice_rejected(self):
  (self.inp/'portal-notices/LICENSE.upstream').unlink()
  with self.assertRaisesRegex(ValueError,'missing'):self.copy()
 def test_tampered_binary_rejected(self):
  (self.inp/'worker').write_bytes(elf('worker')+b'x')
  with self.assertRaisesRegex(ValueError,'hash'):self.copy()
 def test_tampered_ui_rejected(self):
  (self.inp/'portal/assets/main.js').write_text('changed')
  with self.assertRaisesRegex(ValueError,'hash'):self.copy()
 def test_missing_and_unlisted_files_rejected(self):
  (self.inp/'portal/assets/main.js').unlink()
  with self.assertRaises(ValueError):self.copy()
  (self.inp/'portal/assets/main.js').write_bytes(b'console.log("test")');(self.inp/'portal/assets/extra.js').touch()
  with self.assertRaisesRegex(ValueError,'inventory'):self.copy()
 def test_missing_html_and_css_asset_rejected(self):
  for path in ('assets/main.js','assets/geist.woff2'):
   with self.subTest(path=path):
    entry=deepcopy(self.m['portal']['files']);del self.m['portal']['files'][path];(self.inp/'portal'/path).unlink();self.write()
    with self.assertRaisesRegex(ValueError,'referenced'):self.copy()
    data=b'console.log("test")' if path.endswith('.js') else b'fontbytes';(self.inp/'portal'/path).write_bytes(data);self.m['portal']['files']=entry
 def test_symlink_and_path_escape_rejected(self):
  (self.inp/'api').unlink();(self.inp/'api').symlink_to(self.inp/'worker')
  with self.assertRaisesRegex(ValueError,'symlink'):self.copy()
  (self.inp/'api').unlink();(self.inp/'api').write_bytes(elf());self.m['worker']['path']='../escape';self.write()
  with self.assertRaisesRegex(ValueError,'path'):self.copy()
 def test_invalid_binary_and_source_identity_rejected(self):
  (self.inp/'api').write_bytes(b'not a binary');self.m['api']['sha256']=h(b'not a binary');self.write()
  with self.assertRaisesRegex(ValueError,'ELF'):self.copy()
  (self.inp/'api').write_bytes(elf());self.m['api']['sha256']=h(elf());self.m['api']['commit']='abc';self.write()
  with self.assertRaisesRegex(ValueError,'commit'):self.copy()
 def test_swapped_worker_with_matching_hash_rejected(self):
  (self.inp/'worker').write_bytes(elf('api'));self.m['worker']['sha256']=h(elf('api'));self.write()
  with self.assertRaisesRegex(ValueError,'entrypoint'):self.copy()
 def test_duplicate_json_key_rejected(self):
  self.path.write_text('{"schema":"one","schema":"two"}')
  with self.assertRaisesRegex(ValueError,'duplicate'):self.copy()
 def test_candidate_mode_rejects_review_inputs_before_reading_site_config(self):
  cmd=['/usr/bin/python3','-B','release/assemble.py','/missing/site.json',str(self.r),str(self.r/'bundle'),'--kube-version','1.32.0','--review-inputs',str(self.path)]
  p=subprocess.run(cmd,capture_output=True,text=True,cwd=ROOT)
  self.assertNotEqual(p.returncode,0);self.assertIn('review-only',p.stderr);self.assertFalse((self.r/'bundle').exists())
if __name__=='__main__':unittest.main()
