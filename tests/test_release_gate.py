import pathlib,sys,tempfile,subprocess,unittest,hashlib,json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'release'))
class Gate(unittest.TestCase):
 def test_mutation_or_review_cannot_promote(self):
  import importlib
  q=importlib.import_module('qualify')
  with tempfile.TemporaryDirectory() as t:
   d=pathlib.Path(t);f=d/'x';f.write_text('approved');spec={'files':{'x':hashlib.sha256(f.read_bytes()).hexdigest()},'mode':'review'};q.verify_files(d,spec);self.assertRaises(ValueError,q.validate_gates,spec,{},'0'*64,d);f.write_text('changed');self.assertRaises(ValueError,q.verify_files,d,spec);self.assertRaises(ValueError,q.verify_files,d,{'files':{'../x':'a'*64}})
