"""Audit user's saved historical archive locally. No upload or account mutation."""
import zipfile,gzip,hashlib,json,math,collections,re,sys
from pathlib import Path
root=Path(sys.argv[1])
a=root/'MomentumCloud_research_inputs_20261020.zip';b=root/'MomentumCloud_Core_data_20261028.zip'
def load(z,p):return json.loads(gzip.decompress(z.read(p))) if p.endswith('.gz') else json.loads(z.read(p))
with zipfile.ZipFile(a) as z, zipfile.ZipFile(b) as raw:
    manifest=load(z,'input_manifest.json'); names=sorted(x for x in z.namelist() if re.search(r'cache\d+\.bin$',x))
    parts=[]
    for n in names:
        x=z.read(n);assert hashlib.sha256(x).hexdigest()==manifest['files'][n]['sha256'];parts.append(x)
    body=b''.join(parts);del parts
    digest=hashlib.sha256(body).hexdigest();assert digest==manifest['cache_sha256']
    panel=json.loads(body);del body
    splits=[];pagination=[]
    for n in z.namelist():
        if '/frozen/' not in n or not n.endswith('.gz'):continue
        d=load(z,n)
        if '/splits' in d['request']['path']:
            splits+=d['response']['results'];pagination.append(bool(d['response'].get('next_url')))
    assert len(pagination)==2 and sum(pagination)==1 and len({r['id'] for r in splits})==len(splits)
    by=collections.defaultdict(list)
    for r in splits:by[r['ticker']].append((r['execution_date'],r['split_to']/r['split_from']))
    days=sorted(panel['sessions']);refs=load(z,'frozen_recovery/frozen/.momentum_point_in_time_universe.json')['dates']
    totals=collections.Counter(); examples=[]; daily=[]
    old_dir=Path('historical_saved_reconstructed');old_dir.mkdir(exist_ok=True)
    for d in days:
        p='cache/raw-v1/'+d+'.json.gz'
        if p not in raw.NameToInfo:continue
        orig=load(raw,p)['bars'];rows=panel['sessions'][d];c=collections.Counter()
        for t,r in rows.items():
            if t not in orig: c['no_raw_comparator']+=1;continue
            val=orig[t];f=math.prod(x for date,x in by[t] if d<date<=panel['adjusted_through'])
            c['compared']+=1
            rpx=[r['open']*f,r['close']*f];v=r['volume']/f
            if all(math.isclose(x,y,abs_tol=max(.005,abs(y)*1e-5),rel_tol=0) for x,y in zip(rpx,val[:2])):c['price_match']+=1
            else:
                c['price_mismatch']+=1
                if len(examples)<10:examples.append([d,t,f,rpx,val[:2]])
            if math.isclose(v,val[2],abs_tol=max(1,abs(val[2])*1e-6),rel_tol=0):c['volume_match']+=1
            else:c['volume_mismatch']+=1
            if f!=1:c['split_affected']+=1
        totals.update(c);daily.append(dict(day=d,**c))
    report=dict(status='ADJUSTED_ARCHIVE_RECOVERED_RAW_RECONSTRUCTION_AUDIT',archive_sha256=digest,dates=len(days),first=days[0],last=days[-1],adjusted_through=panel['adjusted_through'],raw_overlap_days=len(daily),comparison=dict(totals),split_records=len(splits),split_first=min(x['execution_date'] for x in splits),split_last=max(x['execution_date'] for x in splits),reference_days=len(refs),reference_first=min(refs),reference_last=max(refs),early_days_before_raw=sum(d<'2022-12-29' for d in days),mismatch_examples=examples,limitations=['Archived bars adjusted through 2026-10-06, inverse split factors compare against as-traded raw; any unmatched bar is unverified.','5 years of prices does not give 5 years of results after required 280-session warmup.','Reference snapshots not full daily coverage. No backtest certified.'])
    (old_dir/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2),flush=True)
