"""Bounded public-page tests for historical delisted Swedish stocks and corporate actions."""
import io,json,os,hashlib,re,time
from pathlib import Path
import pandas as pd
import requests
ROOT=Path(os.environ['RUNNER_TEMP'])/'se-public-delisted';ROOT.mkdir(exist_ok=True)
SOURCES=[('ICA','https://www.investing.com/equities/hakon-invest-historical-data','2022-01-13'),('SWMA','https://www.investing.com/equities/swedish-match-historical-data','2022-12-30'),('KINDsdb','https://www.investing.com/equities/unibet-group-plc-historical-data','2024-11-11'),('KUNGS','https://www.investing.com/equities/kungsleden-ab-historical-data',None)]
ACTIONS=['https://www.skatteverket.se/privat/skatter/vardepapper/aktiehistorik/k/kungsleden.4.4616442f109bb3f41f380004684.html','https://www.skatteverket.se/privat/skatter/vardepapper/aktiehistorik/i/icagruppen.4.4616442f109bb3f41f380002360.html']
results=[]
for sym,url,anchor in SOURCES:
    r={'symbol':sym,'source':url,'status':'UNAVAILABLE'}
    try:
        resp=requests.get(url,timeout=(8,20));r['http']=resp.status_code
        if resp.status_code==200:
            # Never mistake search/results tables, another market or an adjusted series for verified raw data.
            if 'Stockholm' not in resp.text or 'SEK' not in resp.text:raise ValueError('VENUE_OR_CURRENCY_NOT_VERIFIED')
            tables=pd.read_html(io.StringIO(resp.text)); candidates=[]
            for t in tables:
                cols={str(c).strip().lower():c for c in t.columns}
                if all(k in cols for k in ('date','price','open','high','low')):
                    dates=pd.to_datetime(t[cols['date']],errors='coerce'); t=t.loc[dates.notna()].copy();t['date_iso']=dates[dates.notna()].dt.strftime('%Y-%m-%d')
                    if len(t):candidates.append(t)
            if candidates:
                t=max(candidates,key=len);payload=t.to_csv(index=False).encode();(ROOT/(sym+'.csv')).write_bytes(payload)
                r.update(status='PUBLIC_DATED_OHLC_UNVERIFIED_ADJUSTMENT',rows=len(t),first=min(t['date_iso']),last=max(t['date_iso']),anchor_present=anchor in set(t['date_iso']) if anchor else None,sha256=hashlib.sha256(payload).hexdigest())
            else:r['status']='NO_HISTORICAL_TABLE'
    except (requests.RequestException,ValueError,TypeError) as e:r['error']=type(e).__name__
    results.append(r);time.sleep(.4)
acts=[]
for i,url in enumerate(ACTIONS):
    r={'source':url,'status':'UNAVAILABLE'}
    try:
        response=requests.get(url,timeout=(8,20));r['http']=response.status_code
        if response.status_code==200:
            tables=pd.read_html(io.StringIO(response.text));out=[]
            for t in tables:
                for _,row in t.iterrows():
                    values=[str(v) for v in row if pd.notna(v)]
                    if values and any(re.search(r'\b202[1-6]\b',v) for v in values):out.append(values)
            if out:
                data=json.dumps(out,ensure_ascii=False).encode();(ROOT/f'action-{i}.json').write_bytes(data);r.update(status='OFFICIAL_HISTORICAL_ACTION_ROWS',rows=len(out),sha256=hashlib.sha256(data).hexdigest())
    except (requests.RequestException,ValueError,TypeError) as e:r['error']=type(e).__name__
    acts.append(r)
summary={'status':'PARTIAL_SOURCE_PROBE','price_sources':results,'action_sources':acts,'limitations':['Only publicly visible page contents, no bypass of access controls. Missing adjustments and gaps are not accepted as replay-ready.','Corporate event texts require dated structured reconciliation.']}
(ROOT/'manifest.json').write_text(json.dumps(summary,indent=2));Path('research-se-public-delisted-aggregate.json').write_text(json.dumps(summary,indent=2));print('SE_PUBLIC_DELISTED_AGGREGATE',json.dumps(summary),flush=True)
