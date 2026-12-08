"""Read official as-filed SEC quarterly metadata for the full historical research window."""
import csv,hashlib,io,json,tempfile,zipfile,os,math,gzip,time,concurrent.futures
from pathlib import Path
from collections import Counter
import requests
ROOT=Path(os.environ['RUNNER_TEMP'])/'sec-history-bulk';ROOT.mkdir(exist_ok=True)
HEADERS={'User-Agent':'MomentumCloud personal research contact research@momentum-cloud.vercel.app','Accept-Encoding':'gzip, deflate'}
QUARTERS=[f'{y}q{q}' for y in range(2020,2027) for q in range(1,5) if (y,q)>=(2020,3) and (y,q)<=(2026,3)]
BASE='https://www.sec.gov/files/dera/data/financial-statement-data-sets/'
def retrieve(q):
    url=BASE+q+'.zip';res={'quarter':q,'source':url,'status':'DATA_BLOCKED'}
    try:
        with tempfile.TemporaryFile() as f:
            h=hashlib.sha256();n=0
            with requests.get(url,headers=HEADERS,stream=True,timeout=(10,60)) as r:
                r.raise_for_status()
                for b in r.iter_content(1024*1024):
                    n+=len(b)
                    if n>180*1024*1024:raise ValueError('SIZE_LIMIT')
                    h.update(b);f.write(b)
            f.seek(0)
            with zipfile.ZipFile(f) as z:
                subs={}
                for row in csv.DictReader(io.TextIOWrapper(z.open('sub.txt'),encoding='utf-8'),delimiter='\t'):
                    if row.get('filed') and row.get('accepted') and row.get('sic') and row.get('cik'):
                        subs[row['adsh']]={k:row.get(k) for k in ('cik','sic','filed','accepted','period','form','adsh')}
                facts=[];tags=Counter()
                for row in csv.DictReader(io.TextIOWrapper(z.open('num.txt'),encoding='utf-8'),delimiter='\t'):
                    tag=row.get('tag')
                    if tag not in ('EntityCommonStockSharesOutstanding','CommonStockSharesOutstanding'):continue
                    if row.get('adsh') not in subs or row.get('uom')!='shares' or row.get('coreg') or not row.get('ddate'):continue
                    try:v=float(row['value'])
                    except (ValueError,TypeError):continue
                    if not math.isfinite(v) or v<=0:continue
                    facts.append(dict(subs[row['adsh']],tag=tag,value=v,period_end=row['ddate'],qtrs=row.get('qtrs'),version=row.get('version'),dimensions=row.get('dimh')));tags[tag]+=1
                payload={'source':url,'sha256':h.hexdigest(),'submissions':list(subs.values()),'share_facts':facts}
                with gzip.open(ROOT/(q+'.json.gz'),'wt') as f:json.dump(payload,f,allow_nan=False)
                res.update(status='VERIFIED_FILED_METADATA',bytes=n,sha256=h.hexdigest(),submission_records=len(subs),unique_sic_issuers=len({r['cik'] for r in subs.values()}),share_fact_records=len(facts),unique_share_issuers=len({r['cik'] for r in facts}),share_tags=dict(tags))
    except requests.RequestException as e:res['error']='HTTP_'+str(e.response.status_code) if e.response is not None else type(e).__name__
    except (ValueError,KeyError,zipfile.BadZipFile) as e:res['error']=type(e).__name__+':'+str(e)[:100]
    print('SEC_QUARTER',q,res['status'],res.get('unique_share_issuers',0),flush=True);return res
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(retrieve,QUARTERS))
good=[r for r in results if r['status']=='VERIFIED_FILED_METADATA'];unique=set();shared=set()
for row in good:
    with gzip.open(ROOT/(row['quarter']+'.json.gz'),'rt') as f:data=json.load(f)
    unique.update(x['cik'] for x in data['submissions']);shared.update(x['cik'] for x in data['share_facts'])
summary={'status':'PARTIAL_SOURCE_RECOVERY_NOT_DAILY_PROFILES','attempted_quarters':len(QUARTERS),'verified_quarters':len(good),'unique_issuers':len(unique),'unique_share_issuers':len(shared),'submissions':sum(r['submission_records'] for r in good),'share_facts':sum(r['share_fact_records'] for r in good),'quarters':results,'limitations':['Official facts are retained as filed with actual acceptance dates; do not use before filing','Issuer shares are not necessarily listing shares; multi-class cases require reconciliation','Daily market cap requires raw close and intervening splits; no historical screen certified by this alone']}
(ROOT/'manifest.json').write_text(json.dumps(summary,indent=2));Path('research-sec-history-bulk-aggregate.json').write_text(json.dumps(summary,indent=2));print('SEC_HISTORY_BULK_AGGREGATE',json.dumps(summary),flush=True)
