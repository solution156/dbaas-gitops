import gzip
import importlib
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
assemble = importlib.import_module('assemble')
pin = importlib.import_module('pin_images').pin


class Package(unittest.TestCase):
    def test_supported_web_payload(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ['admin', 'portal', 'portal-preview']:
                (root/'web'/name).mkdir(parents=True)
                for filename in ['index.html','config.example.json']:
                    (root/'web'/name/filename).touch()
            for filename in ['app.mjs','client.mjs','site.css']:
                (root/'web'/filename).touch()
            out = root/'out'
            assemble.copy_web(root, out)
            self.assertFalse((out/'web/portal-preview').exists())
            self.assertEqual({str(f.relative_to(out/'web')) for f in (out/'web').rglob('*') if f.is_file()},
                             {'admin/index.html','portal/index.html','portal/config.example.json','admin/config.example.json','app.mjs','client.mjs','site.css'})

    def test_helm_archive_time_and_order_do_not_change_layer(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / 'a.tgz', Path(td) / 'b.tgz'
            for p, stamp, names in [(a, 10, ['Chart.yaml', 'y']), (b, 20, ['y', 'Chart.yaml'])]:
                with p.open('wb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=stamp) as gz, tarfile.open(fileobj=gz, mode='w') as tar:
                    for name in names:
                        member = tarfile.TarInfo(f'pg/{name}')
                        member.mtime = stamp
                        member.size = len(name)
                        tar.addfile(member, io.BytesIO(name.encode()))
            one = assemble.chart_bytes(a, 'pg')
            self.assertEqual(one, assemble.chart_bytes(b, 'pg'))
            with tarfile.open(fileobj=io.BytesIO(one)) as tar:
                self.assertEqual(tar.getnames(), ['pg/Chart.yaml', 'pg/y'])
                member = tar.extractfile('pg/y')
                assert member is not None
                self.assertEqual(member.read(), b'y')

    def test_pin_never_overrides_an_existing_different_digest(self):
        ref = 'harbor.invalid/api@sha256:' + '1' * 64
        with self.assertRaisesRegex(ValueError, 'conflicting digest'):
            pin([{'image': ref}], {ref: 'sha256:' + '2' * 64})

    def test_review_can_explicitly_leave_one_reference_unresolved(self):
        ref = 'harbor.invalid/api:unresolved-wp5-review'
        with self.assertRaisesRegex(ValueError, 'unlocked image'):
            pin([{'image': ref}], {})
        replacement = 'harbor.invalid/api:unresolved'
        docs, hits = pin([{'image': ref}], {}, unresolved={ref: replacement})
        self.assertEqual(docs, [{'image': replacement}])
        self.assertEqual(hits, {ref})
        with self.assertRaisesRegex(ValueError, 'unlocked image'):
            pin([{'image': 'harbor.invalid/other:tag'}], {}, unresolved={ref: replacement})
