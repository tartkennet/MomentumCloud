"""Audit preserved user-supplied raw ticker receipts without modifying original archives.
Raw histories are instrument-specific evidence, not full-day universe snapshots.
"""
import argparse,zipfile,io,json,gzip,hashlib,math,re,collections,datetime
from pathlib import Path

def main(root,output_raw=None):
 root=Path(root);received={};conflicts=set();sources=collections.Counter();dates=collections.Counter();bad=collections.Counter();archives={}
 def load(t,d,b,source):
  vals=tuple(b.get(k) for k in ('open','close','volume','high','low'))
  if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',d) or any(type(x) not in (int,float) or not math.isfinite(x) or x<0 for x in vals) or min(vals[0],vals[1],vals[3],vals[4])<=0 or vals[4]>min(vals[0],vals[1],vals[3])+.00001 or vals[3]<max(vals[0],vals[1],vals[4])-.00001:
   bad[source]+=1;return
  key=(t,d);old=received.get(key)
  if old and any(not math.isclose(a,b,abs_tol=1e-5,rel_tol=1e-6) for a,b in zip(old,vals)):conflicts.add(key)
  else:received[key]=vals;sources[source]+=1
 def history(rows,source):
  for t,b in rows.items():
   for d,v in b.get('raw',{}).items():load(t,d,v,source)
 def massive(t,r,source):
  if r.get('adjusted') is not False:return
  if r.get('ticker')!=t:bad[source]+=1;return
  for v in r.get('results',[]):
   d=datetime.datetime.fromtimestamp(v['t']/1000,datetime.timezone.utc).date().isoformat()
   load(t,d,{k:v.get(s) for k,s in [('open','o'),('close','c'),('volume','v'),('high','h'),('low','l')]},source)
 fn=root/'MomentumCloud_recovery_checkpoint_20261012.zip';archives[fn.name]=hashlib.sha256(fn.read_bytes()).hexdigest()
 with zipfile.ZipFile(fn) as z:
  manifest=json.loads(z.read('recovery_artifacts_20261012.json'))
  known={a['name']:a['sha256'] for a in manifest['artifacts']}
  for member in z.namelist():
   if not member.endswith('.zip'):continue
   payload=z.read(member);src=Path(member).stem
   label={'classification':'MomentumCloud_verified_gap_classification','raw-evidence':'MomentumCloud_relaxed_selection_audit'}.get(src,src)
   if hashlib.sha256(payload).hexdigest()!=known.get(label):raise ValueError('ARCHIVE_HASH_MISMATCH:'+src)
   if src=='raw-evidence':continue
   with zipfile.ZipFile(io.BytesIO(payload)) as a:
    if src=='classification':history(json.loads(a.read('verified_ticker_histories.json')),src)
    else:
     for t,row in json.loads(a.read(a.namelist()[0])).items():massive(t,row.get('false',{}),src)
 fn=root/'MomentumCloud_prisunderlag_2026-10-08.zip';archives[fn.name]=hashlib.sha256(fn.read_bytes()).hexdigest()
 with zipfile.ZipFile(fn) as z:history(json.loads(z.read('selection_reference_histories.json')),'selection_raw')
 for key in conflicts:received.pop(key,None)
 early={key:bar for key,bar in received.items() if key[1]<'2022-12-29'}
 bydate=collections.Counter(d for _,d in early);all_bydate=collections.Counter(d for _,d in received)
 # Cross-check source raw on the overlapping independently stored grouped raw snapshot.
 core=root/'MomentumCloud_Core_data_20261028.zip';archives[core.name]=hashlib.sha256(core.read_bytes()).hexdigest();matched=0;disagreed=0;absent=0
 by=collections.defaultdict(dict)
 for (t,d),b in received.items():
  if d>='2022-12-29':by[d][t]=b
 with zipfile.ZipFile(core) as z:
  names=set(z.namelist())
  for day,quotes in sorted(by.items()):
   p='cache/raw-v1/'+day+'.json.gz'
   if p not in names:continue
   r=json.loads(gzip.decompress(z.read(p)))
   if r.get('date')!=day or r.get('basis')!='RAW':raise ValueError('RAW_BASIS')
   for t,v in quotes.items():
    b=r['bars'].get(t)
    if not b:absent+=1;continue
    if all(isinstance(y,(float,int)) and math.isclose(x,y,abs_tol=.005 if i!=2 else 1,rel_tol=.000001) for i,(x,y) in enumerate(zip(v,b)) if i<3):matched+=1
    else:disagreed+=1
 # For the newly recovered pre-grouped period, compare archived adjusted quotes
 # against direct per-ticker raw receipts. Validate only actual intersections.
 adjusted=root/'MomentumCloud_research_inputs_20261020.zip';ac=collections.Counter();early_by=collections.defaultdict(dict)
 for (t,d),b in early.items():early_by[d][t]=b
 with zipfile.ZipFile(adjusted) as z:
  manifest=json.loads(z.read('input_manifest.json'));parts=[]
  for n in sorted(x for x in z.namelist() if re.search(r'cache\d+\.bin$',x)):
   part=z.read(n)
   if hashlib.sha256(part).hexdigest()!=manifest['files'][n]['sha256']:raise ValueError('ADJUSTED_ARCHIVE_PART_HASH')
   parts.append(part)
  body=b''.join(parts);del parts
  if hashlib.sha256(body).hexdigest()!=manifest['cache_sha256']:raise ValueError('ADJUSTED_ARCHIVE_HASH')
  panel=json.loads(body);del body
  splits=collections.defaultdict(list)
  for n in z.namelist():
   if '/frozen/' not in n or not n.endswith('.gz'):continue
   item=json.loads(gzip.decompress(z.read(n)))
   if '/splits' in item['request']['path']:
    for r in item['response']['results']:splits[r['ticker']].append((r['execution_date'],r['split_to']/r['split_from']))
  for date,quotes in early_by.items():
   rows=panel['sessions'].get(date,{})
   for t,v in quotes.items():
    r=rows.get(t)
    if not r:ac['no_adjusted_comparator']+=1;continue
    f=math.prod(x for d,x in splits[t] if date<d<=panel['adjusted_through'])
    price=all(math.isclose(x,y,abs_tol=max(.005,abs(y)*1e-5),rel_tol=0) for x,y in zip((r['open']*f,r['close']*f),v[:2]));volume=math.isclose(r['volume']/f,v[2],abs_tol=max(1,abs(v[2])*1e-6),rel_tol=0)
    ac['compared']+=1
    ac['match_all' if price and volume else 'mismatch']+=1
    if not price:ac['price_mismatch']+=1
    if not volume:ac['volume_mismatch']+=1
 report={'status':'PARTIAL_INDEPENDENT_RAW_TICKER_RECEIPTS_RECOVERED','unique_nonconflicting_raw_rows':len(received),'unique_tickers':len({t for t,d in received}),'raw_date_range':[min(all_bydate),max(all_bydate)],'early_raw_rows':len(early),'early_raw_tickers':len({t for t,d in early}),'early_raw_days':len(bydate),'early_raw_date_range':[min(bydate),max(bydate)] if bydate else [],'early_rows_per_day_range':[min(bydate.values()),max(bydate.values())] if bydate else [],'early_adjusted_raw_comparison':dict(ac),'source_observations':dict(sources),'discarded_conflicting_ticker_days':len(conflicts),'invalid_observations':dict(bad),'overlap_open_close_volume_matching':matched,'overlap_disagreement':disagreed,'overlap_grouped_bar_absent':absent,'archive_sha256':archives,'limitations':['Ticker-specific original RAW receipts, not market-wide snapshots.','No automatic fill of full market panel or proof of historical eligibility. Conflicting observations quarantined.','Price archive selection was outcome-dependent; using only these names as a backtest universe would create bias.']}
 if output_raw:
  # Explicitly partial per-instrument evidence; never label as full grouped market data.
  with gzip.open(output_raw,'wt') as f:json.dump({'status':report['status'],'archive_sha256':archives,'basis':'RAW_TICKER_ONLY_NOT_FULL_UNIVERSE','columns':['ticker','date','open','close','volume','high','low'],'rows':[[t,d,*b] for (t,d),b in sorted(received.items())]},f,allow_nan=False)
 Path('research-old-evidence-aggregate.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('archive_dir');p.add_argument('--output-raw');a=p.parse_args();main(a.archive_dir,a.output_raw)
