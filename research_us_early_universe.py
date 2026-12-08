"""Recover early dated US common-stock reference snapshots (no quotes or trading)."""
import json,os,hashlib,time
from pathlib import Path
from momentum2_data import Massive,DataBlocked
from momentum_core_data import atomic_json
ROOT=Path(os.environ['RUNNER_TEMP'])/'us-early-universe';ROOT.mkdir(exist_ok=True)
client=Massive();result=[]
for day in ('2020-12-01','2021-12-01','2022-12-01'):
    r={'date':day,'status':'DATA_BLOCKED'}
    try:
        rows=client.pages('/v3/reference/tickers',{'market':'stocks','type':'CS','active':'true','date':day,'limit':1000,'sort':'ticker','order':'asc'})
        if len(rows)<1000 or len({x.get('ticker') for x in rows})!=len(rows):raise DataBlocked('INCOMPLETE_OR_DUPLICATED_REFERENCE')
        atomic_json(ROOT/(day+'.json.gz'),{'date':day,'basis':'PIT_REFERENCE_V1','records':rows})
        r.update(status='VERIFIED_DATED_UNIVERSE',records=len(rows),eligible_exchange_count=sum(x.get('primary_exchange') in ('XNYS','XNAS','XASE') for x in rows),has_cik=sum(bool(x.get('cik')) for x in rows))
    except (DataBlocked,ValueError) as e:r['error']=str(e)
    result.append(r);print('US_EARLY_REFERENCE',json.dumps(r),flush=True)
summary={'status':'PARTIAL_REFERENCE_ONLY','snapshots':result,'api_calls':client.calls,'scope':'Three dated snapshots only; not full historical trading days. No production writes or broker calls.'}
(ROOT/'manifest.json').write_text(json.dumps(summary,indent=2));Path('research-us-early-universe-aggregate.json').write_text(json.dumps(summary,indent=2));print('US_EARLY_UNIVERSE_AGGREGATE',json.dumps(summary),flush=True)
