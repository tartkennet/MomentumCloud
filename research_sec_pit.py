"""Research-only recovery of filing-date-correct SEC historical metadata."""
import csv,hashlib,io,json,tempfile,zipfile,os
from pathlib import Path
import requests
from datetime import datetime
Q='2021q4'
URL=f'https://www.sec.gov/files/dera/data/financial-statement-data-sets/{Q}.zip'
ASOF='2022-01-03'
headers={'User-Agent':'MomentumCloud personal research contact research@momentum-cloud.vercel.app','Accept-Encoding':'gzip, deflate'}
out=Path(os.environ['RUNNER_TEMP'])/'sec-historical';out.mkdir(exist_ok=True)
result={'quarter':Q,'source':URL,'as_of':ASOF,'status':'DATA_BLOCKED'}
try:
    with tempfile.TemporaryFile() as f:
        h=hashlib.sha256();n=0
        with requests.get(URL,headers=headers,stream=True,timeout=(10,60)) as r:
            r.raise_for_status()
            for b in r.iter_content(1024*1024):
                n+=len(b)
                if n>140*1024*1024:raise ValueError('SIZE_LIMIT')
                h.update(b);f.write(b)
        f.seek(0)
        with zipfile.ZipFile(f) as z:
            subs={}
            for r in csv.DictReader(io.TextIOWrapper(z.open('sub.txt'),encoding='utf-8'),delimiter='\t'):
                if r.get('filed','') and r['filed']<=ASOF.replace('-','') and r.get('sic') and r.get('cik'):
                    subs[r['adsh']]={k:r.get(k) for k in ('cik','sic','filed','accepted','period','form','adsh')}
            shares=[]
            tags={}
            for r in csv.DictReader(io.TextIOWrapper(z.open('num.txt'),encoding='utf-8'),delimiter='\t'):
                if r.get('tag') not in ('EntityCommonStockSharesOutstanding','CommonStockSharesOutstanding'):continue
                if r.get('adsh') not in subs or r.get('uom')!='shares' or r.get('ddate','99999999')>ASOF.replace('-','') or r.get('coreg'):continue
                try:v=float(r['value'])
                except (ValueError,TypeError):continue
                if v<=0:continue
                shares.append(dict(subs[r['adsh']],tag=r['tag'],value=v,period_end=r['ddate']))
                tags[r['tag']]=tags.get(r['tag'],0)+1
            (out/'historical_sic.json').write_text(json.dumps(list(subs.values())))
            (out/'shares_facts.json').write_text(json.dumps(shares))
            result.update(status='VERIFIED_FILING_DATE_METADATA_PARTIAL',sha256=h.hexdigest(),submission_records=len(subs),unique_sic_issuers=len({r['cik'] for r in subs.values()}),share_fact_records=len(shares),unique_share_issuers=len({r['cik'] for r in shares}),share_tags=tags,limitations=['Quarter only; need other quarters and issuer share-class reconciliation','Raw fundamental facts not daily market caps; no future filings used'])
except requests.RequestException as e:result['error']='HTTP_'+str(e.response.status_code) if e.response is not None else type(e).__name__
except (ValueError,KeyError,zipfile.BadZipFile) as e:result['error']=type(e).__name__+':'+str(e)[:100]
(out/'manifest.json').write_text(json.dumps(result,indent=2))
Path('research-sec-pit-aggregate.json').write_text(json.dumps(result,indent=2))
print('SEC_PIT_AGGREGATE',json.dumps(result),flush=True)
