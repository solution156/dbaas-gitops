import copy, multiprocessing, os, pathlib, subprocess, tempfile, unittest, yaml
import sys
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import update_pilot_fixture as upd

def update_one(target,version,image,queue):
 try:
  upd.apply(target,'0.1.0',version,image,'c'*64);queue.put('updated')
 except ValueError:queue.put('stale')

class GitOpsFixtureTests(unittest.TestCase):
 def test_parent_tracks_child_directory_and_no_auto_prune(self):
  parent=yaml.safe_load((ROOT/'argocd/bootstrap/parent.example.yaml').read_text())
  child=yaml.safe_load((ROOT/'argocd/apps/dev/application.yaml').read_text())
  self.assertEqual(parent['spec']['source']['path'],'argocd/apps/dev')
  for x in (parent,child):
   policy=x['spec'].get('syncPolicy',{})
   self.assertNotIn('automated',policy)
   self.assertIn('Prune=false',policy.get('syncOptions',[]))
  self.assertEqual(child['spec']['source']['chart'],'dbaas-platform')
 def test_atomic_revision_and_image_update_and_unchanged_remainder(self):
  p=ROOT/'argocd/apps/dev/application.yaml';doc=yaml.safe_load(p.read_text());old=copy.deepcopy(doc)
  image='registry.invalid/example/worker@sha256:'+'b'*64
  new=upd.mutate(doc,old['spec']['source']['targetRevision'],'0.1.1',image,'c'*64)
  source=new['spec']['source'];self.assertEqual(source['targetRevision'],'0.1.1');self.assertEqual(source['helm']['valuesObject']['clusterWorker']['image'],image)
  source['targetRevision']=old['spec']['source']['targetRevision'];source['helm']['valuesObject']['clusterWorker']['image']=old['spec']['source']['helm']['valuesObject']['clusterWorker']['image'];new['metadata']['annotations']=old['metadata']['annotations']
  self.assertEqual(new,old)
 def test_stale_and_invalid_requests_rejected(self):
  doc=yaml.safe_load((ROOT/'argocd/apps/dev/application.yaml').read_text())
  for old,new,image,digest in [('stale','0.1.1','registry.invalid/example/worker@sha256:'+'b'*64,'c'*64),('0.1.0','main','registry.invalid/example/worker@sha256:'+'b'*64,'c'*64),('0.1.0','0.1.1','registry.invalid/example/worker:latest','c'*64)]:
   with self.subTest(new=new,image=image):
    with self.assertRaises(ValueError):upd.mutate(copy.deepcopy(doc),old,new,image,digest)
 def test_file_replacement_is_one_yaml_not_two(self):
  source=ROOT/'argocd/apps/dev/application.yaml'
  with tempfile.TemporaryDirectory() as d:
   target=pathlib.Path(d)/'application.yaml';target.write_bytes(source.read_bytes())
   before=target.read_bytes();upd.apply(target,'0.1.0','0.1.1','registry.invalid/example/worker@sha256:'+'b'*64,'c'*64)
   result=yaml.safe_load(target.read_text());self.assertEqual(result['spec']['source']['targetRevision'],'0.1.1');self.assertTrue(result['spec']['source']['helm']['valuesObject']['clusterWorker']['image'].endswith('b'*64))
   target.write_bytes(before);self.assertEqual(target.read_bytes(),before) # file-level fixture, not git revert
 def test_child_values_render_b_from_one_local_chart_artifact(self):
  parent=yaml.safe_load((ROOT/'argocd/bootstrap/parent.example.yaml').read_text())
  child_path=ROOT/parent['spec']['source']['path']/'application.yaml'
  child=yaml.safe_load(child_path.read_text())
  image='registry.invalid/example/worker@sha256:'+'b'*64
  child=upd.mutate(child,'0.1.0','0.1.1',image,'c'*64)
  with tempfile.TemporaryDirectory() as d:
   chart=pathlib.Path(os.environ.get('DBAAS_PLATFORM_CHART',str(ROOT.parent/'platform-chart')))
   subprocess.run(['helm','package',str(chart),'--version',child['spec']['source']['targetRevision'],'--destination',d],check=True,stdout=subprocess.PIPE,text=True)
   packages=list(pathlib.Path(d).glob('*.tgz'));self.assertEqual(len(packages),1)
   values=pathlib.Path(d)/'values.yaml';values.write_text(yaml.safe_dump(child['spec']['source']['helm']['valuesObject']))
   raw=subprocess.check_output(['helm','template','platform',str(packages[0]),'-n','dbaas-system','-f',str(values)],text=True)
   objects=[x for x in yaml.safe_load_all(raw) if x]
   workers=[c for x in objects if x.get('kind')=='Deployment' for c in x['spec']['template']['spec'].get('containers',[]) if c.get('name')=='worker']
   self.assertEqual(len(workers),1);self.assertEqual(workers[0]['image'],image)
 def test_concurrent_stale_update_cannot_overwrite(self):
  source=ROOT/'argocd/apps/dev/application.yaml'
  with tempfile.TemporaryDirectory() as d:
   target=pathlib.Path(d)/'application.yaml';target.write_bytes(source.read_bytes());queue=multiprocessing.Queue()
   processes=[multiprocessing.Process(target=update_one,args=(target,version,'registry.invalid/example/worker@sha256:'+char*64,queue)) for version,char in [('0.1.1','b'),('0.1.2','c')]]
   for p in processes:p.start()
   for p in processes:p.join(10);self.assertEqual(p.exitcode,0)
   self.assertCountEqual([queue.get(timeout=2),queue.get(timeout=2)],['updated','stale'])
   final=yaml.safe_load(target.read_text());version=final['spec']['source']['targetRevision'];image=final['spec']['source']['helm']['valuesObject']['clusterWorker']['image']
   self.assertIn((version,image[-1]),[('0.1.1','b'),('0.1.2','c')])

if __name__=='__main__':unittest.main()
