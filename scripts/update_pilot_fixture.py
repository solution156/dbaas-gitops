"""FIXTURE ONLY: atomically update one local child Application document.

Not an authorization gate, Git commit, release event or distributed lock. A
production job must first verify a signed platform receipt and chart read-back,
then use a server-side compare-and-swap or protected merge; this file is not a
CI entrypoint and no auto-sync or push is implemented.
"""
import copy
import fcntl
import os
from pathlib import Path
import re
import tempfile
import yaml

VERSION=re.compile(r'^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$')
DIGEST=re.compile(r'^[a-f0-9]{64}$')


def mutate(document,expected_version,new_version,image,chart_sha256):
    d=copy.deepcopy(document)
    try:
        if d['kind']!='Application' or d['metadata']['name']!='dbaas-dev-pilot': raise ValueError('wrong application')
        source=d['spec']['source'];worker=source['helm']['valuesObject']['clusterWorker'];oldimage=worker['image']
        if source['chart']!='dbaas-platform' or source['targetRevision']!=expected_version: raise ValueError('stale target')
        if not isinstance(new_version,str) or not VERSION.fullmatch(new_version) or not isinstance(expected_version,str) or not VERSION.fullmatch(expected_version): raise ValueError('invalid chart version')
        if tuple(map(int,new_version.split('.')))<=tuple(map(int,expected_version.split('.'))):raise ValueError('old chart version')
        if not isinstance(image,str) or image.count('@')!=1 or oldimage.count('@')!=1:raise ValueError('invalid image')
        repo,sha=image.split('@');oldrepo=oldimage.split('@')[0]
        if repo!=oldrepo or not sha.startswith('sha256:') or not DIGEST.fullmatch(sha[7:]):raise ValueError('image repository or digest invalid')
        if not isinstance(chart_sha256,str) or not DIGEST.fullmatch(chart_sha256):raise ValueError('invalid chart checksum')
        source['targetRevision']=new_version;worker['image']=image
        d['metadata']['annotations']['release.dbaas.invalid/chart-sha256']=chart_sha256
        return d
    except (KeyError,TypeError,AttributeError) as exc:
        raise ValueError('malformed fixture application') from exc


def apply(path,expected_version,new_version,image,chart_sha256):
    path=Path(path);lockpath=path.with_name(path.name+'.lock')
    with lockpath.open('a+b') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        original=path.read_text();header=original.splitlines()[0] if original.startswith('#') else ''
        document=yaml.safe_load(original)
        result=mutate(document,expected_version,new_version,image,chart_sha256)
        content=(header+'\n' if header else '')+yaml.safe_dump(result,sort_keys=False)
        fd,tmp=tempfile.mkstemp(prefix='.application-',dir=path.parent)
        try:
            with os.fdopen(fd,'w') as out:out.write(content);out.flush();os.fsync(out.fileno())
            os.replace(tmp,path)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
