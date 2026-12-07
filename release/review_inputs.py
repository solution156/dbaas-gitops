"""Validate and copy explicit, local-only DBaaS review artifacts.

This does not prove source provenance or authorize a release. Inputs remain
review bytes; no image is built, published, or treated as deployable.
"""
import hashlib
import html.parser
import json
import os
import pathlib
import posixpath
import re
from urllib.parse import unquote, urlsplit

P = pathlib.Path
HEX40 = re.compile(r'^[0-9a-f]{40}$')
HEX64 = re.compile(r'^[0-9a-f]{64}$')
VERSION = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._+@-]{0,127}$')


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _path(value):
    if not isinstance(value, str) or not value or '\\' in value or '\x00' in value:
        raise ValueError('invalid path')
    p = pathlib.PurePosixPath(value)
    if p.is_absolute() or str(p) != value or any(x in ('.', '..') for x in p.parts):
        raise ValueError('invalid path')
    return p


def _open(root, path):
    path = _path(path)
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('symlink input')
    if not current.is_file():
        raise ValueError('missing input file: ' + str(path))
    return current.read_bytes()


def _identity(obj, fields):
    if not isinstance(obj, dict) or set(obj) != {'version','commit','patchSha256',*fields}:
        raise ValueError('invalid producer identity')
    if not isinstance(obj['version'], str) or not VERSION.fullmatch(obj['version']):
        raise ValueError('invalid version')
    if not isinstance(obj['commit'], str) or not HEX40.fullmatch(obj['commit']):
        raise ValueError('invalid source commit')
    if not isinstance(obj['patchSha256'], str) or not HEX64.fullmatch(obj['patchSha256']):
        raise ValueError('invalid patch hash')
    return {k:obj[k] for k in ('version','commit','patchSha256')}


def _verify(data, expected):
    if not isinstance(expected, str) or not HEX64.fullmatch(expected) or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('input hash mismatch')


def _elf(data, name):
    if len(data) < 20 or data[:7] != b'\x7fELF\x02\x01\x01' or data[18:20] != b'\x3e\x00':
        raise ValueError('invalid linux amd64 ELF binary')
    paths={'api':b'github.com/solution156/dbaas-control-plane/cmd/api',
           'worker':b'dbaas.local/cluster-worker/cmd/worker'}
    if b'path\t'+paths[name]+b'\n' not in data:
        raise ValueError('binary entrypoint marker mismatch')


class _Entry(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = []
        self.modules = 0
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('src'):
            if attrs.get('type') != 'module':
                raise ValueError('unexpected script type')
            self.refs.append(attrs['src']);self.modules += 1
        if tag == 'link' and attrs.get('rel') in ('stylesheet','modulepreload','preload','icon') and attrs.get('href'):
            self.refs.append(attrs['href'])


def _ref(base, raw, files):
    if not isinstance(raw, str):
        raise ValueError('invalid referenced asset')
    parsed = urlsplit(raw)
    if parsed.scheme == 'data':
        return
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or parsed.path.startswith('/'):
        raise ValueError('invalid referenced asset')
    path = unquote(parsed.path)
    if '\\' in path or '\x00' in path:
        raise ValueError('invalid referenced asset')
    normalized = posixpath.normpath(posixpath.join(posixpath.dirname(base), path))
    if normalized == '..' or normalized.startswith('../') or normalized not in files:
        raise ValueError('missing referenced asset')


def copy_review_inputs(manifest, out):
    manifest = P(manifest)
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError('invalid manifest')
    root = manifest.parent.resolve()
    data = json.loads(manifest.read_text(), object_pairs_hook=_unique)
    if not isinstance(data, dict) or set(data) != {'schema','catalog','api','worker','portal','admin'} or data['schema'] != 'dbaas-review-inputs/v1':
        raise ValueError('invalid review manifest')
    cat = data['catalog']
    if not isinstance(cat, dict) or set(cat) != {'commit','revision','path','sha256'} or not isinstance(cat['commit'],str) or not HEX40.fullmatch(cat['commit']) or not isinstance(cat['revision'],str) or not VERSION.fullmatch(cat['revision']):
        raise ValueError('invalid catalog identity')
    catalog=_open(root,cat['path']);_verify(catalog,cat['sha256'])
    if not isinstance(json.loads(catalog,object_pairs_hook=_unique),dict):
        raise ValueError('invalid catalog JSON')
    result = {'schema':data['schema'],'catalog':{k:cat[k] for k in ('commit','revision','sha256')}}
    outputs = [('catalog/revision.json',catalog,0o644)]
    for name in ('api','worker'):
        item = data[name];identity = _identity(item, {'path','sha256'})
        value = _open(root,item['path']);_verify(value,item['sha256']);_elf(value,name)
        identity['sha256'] = item['sha256'];result[name] = identity
        outputs.append((f'backend/bin/{name}',value,0o755))
    for name in ('portal','admin'):
        item = data[name];identity = _identity(item, {'directory','files','notices'})
        directory = _path(item['directory']);files = item['files']
        notices=item['notices']
        if not isinstance(notices,dict) or set(notices)!={'ATTRIBUTION.md','LICENSE.upstream'}:
            raise ValueError('invalid UI notices')
        notice_hashes={}
        for label,entry in notices.items():
            if not isinstance(entry,dict) or set(entry)!={'path','sha256'}:
                raise ValueError('invalid UI notice')
            content=_open(root,entry['path']);_verify(content,entry['sha256'])
            notice_hashes[label]=entry['sha256']
            outputs.append((f'backend/notices/{name}/{label}',content,0o644))
        if not isinstance(files,dict) or not files or 'index.html' not in files or len(files)>10000:
            raise ValueError('invalid UI inventory')
        values = {}
        for key, expected in files.items():
            path = _path(key);value = _open(root,str(directory/path));_verify(value,expected);values[str(path)] = value
        dist = root / directory
        if not dist.is_dir():
            raise ValueError('invalid UI directory')
        actual=set()
        for path in dist.rglob('*'):
            if path.is_symlink():
                raise ValueError('symlink input')
            if path.is_file():
                actual.add(path.relative_to(dist).as_posix())
            elif not path.is_dir():
                raise ValueError('invalid UI entry')
        if actual != set(files):
            raise ValueError('UI inventory mismatch')
        entry = _Entry();entry.feed(values['index.html'].decode('utf-8'))
        if not entry.modules:
            raise ValueError('UI entrypoint has no module')
        for ref in entry.refs:
            _ref('index.html',ref,files)
        for path,value in values.items():
            if path.endswith('.css'):
                for ref in re.findall(r'url\(\s*[\'"]?([^\'")]+)[\'"]?\s*\)',value.decode('utf-8')):
                    _ref(path,ref.strip(),files)
            outputs.append((f'backend/web/{name}/{path}',value,0o644))
        identity['files'] = dict(sorted(files.items()));identity['notices']=dict(sorted(notice_hashes.items()));result[name] = identity
    out = P(out)
    for name,value,mode in outputs:
        target = out / name
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists() or target.is_symlink():
            raise ValueError('output collision')
        target.write_bytes(value);os.chmod(target,mode)
    return result
