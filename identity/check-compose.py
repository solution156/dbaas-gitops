#!/usr/bin/env python3
"""Static local Compose configuration only. Never start, pull or print credentials."""
import argparse, json, pathlib, re, subprocess, sys
p=argparse.ArgumentParser();p.add_argument('harbor');p.add_argument('--env-file',required=True);a=p.parse_args()
if not re.fullmatch(r'[a-z0-9.-]+(?::[0-9]+)?',a.harbor) or not ('.' in a.harbor or ':' in a.harbor) or a.harbor.split(':')[0] in ('docker.io','ghcr.io','quay.io','registry-1.docker.io','index.docker.io'):sys.exit('internal Harbor host required')
r=subprocess.run(['docker','compose','--env-file',a.env_file,'-f',str(pathlib.Path(__file__).with_name('compose.yaml')),'config','--format','json'],capture_output=True)
if r.returncode:sys.exit('Compose render failed; check required site references')
services=json.loads(r.stdout)['services'];imgs={v['image'] for v in services.values()}
if set(services)!={'server','worker'} or len(imgs)!=1 or not re.fullmatch(re.escape(a.harbor)+r'/[a-z0-9]+(?:[._/-][a-z0-9]+)*@sha256:[a-f0-9]{64}',imgs.pop()) or not all(v['pull_policy']=='never' and v['environment']['AUTHENTIK_POSTGRESQL__SSLMODE']=='verify-full' and not v.get('privileged') for v in services.values()):sys.exit('image or identity trust contract rejected')
print('Compose static PASS: two services, one internal digest; no pull/start')
