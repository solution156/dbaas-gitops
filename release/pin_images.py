#!/usr/bin/env python3
"""Helm post-render filter; consume only a verified lock from the signed release bundle."""
import argparse,json,pathlib,re,sys,yaml
from typing import Any

def pin(documents,lock,*,unresolved=None):
    unresolved=unresolved or {}
    seen=set()
    def walk(x:Any,key=None,images=False)->Any:
        if isinstance(x,list):return [walk(i,key,images) for i in x]
        if isinstance(x,dict):return {k:walk(v,k,k=='images' or images or (k=='value' and x.get('name')=='KUBEBLOCKS_TOOLS_IMAGE')) for k,v in x.items()}
        if isinstance(x,str) and (key=='image' or images or x in lock):
            if x in unresolved:
                seen.add(x);return unresolved[x]
            if x not in lock or not re.fullmatch(r'sha256:[a-f0-9]{64}',lock[x]):raise ValueError('unlocked image: '+x)
            name,sep,current=x.partition('@')
            if sep and current!=lock[x]:raise ValueError('conflicting digest: '+name)
            seen.add(x);return name+'@'+lock[x]
        return x
    out=[walk(d) for d in documents if d];return out,seen
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('lock',type=pathlib.Path);a=p.parse_args();v,_=pin(yaml.safe_load_all(sys.stdin),json.loads(a.lock.read_text()));yaml.safe_dump_all(v,sys.stdout,sort_keys=False)
