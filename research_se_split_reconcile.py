"""Reconcile historical quote adjustments against dated official Nasdaq prices.
Does not certify raw volume, payment dates or absent instruments. Research only.
"""
import json,os,math
from pathlib import Path
from collections import Counter
import pandas as pd
import exchange_calendars as xcals
root=Path(os.environ['RUNNER_TEMP']);out=root/'se-split-reconciled';out.mkdir(exist_ok=True)
source=root/'se-full-quote';mapping=json.loads((root/'se-identity'/'mapping.json').read_text())['anchors'];manifest=json.loads((source/'quote_manifest.json').read_text());cal=xcals.get_calendar('XSTO');last={d.strftime('%Y-%m'):d.strftime('%Y-%m-%d') for d in cal.sessions_in_range('2020-12-01','2026-11-30')}
rows=[]
for m in manifest:
    if not m.get('file'):continue
    f=pd.read_csv(source/'quotes'/m['file'],parse_dates=['date']).set_index('date');ratio=f['Stock Splits'].fillna(0).where(lambda x:x>0,1.0) if 'Stock Splits' in f else pd.Series(1.,index=f.index)
    factors=ratio.iloc[::-1].cumprod().iloc[::-1]/ratio # strictly subsequent splits, for reconstruction only
    pairs=[a for a in mapping[m['isin']] if a.get('close') and a['close']>0 and a['symbol'].strip().replace(' ','-').replace('.','-')+'.ST'==m['symbol']]
    actual=[]
    for a in pairs:
        d=last.get(a['month'])
        if d is None or pd.Timestamp(d) not in f.index:continue
        idx=pd.Timestamp(d);p=float(f.loc[idx,'Close']);actual.append((a['close'],p,p*float(factors.loc[idx])))
    if not actual:continue
    direct=sum(abs(p/x-1)<.005 for x,p,_ in actual);restored=sum(abs(p/x-1)<.005 for x,_,p in actual)
    status='UNRESOLVED'
    if m['ticker_multiple_isins']==1 and restored==len(actual) and restored>direct:status='SPLIT_RECONSTRUCTION_MATCH'
    elif m['ticker_multiple_isins']==1 and direct==len(actual):status='DIRECT_ANCHOR_MATCH'
    if status=='SPLIT_RECONSTRUCTION_MATCH':
        for k in ('Open','High','Low','Close'):f['Reconstructed_raw_'+k]=f[k]*factors
        f['split_factor']=factors;f.to_csv(out/m['file'])
    rows.append({'isin':m['isin'],'symbol':m['symbol'],'status':status,'historic_absence':m['historic_absence'],'direct_matches':direct,'reconstructed_matches':restored,'observed_anchors':len(actual),'split_events':int((ratio!=1).sum())})
summary={'status':'PARTIAL_RECONCILIATION_NO_CERTIFIED_RAW_PANEL','status_counts':dict(Counter(r['status'] for r in rows)),'new_distinct_split_reconciled_isins':len({r['isin'] for r in rows if r['status']=='SPLIT_RECONSTRUCTION_MATCH'}),'new_distinct_historical_absent_split_reconciled':len({r['isin'] for r in rows if r['status']=='SPLIT_RECONSTRUCTION_MATCH' and r['historic_absence']}),'assumptions':['Subsequent split factors undo historical restatement to compare with as-traded Nasdaq prices. No future information enters model ranking.','Raw volume and dividend payment dates still not certified. No full replay.']}
(out/'manifest.json').write_text(json.dumps(rows,indent=2));(out/'summary.json').write_text(json.dumps(summary,indent=2));Path('research-se-split-aggregate.json').write_text(json.dumps(summary,indent=2));print('SE_SPLIT_AGGREGATE',json.dumps(summary),flush=True)
