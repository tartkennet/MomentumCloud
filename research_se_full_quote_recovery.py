"""Recover all exchange-mapped Swedish price histories, with independent dated anchors.
Research only: never treats split-adjusted Yahoo as raw or claims complete market coverage.
"""
import json,os,math,logging,time
from pathlib import Path
from collections import Counter,defaultdict
import pandas as pd
import yfinance as yf
import exchange_calendars as xcals
root=Path(os.environ['RUNNER_TEMP']);out=root/'se-full-quote';out.mkdir(exist_ok=True)
qdir=out/'quotes';qdir.mkdir(exist_ok=True)
logging.getLogger('yfinance').setLevel(logging.CRITICAL)
m=json.loads((root/'se-identity'/'mapping.json').read_text());anchors=m['anchors'];refs=m['references'];absent=set(m['historical_absent'])
cal=xcals.get_calendar('XSTO');days=cal.sessions_in_range('2020-12-01','2026-11-30');last_of_month={d.strftime('%Y-%m'):d.strftime('%Y-%m-%d') for d in days}
# A ticker may have been recycled. Carry all ISIN identities and cross-check dated prices, never merge.
symbols=defaultdict(list)
for isin,entries in anchors.items():
    for r in entries:
        t=r['symbol'].strip().replace(' ','-').replace('.','-')+'.ST'
        if t and isin not in symbols[t]:symbols[t].append(isin)
result=[]
for i in range(0,len(symbols),35):
    syms=sorted(symbols)[i:i+35]
    try:
        batch=yf.download(syms,start='2020-12-01',end='2026-12-01',auto_adjust=False,actions=True,group_by='ticker',threads=4,progress=False,timeout=18)
    except Exception:batch=pd.DataFrame()
    for t in syms:
        try:
            frame=batch[t].dropna(subset=['Close','Open','High','Low','Volume']).copy()
            if frame.empty:raise ValueError('EMPTY')
            frame.index=pd.to_datetime(frame.index).tz_localize(None);frame.index.name='date';span=(frame.index[0].strftime('%Y-%m-%d'),frame.index[-1].strftime('%Y-%m-%d'))
        except Exception:
            result.extend({'isin':isin,'symbol':t,'status':'UNAVAILABLE','historic_absence':isin in absent} for isin in symbols[t]);continue
        for isin in symbols[t]:
            pairs=[a for a in anchors[isin] if a['symbol'].strip().replace(' ','-').replace('.','-')+'.ST'==t and a.get('close') and a['close']>0]
            matches=0;bad=0;missing=0
            for a in pairs:
                d=last_of_month.get(a['month'])
                if d is None or pd.Timestamp(d) not in frame.index:missing+=1;continue
                f=float(frame.loc[pd.Timestamp(d),'Close'])
                if abs(f/a['close']-1)<.005:matches+=1
                else:bad+=1
            status='DATED_ANCHOR_MATCH' if matches>=1 and bad==0 and len(symbols[t])==1 else 'UNVERIFIED_IDENTITY_OR_SPLIT_ADJUSTMENT'
            # Keep source data for further review, never present an unverified series as raw prices.
            filename=isin+'-'+str(sorted(symbols).index(t))+'.csv';frame.to_csv(qdir/filename)
            result.append({'isin':isin,'symbol':t,'status':status,'historic_absence':isin in absent,'rows':len(frame),'first':span[0],'last':span[1],'matches':matches,'mismatches':bad,'missing_anchors':missing,'ticker_multiple_isins':len(symbols[t]),'file':filename})
    print('SE_QUOTE_PROGRESS',min(i+35,len(symbols)),len(symbols),flush=True);time.sleep(.4)
summary={'status':'PARTIAL_SOURCE_RECOVERY_NOT_RAW_REPLAY','mapped_isins':len(anchors),'historical_absent_isins':len(absent),'symbols_attempted':len(symbols),'isin_symbol_pairs':len(result),'statuses':dict(Counter(r['status'] for r in result)),'distinct_isins_with_matched_anchors':len({r['isin'] for r in result if r['status']=='DATED_ANCHOR_MATCH'}),'distinct_historical_absent_isins_with_match':len({r['isin'] for r in result if r['historic_absence'] and r['status']=='DATED_ANCHOR_MATCH'}),'downloaded_rows':sum(r.get('rows',0) for r in result),'limits':['Historical Yahoo OHLC may be split-adjusted; anchor match is not proof of complete raw history','Missing delisted quotes not substituted or zero-filled','No historical strategy results or orders']}
(out/'quote_manifest.json').write_text(json.dumps(result,indent=2));(out/'summary.json').write_text(json.dumps(summary,indent=2));Path('research-se-full-quote-aggregate.json').write_text(json.dumps(summary,indent=2));print('SE_FULL_QUOTE_AGGREGATE',json.dumps(summary),flush=True)
