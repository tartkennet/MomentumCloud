"""Research-only PIT SEC profile reconstruction; never supplies production or certifies eligibility."""
import gzip,json,os,re,math
from pathlib import Path
from collections import Counter,defaultdict
from datetime import date
from momentum2_profiles import sic_sector
root=Path(os.environ['RUNNER_TEMP'])
out=root/'us-pit-profiles';out.mkdir(exist_ok=True)
cache=root/'research/cache'
def read(p):
    with (gzip.open(p,'rt') if p.suffix=='.gz' else p.open()) as f:return json.load(f)
def digits(s):
    return re.sub(r'[^0-9]','',str(s or ''))[:8]
def cik(s):return str(s or '').lstrip('0')
def positive(v):return isinstance(v,(int,float)) and math.isfinite(v) and v>0
def daynum(s):return date.fromisoformat(f'{s[:4]}-{s[4:6]}-{s[6:8]}')
subs=defaultdict(list);facts=defaultdict(list)
for p in sorted((root/'sec-history-bulk').glob('*.json.gz')):
    data=read(p)
    for r in data['submissions']:
        r['known']=max(digits(r['filed']),digits(r['accepted']))
        if len(r['known'])==8:subs[cik(r['cik'])].append(r)
    for r in data['share_facts']:
        r['known']=max(digits(r['filed']),digits(r['accepted']))
        if len(r['known'])==8 and r['qtrs']=='0' and len(digits(r['period_end']))==8:facts[cik(r['cik'])].append(r)
    del data
# Independent SEC companyfacts data only becomes eligible after its actual filing date.
extra=root/'sec-companyfacts'/'shares.jsonl.gz'
if extra.exists():
    acceptance={x['adsh']:x for rows in subs.values() for x in rows if x.get('adsh')}
    count=0
    with gzip.open(extra,'rt') as stream:
        for line in stream:
            x=json.loads(line)
            filing=acceptance.get(x['adsh'],{})
            x['accepted']=filing.get('accepted') or x['filed']
            x['known']=max(digits(x['filed']),digits(x['accepted']))
            x['qtrs']='0'
            if len(x['known'])==8 and len(digits(x['period_end']))==8:
                facts[cik(x['cik'])].append(x);count+=1
    print('SEC_COMPANYFACTS_FACTS_ADDED',count,flush=True)
refs={p.name[:10]:p for folder in (cache/'universe-v1',root/'recovered/universe-v1') for p in folder.glob('*.json.gz')}
split_path=cache/'momentum2-actions/splits.json'
splits=read(split_path) if split_path.exists() else {}
by_sym=defaultdict(list)
for r in splits.get('rows',[]):by_sym[r['ticker']].append(r)
summary=[]
for day,p in sorted(refs.items()):
    raw=cache/'raw-v1'/(day+'.json.gz')
    if not raw.exists():continue
    body=read(raw);reference=read(p)
    if body.get('basis')!='RAW' or body.get('date')!=day or reference.get('date')!=day or reference.get('basis')!='PIT_REFERENCE_V1':raise RuntimeError('invalid cache identity')
    bars=body['bars'];rows=[r for r in reference['records'] if r.get('type')=='CS' and r.get('primary_exchange') in ('XNYS','XNAS','XASE')]
    counts=Counter(cik(r.get('cik')) for r in rows);c=Counter();profiles=[]
    d=digits(day)
    for r in rows:
        t=r['ticker'];k=cik(r.get('cik'));px=(bars.get(t) or [None,None])[1]
        reason=None
        if not positive(px):reason='NO_RAW_CLOSE'
        elif not k:reason='NO_CIK'
        elif counts[k]!=1:reason='MULTI_COMMON_CLASS'
        else:
            ss=[x for x in subs[k] if x['known']<d]
            fs=[x for x in facts[k] if x['known']<d and digits(x['period_end'])<=d and 0<=(daynum(d)-daynum(digits(x['period_end']))).days<=120]
            if not ss:reason='NO_PRIOR_SIC'
            elif not fs:reason='NO_FRESH_PRIOR_SHARE_FACT'
            else:
                s=max(ss,key=lambda x:x['known'])
                sector=sic_sector(s['sic'])
                es=[x for x in fs if x['tag']=='EntityCommonStockSharesOutstanding'] or fs
                latest=max((digits(x['period_end']),x['known']) for x in es)
                batch=[x for x in es if (digits(x['period_end']),x['known'])==latest]
                if len({x['value'] for x in batch})!=1:reason='AMBIGUOUS_SHARE_FACT'
                elif sector=='Unclassified':reason='UNCLASSIFIED_SIC'
                else:
                    f=batch[0];end=daynum(latest[0]).isoformat()
                    if splits.get('start','9999')>end or splits.get('through','0000')<day:reason='SPLIT_COVERAGE_UNVERIFIED'
                    else:
                        factor=math.prod(x['split_to']/x['split_from'] for x in by_sym[t] if end<x['execution_date']<=day)
                        cap=px*f['value']*factor
                        label='ESTIMATE_ABOVE_SEC_FALLBACK_MARGIN' if cap>450e6 else 'NEEDS_VENDOR_CAP_AT_OR_BELOW_MARGIN'
                        c[label]+=1
                        profiles.append(dict(ticker=t,cik=k,date=day,raw_close=px,estimated_cap=cap,sector=sector,sic=s['sic'],sic_filing=s['filed'],sic_accepted=s['accepted'],shares=f['value'],shares_date=end,shares_filing=f['filed'],shares_accepted=f['accepted'],accession=f['adsh'],share_tag=f['tag'],split_factor=factor,status=label))
        if reason:c[reason]+=1
    row={'date':day,'universe':len(rows),'profiles':len(profiles),'counts':dict(c)}
    with gzip.open(out/(day+'.json.gz'),'wt') as f:json.dump({'summary':row,'profiles':profiles},f,allow_nan=False)
    summary.append(row);print('PIT_DAY',json.dumps(row),flush=True)
total=Counter()
for r in summary:total.update(r['counts'])
report={'status':'PARTIAL_PIT_ESTIMATES_NEVER_CERTIFIED_ELIGIBILITY','reference_raw_intersections':len(summary),'instrument_date_observations':sum(r['universe'] for r in summary),'estimated_profiles':sum(r['profiles'] for r in summary),'counts':dict(total),'split_coverage':{k:splits.get(k) for k in ('start','through')},'days':summary,'limitations':['Single listed common class does not guarantee reconciled issuer shares or stable ticker identity.','Prior acceptance day cutoff, 120-day freshness, production SEC cap margin and sector mapping.','Not a backtest or certified profile panel.']}
(out/'manifest.json').write_text(json.dumps(report,indent=2));Path('research-us-pit-profiles-aggregate.json').write_text(json.dumps(report,indent=2));print('US_PIT_PROFILE_AGGREGATE',json.dumps({k:v for k,v in report.items() if k!='days'}),flush=True)
