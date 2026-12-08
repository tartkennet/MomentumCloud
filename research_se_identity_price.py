"""Match historical Swedish instrument IDs to dated quote records; no production writes."""
import gzip,json,re,os,math,logging,time
from pathlib import Path
from collections import Counter,defaultdict
import pandas as pd
import yfinance as yf
import requests
import exchange_calendars as xcals
logging.getLogger('yfinance').setLevel(logging.CRITICAL)
root=Path(os.environ['RUNNER_TEMP']); out=root/'se-identity';out.mkdir(exist_ok=True)
esma={p.name[:10]:json.load(gzip.open(p,'rt'))['records'] for p in (root/'esma').glob('*.json.gz')}
old=set().union(*({r['isin'] for r in rows} for d,rows in esma.items() if d<'2026-12-05'))
latest={r['isin'] for r in esma['2026-12-05']}; absent=old-latest
refs={r['isin']:r for d in sorted(esma) for r in esma[d]}
anchors=defaultdict(list); schemas=[]
for p in sorted((root/'nasdaq').glob('*/*.*')):
    if p.suffix not in ('.xls','.xlsx'):continue
    book=pd.ExcelFile(p)
    for sheet in book.sheet_names:
        df=pd.read_excel(book,sheet_name=sheet,header=None,dtype=object)
        for i in range(min(25,len(df))):
            labels=[' '.join(str(x).strip().lower().split()) for x in df.iloc[i]]
            ii=next((j for j,x in enumerate(labels) if re.fullmatch(r'isin(?: code)?',x)),None)
            if ii is None:continue
            tj=next((j for j,x in enumerate(labels) if re.search(r'^(ticker|symbol|short name|order book name|orderbook name|orderbook|order book|instrument short name)(?: code)?$',x)),None)
            cj=next((j for j,x in enumerate(labels) if re.fullmatch(r'latest paid|last paid|close|closing price',x)),None)
            cur=next((j for j,x in enumerate(labels) if re.fullmatch(r'curr- ?ency|currency',x)),None)
            cap=next((j for j,x in enumerate(labels) if x=='market cap'),None)
            sec=next((j for j,x in enumerate(labels) if x=='super sector'),None)
            shares=next((j for j,x in enumerate(labels) if x=='no of shares listed'),None)
            schemas.append({'file':p.name,'sheet':sheet,'headers':[x for x in labels if x!='nan'],'ticker_col':tj,'close_col':cj,'example_codes':[str(x) for x in df.iloc[i+1:i+4,tj]] if tj is not None else []})
            if tj is not None:
                for _,r in df.iloc[i+1:].iterrows():
                    isin=str(r.iloc[ii]).strip(); tick=str(r.iloc[tj]).strip()
                    if isin not in refs or not tick or tick=='nan' or cur is None or str(r.iloc[cur]).strip()!='SEK':continue
                    if not re.search('[a-zA-Z]',tick):continue
                    close=None
                    if cj is not None:
                        try:close=float(r.iloc[cj])
                        except (ValueError,TypeError):pass
                    def num(col):
                        try:
                            v=float(r.iloc[col]);return v if math.isfinite(v) else None
                        except (ValueError,TypeError,IndexError):return None
                    anchors[isin].append({'market_cap_reported':num(cap),'shares_listed':num(shares),'sector':str(r.iloc[sec]) if sec is not None else None,'month':p.stem,'symbol':tick,'close':close if close and math.isfinite(close) else None,'file':p.name,'sheet':sheet})
            break
# Recover candidate symbols from verified exchange mappings first. Missing mappings are not guessed.
selected=sorted(absent & set(anchors)); control=sorted(latest & set(anchors))[:4]
# Fixed deterministic sample across historical absences; never select on price performance.
if len(selected)>20:selected=[selected[round(i*(len(selected)-1)/19)] for i in range(20)]
res=[]; quote_dir=out/'quotes';quote_dir.mkdir(exist_ok=True)
for isin in selected+control:
    record=refs[isin]; pairs=sorted(anchors[isin],key=lambda a:a['month']); raw=pairs[-1]['symbol']; sym=raw.replace(' ','-').replace('.','-')+'.ST'
    try:
        obj=yf.Ticker(sym); frame=obj.history(start='2020-12-01',end='2026-12-01',auto_adjust=False,actions=True,raise_errors=True,timeout=12)
        if frame.empty:raise ValueError('EMPTY')
        frame.index=pd.to_datetime(frame.index).tz_localize(None); idx=pd.Index(frame.index.strftime('%Y-%m-%d'))
        date_match=0; mismatches=0
        for a in pairs:
            if not a['close']:continue
            month=frame[frame.index.strftime('%Y-%m')==a['month']]
            if len(month):
                price=float(month.iloc[-1]['Close'])
                if abs(price/a['close']-1)<.005:date_match+=1
                else:mismatches+=1
        status='IDENTITY_PRICE_ANCHOR_MATCH' if date_match>0 and mismatches==0 else 'UNVERIFIED_PRICE_IDENTITY_OR_ADJUSTMENT'
        frame.to_csv(quote_dir/(isin+'.csv'));res.append({'isin':isin,'symbol':sym,'missing_latest_snapshot':isin in absent,'status':status,'rows':len(frame),'first':idx[0],'last':idx[-1],'matching_anchors':date_match,'nonmatching_anchors':mismatches,'source':'Yahoo Finance split-adjusted historical OHLC; not raw until reconciled'})
    except Exception as e:res.append({'isin':isin,'symbol':sym,'missing_latest_snapshot':isin in absent,'status':'UNAVAILABLE','error':type(e).__name__})
    time.sleep(.15)
summary={'status':'PARTIAL_IDENTITY_AND_PRICE_RECOVERY','historical_isins':len(old),'current_isins':len(latest),'old_absent_latest':len(absent),'exchange_mapped':len(anchors),'historical_absent_mapped':len(absent&set(anchors)),'mapped_observations':sum(map(len,anchors.values())), 'sample_attempts':len(res),'sample_summary':dict(Counter(r['status'] for r in res)),'absent_sample_summary':dict(Counter(r['status'] for r in res if r['missing_latest_snapshot'])),'exceptions':dict(Counter(r.get('error','') for r in res if r['status']=='UNAVAILABLE')),'schema_examples':schemas[:12],'samples':res,'notes':['Absence in latest snapshot is not by itself proof of delisting.','Yahoo historical OHLC is split-adjusted; even matched rows must be reconciled to corporate actions before raw replay.','No invented price data or orders.']}
(out/'mapping.json').write_text(json.dumps({'anchors':anchors,'references':refs,'historical_absent':sorted(absent)},allow_nan=False));(out/'manifest.json').write_text(json.dumps(summary,indent=2));Path('research-se-identity-aggregate.json').write_text(json.dumps(summary,indent=2));print('SE_IDENTITY_AGGREGATE',json.dumps({k:v for k,v in summary.items() if k!='samples'}),flush=True)
