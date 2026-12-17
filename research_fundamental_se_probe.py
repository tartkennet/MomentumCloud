import requests,os,json,subprocess,hashlib
from pathlib import Path
from collections import Counter
from cache_momentum_inputs import transfer
root=Path(os.environ['RUNNER_TEMP'])/'fundamental-se';root.mkdir()
assets={
'quotes':('research_durable_48138557134_research-se-full-quote.sealed','975fee5e0a8948fc062403d24acfa23371455421267fdaba89dafd9dadd47e30'),
'identity':('research_durable_48137779748_research-se-identity.sealed','cd5386bc1698af339d7eeb889c1f68d2082b63046881f946d7d3459b779782be'),
'ref':('research_durable_48133160529_research-esma-snapshots.sealed','91ccbcaec5ae6659829bbf431d84068e2b06ba3979eda92ad24abdcf7480b487'),
'benchmark':('research_durable_48132786623_research-benchmark-levels.sealed','be3484059b5c5566240ade8a63b200c322de05104b978f6ef21288dcc70ab000')}
for k,(asset,sha) in assets.items():
 try:
  f=root/asset
  rr=subprocess.run(['gh','release','view','momentum2-paper-inputs-v1','--json','tagName,assets','--repo','tartkennet/MomentumCloud'],capture_output=True,text=True,timeout=40)
  if k=='quotes':
   print('RELEASE_VIEW',rr.returncode,rr.stderr[:500] if rr.returncode else [(a['name'],a.get('size')) for a in json.loads(rr.stdout)['assets'] if 'research_durable' in a['name']],flush=True)
  subprocess.run(['gh','release','download','momentum2-paper-inputs-v1','--pattern',asset,'--output',str(f),'--repo','tartkennet/MomentumCloud'],check=True,capture_output=True,timeout=160)
  assert hashlib.sha256(f.read_bytes()).hexdigest()==sha;out=root/k;out.mkdir();transfer('unseal',out,f)
  files=list(out.rglob('*'));print('ARCHIVE',k,len(files),[str(x.relative_to(out)) for x in files if x.is_file()][:4],flush=True)
  if k=='identity':
   x=json.loads((out/'mapping.json').read_text());print('IDENTITY_FIELDS',list(x),list(next(iter(x['references'].values()))),flush=True)
 except Exception as e: print('ARCHIVE_ERROR',k,type(e).__name__,getattr(e,'stderr',b'')[:400] if isinstance(e,subprocess.CalledProcessError) else str(e)[:200],flush=True)
s=requests.Session()
s.headers['User-Agent']='MomentumCloud independent financial research (https://github.com/tartkennet/MomentumCloud)'
for k,(asset,sha) in assets.items():
 if (root/k).exists():continue
 try:
  r=s.get('https://github.com/tartkennet/MomentumCloud/releases/download/momentum2-paper-inputs-v1/'+asset,timeout=90)
  print('DIRECT',k,r.status_code,len(r.content),flush=True)
  if r.ok:
   f=root/asset;f.write_bytes(r.content);assert hashlib.sha256(f.read_bytes()).hexdigest()==sha;out=root/k;out.mkdir();transfer('unseal',out,f)
   print('FILES',k,[str(p.relative_to(out)) for p in out.rglob('*') if p.is_file()][:6],flush=True)
 except Exception as e:print('DIRECT_ERROR',k,type(e).__name__,flush=True)
