import hashlib,json,pathlib,sys,tempfile,unittest,importlib
from typing import Any
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'release'));q=importlib.import_module('qualify')
class Staging(unittest.TestCase):
 def test_full_fixture_then_refuse_different_bytes_or_missing_supply_chain(self):
  with tempfile.TemporaryDirectory() as td:
   d=pathlib.Path(td);inv='1'*64;sub='sha256:'+'2'*64;b={'mode':'candidate','images':{'fixture':sub},'charts':{}};rec:dict[str,Any]=dict(inventorySHA256=inv,environment='staging',site='fixture',approvedBy='fixture-reviewer',gates={},artifacts={sub:{}})
   def report(name,data):p=d/name;p.write_text(json.dumps(data));return {'report':name,'sha256':q.sha(p)}
   for name in q.GATES:rec['gates'][name]=dict(status='PASS',**report(name+'.json',dict(gate=name,status='PASS',site='fixture',inventorySHA256=inv,evidenceId='fixture',owner='fixture',observedAt='fixture')))
   for k in ['sbom','provenance','signatureVerification','policyScan','licenseReview','registryReceipt']:
    raw=d/(k+'.raw');raw.write_text('fixture only:'+k);rec['artifacts'][sub][k]=report(k+'.json',dict(subject=sub,kind=k,result='PASS',verifier='fixture',policyRef='fixture',artifactPath=raw.name,artifactSHA256=q.sha(raw)))
   q.validate_gates(b,rec,inv,d);self.assertRaises(ValueError,q.validate_gates,b,rec,'3'*64,d);(d/'sbom.raw').write_text('changed');self.assertRaises(ValueError,q.validate_gates,b,rec,inv,d);del rec['artifacts'][sub]['sbom'];self.assertRaises(ValueError,q.validate_gates,b,rec,inv,d)
