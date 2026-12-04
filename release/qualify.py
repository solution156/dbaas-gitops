#!/usr/bin/env python3
"""Verify candidate bytes and separately signed, same-inventory staging acceptance. Never publishes."""
import argparse,hashlib,json,os,pathlib,re,subprocess,sys
P=pathlib.Path
GATES=('clean-mirror-install','upgrade','failure-recovery','isolation','sql-tls','restore-key-loss','metadata-readoption','capacity','oncall-rollback','licenses-notices','supply-chain','harbor-readback','identity','airgap','retention')
def unique(pairs):
    v={}
    for k,x in pairs:
        if k in v:raise ValueError('duplicate JSON key')
        v[k]=x
    return v
def load(p):return json.loads(p.read_text(),object_pairs_hook=unique)
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def safe(root,key):
    x=P(key)
    if not key or str(x)!=key or x.is_absolute() or '..' in x.parts:raise ValueError('invalid inventory path')
    p=root/x
    if any(q.is_symlink() for q in [p,*p.parents] if q==root or root in q.parents) or not p.is_file():raise ValueError('invalid inventory member')
    return p
def verify_files(root,bom):
    files=bom['files'];seen={str(x.relative_to(root)) for x in root.rglob('*') if (x.is_file() or x.is_symlink()) and x.name!='' and str(x.relative_to(root)) not in ('bom.json','bom.sig')}
    if not files or seen!=set(files):raise ValueError('inventory incomplete or extra files')
    for k,v in files.items():
        if sha(safe(root,k))!=v:raise ValueError('artifact digest mismatch: '+k)
def verify_chart_layouts(root,bom):
    charts=bom['charts']
    if set(charts)!={'operator','postgresql','backend'}:raise ValueError('missing or extra chart')
    for name,c in charts.items():
        prefix='oci/'+name+'/'
        if load(safe(root,prefix+'oci-layout'))!={'imageLayoutVersion':'1.0.0'}:raise ValueError('invalid OCI layout')
        index=load(safe(root,prefix+'index.json')); entries=index.get('manifests',[])
        if len(entries)!=1 or entries[0]['digest']!=c['manifest']:raise ValueError('chart manifest changed')
        def blob(desc,media):
            d=desc['digest'];h=d.removeprefix('sha256:');p=safe(root,prefix+'blobs/sha256/'+h)
            if not re.fullmatch(r'sha256:[a-f0-9]{64}',d) or desc['mediaType']!=media or p.stat().st_size!=desc['size'] or sha(p)!=h:raise ValueError('invalid chart descriptor')
            return p
        manifest=load(blob(entries[0],'application/vnd.oci.image.manifest.v1+json'));chart=load(blob(manifest['config'],'application/vnd.cncf.helm.config.v1+json'));layers=manifest['layers']
        if chart['name']!=c['name'] or chart['version']!=c['version'] or len(layers)!=1 or layers[0]['digest']!=c['layer']:raise ValueError('invalid chart or content layer')
        blob(layers[0],'application/vnd.cncf.helm.chart.content.v1.tar+gzip')

def signature(key,doc,sig):
    z=subprocess.run(['openssl','pkeyutl','-verify','-rawin','-pubin','-inkey',key,'-in',doc,'-sigfile',sig],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if z.returncode:raise ValueError('signature verification failed')
def validate_gates(bom,record,digest,evidence):
    if bom.get('mode')!='candidate':raise ValueError('review build is not promotable')
    if record.get('inventorySHA256')!=digest or record.get('environment')!='staging' or not record.get('site') or not record.get('approvedBy') or set(record.get('gates',{}))!=set(GATES):raise ValueError('incomplete staging record or wrong inventory')
    used=set()
    for name in GATES:
        v=record['gates'][name];p=safe(evidence,v['report']);h=sha(p)
        if v.get('status')!='PASS' or h!=v.get('sha256') or not p.stat().st_size or h in used:raise ValueError('invalid staging evidence for '+name)
        data=load(p)
        if data.get('gate')!=name or data.get('inventorySHA256')!=digest or data.get('status')!='PASS' or data.get('site')!=record['site'] or not data.get('evidenceId') or not data.get('owner') or not data.get('observedAt'):raise ValueError('unbound gate report: '+name)
        used.add(h)
    subjects=set(bom['images'].values())|{c['manifest'] for c in bom['charts'].values()}
    artifacts=record.get('artifacts',{})
    if set(artifacts)!=subjects:raise ValueError('per-digest supply chain evidence missing')
    for subject,files in artifacts.items():
        if set(files)!={'sbom','provenance','signatureVerification','policyScan','licenseReview','registryReceipt'}:raise ValueError('incomplete artifact evidence')
        for kind,ref in files.items():
            report=safe(evidence,ref['report']);h=sha(report)
            if h!=ref['sha256']:raise ValueError('evidence hash mismatch')
            att=load(report)
            if att.get('subject')!=subject or att.get('kind')!=kind or att.get('result')!='PASS' or not att.get('verifier') or not att.get('policyRef'):raise ValueError('evidence subject or policy mismatch')
            raw=safe(evidence,att['artifactPath']);
            if not raw.stat().st_size or sha(raw)!=att.get('artifactSHA256'):raise ValueError('missing underlying report or attestation')
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('bundle',type=P);p.add_argument('release_public_key',type=P);p.add_argument('--staging-record',type=P);p.add_argument('--staging-public-key',type=P);a=p.parse_args();d=a.bundle.resolve();m=safe(d,'bom.json');signature(a.release_public_key,m,safe(d,'bom.sig'));v=load(m);verify_files(d,v);verify_chart_layouts(d,v)
    if bool(a.staging_record)!=bool(a.staging_public_key):raise ValueError('supply both staging inputs')
    if a.staging_record:
        def pub(k):return subprocess.check_output(['openssl','pkey','-pubin','-in',k,'-outform','DER'],stderr=subprocess.DEVNULL)
        if pub(a.staging_public_key)==pub(a.release_public_key):raise ValueError('independent staging approver required')
        rec=a.staging_record;signature(a.staging_public_key,rec,P(str(rec)+'.sig'));validate_gates(v,load(rec),sha(m),rec.parent);print('Signed staging decision verified; copy the same digests only. No publish performed.')
    else:print('Bundle integrity verified. Staging qualification NOT evaluated.')
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,TypeError,subprocess.CalledProcessError) as e:sys.exit('Gate refused: '+str(e))
