#!/usr/bin/env python3
"""Assemble immutable chart OCI layouts and a signed-file inventory offline. No publish/build/pull."""
import argparse,gzip,hashlib,io,json,os,pathlib,re,shutil,subprocess,sys,tarfile,tempfile,yaml,zlib
from qualify import sha,load
from importlib.util import spec_from_file_location,module_from_spec
from pin_images import pin
from review_inputs import copy_review_inputs
from urllib.parse import urlsplit
HERE=pathlib.Path(__file__).resolve().parent;_spec=spec_from_file_location('site_dev',HERE.parent/'scripts/dev.py');assert _spec and _spec.loader;_dev=module_from_spec(_spec);_spec.loader.exec_module(_dev);site,objs=_dev.load,_dev.objs
P=pathlib.Path
NAMES={'runtime':'kubeblocks-runtime','addons':'kubeblocks-addons','backend':'dbaas-control-plane','delivery':'dbaas-gitops'}
def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
def digest(x):return hashlib.sha256(x).hexdigest()
def write(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(canonical(v)+b'\n')
def call(args,env=None):
    result=subprocess.run(list(map(str,args)),env=env,capture_output=True)
    if result.returncode:
        raise ValueError(f"{args[0]} {args[1]} exited {result.returncode}: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout
def copy(a,b):
    if a.is_symlink() or not a.is_file():raise ValueError('missing or symlink input: '+a.name)
    b.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(a,b)

def copy_web(root, out):
    # Only the deployed static clients. A preview source shell is not a built UI.
    files = ['app.mjs','client.mjs','site.css'] + [f'{scope}/{name}' for scope in ('admin','portal') for name in ('index.html','config.example.json')]
    for f in files: copy(root/'web'/f,out/'web'/f)

def upstream_evidence(up,raw_dir,out):
    files={}
    for ref,pin in up.items():
        if not re.fullmatch(r'sha256:[a-f0-9]{64}',pin):raise ValueError('invalid upstream pin: '+ref)
        if raw_dir is None:continue
        h=pin.split(':',1)[1];name=f'evidence/upstream/{h}.json';copy(raw_dir/(h+'.json'),out/name)
        if sha(out/name)!=h or load(out/name).get('schemaVersion')!=2:raise ValueError('upstream manifest mismatch: '+ref)
        files[ref]=name
    return files
def chart_bytes(pkg,name):
    """Keep Helm's selected files/content, not its clock/metadata/order."""
    buf=io.BytesIO()
    with tarfile.open(pkg,'r:gz') as src, gzip.GzipFile(filename='',mode='wb',fileobj=buf,mtime=0) as gz, tarfile.open(fileobj=gz,mode='w',format=tarfile.PAX_FORMAT) as dst:
        seen=set()
        for entry in sorted(src,key=lambda m:m.name):
            path=pathlib.PurePosixPath(entry.name)
            if not entry.isfile() or len(path.parts)<2 or path.parts[0]!=name or '..' in path.parts or str(path)!=entry.name or entry.name in seen:
                raise ValueError('invalid Helm archive member: '+entry.name)
            seen.add(entry.name)
            normalized=tarfile.TarInfo(entry.name);normalized.size=entry.size;normalized.mode=0o644
            stream=src.extractfile(entry)
            if stream is None:raise ValueError('Helm member unreadable: '+entry.name)
            with stream:dst.addfile(normalized,stream)
        if f'{name}/Chart.yaml' not in seen:raise ValueError('missing Chart.yaml in Helm archive')
    return buf.getvalue()

def render_pair(chart,pkg,app,mode,out,d,env,kube_version,api_versions,replacements):
    helm=app['spec']['source']['helm'];rel=app['metadata']['name'];ns=app['spec']['destination']['namespace']
    values=out/'inputs'/d.name;v=d/'values-object.json';write(v,helm['valuesObject'])
    persisted=dict(helm['valuesObject']);substituted=persisted.get('image')
    redacted=isinstance(substituted,str) and substituted in replacements
    if redacted:persisted['image']=replacements[substituted]
    write(values/v.name,persisted)
    src_flags=[];pkg_flags=[]
    with tarfile.open(pkg,'r:gz') as tar:
        for f in helm['valueFiles']:
            member=tar.extractfile(f"{mode['name']}/{f}")
            if member is None:raise ValueError('missing packaged values: '+f)
            data=member.read();path=values/f
            if data!=(chart/f).read_bytes():raise ValueError('profile values differ in package: '+f)
            path.write_bytes(data);src_flags+=['-f',chart/f];pkg_flags+=['-f',path]
    flags=['-n',ns,'--kube-version',kube_version,'--skip-crds','-f',v]
    for api in api_versions:flags+=['--api-versions',api]
    cmd=['helm','template',rel];results={}
    for kind,opts in [('argo',[]),('helmUpgrade',['--is-upgrade'])]:
        # Profile values precede valuesObject, as in Argo's dev source input.
        source=call([*cmd,chart,*src_flags,*flags,*opts],env)
        packaged=call([*cmd,pkg,*pkg_flags,*flags,*opts],env)
        if source!=packaged:raise ValueError(f'source/package {kind} render differs: {d.name}')
        results[kind]=packaged
    return results,dict(release=rel,namespace=ns,valueFiles=[*helm['valueFiles'],v.name],valuesSHA256=sha(values/v.name),reviewValuesRedacted=redacted)

def hooks_and_resources(raw):
    docs=[x for x in yaml.safe_load_all(raw) if x];regular=[];hooks=[]
    for obj in docs:
        md=obj['metadata'];annotations=md.get('annotations',{});hook=annotations.get('helm.sh/hook')
        if hook and obj['kind']=='Job' and 'argocd.argoproj.io/hook' not in annotations:
            hooks.append(obj);continue
        if obj['kind'] in ('CustomResourceDefinition','Cluster','Secret','Job','StorageProvider','ActionSet','BackupPolicyTemplate','Addon') or hook or 'argocd.argoproj.io/hook' in annotations:
            raise ValueError('unexpected ownership or hook: '+md['name'])
        regular.append(obj)
    return regular,hooks
def oci(out,chart,layer):
    blob=out/'blobs/sha256';blob.mkdir(parents=True)
    def desc(media,data):
        h=digest(data);(blob/h).write_bytes(data);return {'mediaType':media,'digest':'sha256:'+h,'size':len(data)}
    media='application/vnd.oci.image.manifest.v1+json';cfg=desc('application/vnd.cncf.helm.config.v1+json',canonical(chart));content=desc('application/vnd.cncf.helm.chart.content.v1.tar+gzip',layer);manifest=desc(media,canonical({'schemaVersion':2,'mediaType':media,'config':cfg,'layers':[content]}));manifest['annotations']={'org.opencontainers.image.ref.name':str(chart['version'])};write(out/'index.json',{'schemaVersion':2,'manifests':[manifest]});write(out/'oci-layout',{'imageLayoutVersion':'1.0.0'});return {'manifest':manifest['digest'],'layer':content['digest']}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('config',type=P);p.add_argument('checkouts',type=P);p.add_argument('out',type=P);p.add_argument('--kube-version',required=True);p.add_argument('--api-version',action='append',default=[]);p.add_argument('--identity-image');p.add_argument('--upstream-manifests',type=P,help='directory of raw source manifests named <sha256>.json');p.add_argument('--review',action='store_true');p.add_argument('--review-inputs',type=P,help='explicit local inputs for review only');p.add_argument('--delivery-sha');a=p.parse_args()
    if a.review_inputs and not a.review:raise ValueError('review-only inputs are forbidden for candidate mode')
    os.umask(0o077);cfg=site(a.config);out=a.out.resolve();root=a.checkouts.resolve();repos={k:(root/n).resolve() for k,n in NAMES.items()};api_versions=sorted(set(a.api_version))
    if not cfg.get('api',{}).get('authentik') or not cfg.get('tenant_ca_configmap'):raise ValueError('full Authentik/TLS site inputs required')
    if any(out==q or q in out.parents for q in repos.values()) or repos['delivery']!=HERE.parent:raise ValueError('use intended delivery checkout and an external output')
    harbor=cfg['harbor'];unresolved={};replacements={}
    if a.review:
        if a.identity_image:raise ValueError('review does not accept or claim site image pins')
        for key in ('backend_image','client_image'):
            unresolved[key]=cfg[key].partition('@')[0]+':unresolved-wp5-review'
        replacements[cfg['backend_image']]=unresolved['backend_image']
        unresolved['identity_image']=None
    elif not re.fullmatch(re.escape(harbor)+r'/[a-z0-9][a-z0-9./_-]*@sha256:[a-f0-9]{64}',a.identity_image or ''):
        raise ValueError('pin Authentik by internal manifest digest')
    apps=objs(cfg)
    sources={}
    for k,q in repos.items():
        commit=call(['git','-C',q,'rev-parse','HEAD']).decode().strip();changed=call(['git','-C',q,'status','--porcelain','-z','-uall']);want=a.delivery_sha if k=='delivery' else cfg['gitlab'][k]['sha']
        if not a.review and (changed or commit!=want):raise ValueError('candidate requires clean approved pin: '+k)
        sources[k]={'commit':commit,'clean':not bool(changed),'diffSha256':digest(call(['git','-C',q,'diff','HEAD','--binary'])),'untracked':{f:sha(q/f) for f in call(['git','-C',q,'ls-files','--others','--exclude-standard','-z']).decode().split('\0') if f and not (q/f).is_symlink()}}
    if not a.review and (harbor.split(':',1)[0].endswith('.invalid') or any((urlsplit(x['url']).hostname or '').endswith('.invalid') for x in cfg['gitlab'].values())):
        raise ValueError('candidate cannot use reserved .invalid fixture endpoints')
    out.mkdir(mode=0o700,parents=False,exist_ok=False);up=load(repos['delivery']/'environments/dev/upstream-images.json');lock={harbor+'/'+k.partition('/')[2]:v for k,v in up.items()};render_refs=set(lock)|{cfg['backend_image']}
    if not a.review:
        extras=[cfg['client_image'],cfg['backend_image'],a.identity_image]
        if len(set(extras))!=3:raise ValueError('require distinct backend/client/identity image refs')
        lock.update({x:x.split('@')[1] for x in extras})
    write(out/'images.lock.json',lock)
    raw_evidence=upstream_evidence(up,a.upstream_manifests,out)
    write(out/'images-status.json',{'upstreamPins':up,'upstreamRawManifestFiles':raw_evidence,'unresolved':unresolved,'harborReadback':'NOT VERIFIED by assembly','imageLayersBundled':False})
    charts={};touched=set()
    with tempfile.TemporaryDirectory() as tmp:
        tmp=P(tmp);env={**os.environ,**{k:str(tmp/k) for k in ('HELM_CACHE_HOME','HELM_CONFIG_HOME','HELM_DATA_HOME','HELM_PLUGINS')}}
        for key,repo in [('operator','runtime'),('postgresql','addons'),('backend','backend')]:
            app=apps[key];chart=repos[repo]/app['spec']['source']['path'];mode=yaml.safe_load((chart/'Chart.yaml').read_text());d=tmp/key;d.mkdir()
            call(['helm','package',chart,'-d',d],env);pkg,=d.glob('*.tgz');layer=chart_bytes(pkg,mode['name']);pkg.write_bytes(layer)
            renders,inputs=render_pair(chart,pkg,app,mode,out,d,env,a.kube_version,api_versions,replacements)
            docs,hooks=hooks_and_resources(renders['argo']);upgraded,up_hooks=hooks_and_resources(renders['helmUpgrade'])
            hook_names=[(o['metadata']['name'],o['metadata']['annotations']['helm.sh/hook']) for o in up_hooks]
            expected=[(app['metadata']['name']+'-upgrade-hook-job','pre-upgrade')] if key=='operator' else []
            if hooks or hook_names!=expected or upgraded!=docs:raise ValueError('unreviewed upgrade lifecycle difference: '+key)
            docs,hits=pin(docs,lock,unresolved=replacements);touched.update(hits)
            pinned_hooks,hook_images=pin(up_hooks,lock)
            if not hook_images<=hits:raise ValueError('unreviewed upgrade-only image: '+key)
            if pinned_hooks:write(out/'inspection'/f'{key}-helm-upgrade-hooks.json',{'purpose':'inspection only; do not apply','items':pinned_hooks})
            write(out/'rendered'/f'{key}.json',{'apiVersion':'v1','kind':'List','items':docs})
            charts[key]=dict(**oci(out/'oci'/key,mode,layer),**inputs,name=mode['name'],version=mode['version'],sourceRenderSHA256=digest(renders['argo']),helmUpgradeRenderSHA256=digest(renders['helmUpgrade']),resourceCount=len(docs),helmUpgradeHooks=hook_names,renderImages=sorted(replacements.get(ref,ref) for ref in hits),dependencyLock=sha(chart/'Chart.lock') if (chart/'Chart.lock').exists() else None)
    if touched!=render_refs:raise ValueError('incomplete chart image closure: '+str(touched^render_refs))
    copy(repos['runtime']/'deploy/crd-release/kubeblocks_crds.yaml',out/'crds/release.yaml');crds=list(yaml.safe_load_all((out/'crds/release.yaml').read_text()));
    crds=[o for o in crds if o];crd_hash=sha(out/'crds/release.yaml')
    if len(crds)!=28 or crd_hash!='95dab292d5e9c55547bae1eeddbc7ac66e9e823b36b9026f62860ef0be354885':raise ValueError('unreviewed CRD release')
    review_inputs=copy_review_inputs(a.review_inputs,out) if a.review_inputs else None
    if not review_inputs:copy_web(repos['backend'],out/'backend')
    for owner,patterns in [('backend',['migrations/*.sql','api/openapi/v1.yaml','go.mod','go.sum','ops/*.py','ops/*.sql','scripts/attest-connection.sql','scripts/talos-dev-register.sql','docs/architecture/wp3-token-profile.md']),('delivery',['identity/*.yaml','identity/*.py','release/*.py','docs/OWNER-RUNBOOK.md','docs/TALOS-DEV.md','docs/RELEASE.md','scripts/*.py','scripts/check-*.sh','environments/dev/*.example.json','environments/dev/upstream-images.json']),('runtime',['LICENSE','NOTICE']),('addons',['LICENSE'])]:
        for pattern in patterns:
            for f in repos[owner].glob(pattern):copy(f,out/owner/f.relative_to(repos[owner]))
    if not (out/'delivery/docs/OWNER-RUNBOOK.md').is_file():raise ValueError('owner runbook required')
    write(out/'license-inventory.json',{'runtime':['runtime/LICENSE','runtime/NOTICE'],'addons':['addons/LICENSE'],'product':'site distribution authorization required; do not infer from repository visibility','thirdParty':'require licenseReview for each OCI subject and review Go/JS/identity dependencies'})
    bom={'format':'dbaas-bundle/v1','mode':'review' if a.review else 'candidate','sources':sources,'images':lock,'charts':charts,'crds':{'path':'crds/release.yaml','count':len(crds),'sha256':crd_hash},'kubeVersion':a.kube_version,'extraAPIVersions':api_versions,'helm':call(['helm','version','--short']).decode().strip(),'python':sys.version.split()[0],'pyyaml':yaml.__version__,'zlib':zlib.ZLIB_RUNTIME_VERSION,'configSHA256':sha(a.config),'protection':'supervised-logical-only','files':{str(f.relative_to(out)):sha(f) for f in sorted(out.rglob('*')) if f.is_file()}}
    if review_inputs:bom['reviewInputs']=review_inputs
    write(out/'bom.json',bom);print('BOM',sha(out/'bom.json'),'mode',bom['mode'],'charts',len(charts),'image pins',len(lock),'unresolved',len(unresolved),'CRDs',len(crds),'files',len(bom['files']))
if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,TypeError,OSError,subprocess.CalledProcessError) as e:sys.exit('Assembly refused: '+str(e))
