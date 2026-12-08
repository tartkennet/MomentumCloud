"""Recover actual total-return indices (not ETF proxies) from public dated sources."""
import argparse, io, json, math, hashlib
from pathlib import Path
import pandas as pd
import requests
import exchange_calendars as xcals
import yfinance as yf
START='2020-12-01'; END='2026-11-30'

def fred(code):
    url='https://fred.stlouisfed.org/graph/fredgraph.csv'
    r=requests.get(url,params={'id':code,'cosd':START,'coed':END},timeout=(10,45));r.raise_for_status()
    df=pd.read_csv(io.BytesIO(r.content));return dict(zip(df.iloc[:,0].astype(str),pd.to_numeric(df[code],errors='coerce'))),url

def yahoo(code):
    df=yf.Ticker(code).history(start=START,end='2026-12-01',auto_adjust=False,raise_errors=True)
    return dict(zip(df.index.strftime('%Y-%m-%d'),df['Close'])),'https://finance.yahoo.com/quote/%5ESP500TR/history/'

def validate(values,source,market,official_anchor):
    rows={d:float(v) for d,v in values.items() if START<=d<=END and isinstance(v,(float,int)) and math.isfinite(v) and v>0}
    dates=[d.date().isoformat() for d in xcals.get_calendar(market).sessions_in_range(START,END)]
    missing=sorted(set(dates)-set(rows));anchor=rows.get(END)
    if anchor is None or abs(anchor-official_anchor)>.1:raise ValueError('ANCHOR_MISMATCH')
    return rows,dict(status='VERIFIED_DATED_LEVELS' if not missing else 'VERIFIED_DATED_LEVELS_WITH_GAPS',source=source,expected_sessions=len(dates),verified_sessions=len(set(dates)&set(rows)),missing_sessions=len(missing),first=min(rows),last=max(rows),anchor=anchor,missing_dates=missing)

def main(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True);summary={}
    for key,fn,code,market,anchor in [('OMXSGI',fred,'NASDAQOMXSGI','XSTO',609.24),('NASDAQ100TR',fred,'NASDAQXNDX','XNYS',33106.19),('SP500TR',yahoo,'^SP500TR','XNYS',16500.53)]:
        try:
            vals,url=fn(code);rows,meta=validate(vals,url,market,anchor)
            path=root/(key+'.json');path.write_text(json.dumps({'index':key,'source':url,'levels':rows},sort_keys=True));meta['sha256']=hashlib.sha256(path.read_bytes()).hexdigest();summary[key]=meta
        except Exception as e:summary[key]={'status':'DATA_BLOCKED','reason':type(e).__name__}
    (root/'source_manifest.json').write_text(json.dumps(summary,indent=2));Path('research-benchmarks-aggregate.json').write_text(json.dumps(summary,indent=2));print('BENCHMARK_RECOVERY_AGGREGATE',json.dumps(summary),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);a=p.parse_args();main(a.out)
