"""Incrementally retain free end-of-day candidate quote histories privately.

Identity comes from exchange ISIN anchors, not guessed company names. Yahoo
prices remain provisional until official session OHLC, corporate actions,
current profiles and the complete universe are reconciled.
"""
import json,os,math,logging,time,subprocess
from pathlib import Path
from datetime import datetime,timedelta
from collections import Counter
import pandas as pd
import yfinance as yf
import exchange_calendars as xcals
from cache_momentum_inputs import transfer
ROOT=Path(os.environ["RUNNER_TEMP"])
logging.getLogger("yfinance").setLevel(logging.CRITICAL)
def main():
    obs=json.loads(Path("se-observation.json").read_text())
    if obs.get("non_trading_day") or not (ROOT/"se-current-reference.json").exists():return
    mapping=ROOT/"se-identity";mapping.mkdir(exist_ok=True)
    asset="sweden_identity_source_48137779748.sealed"
    sealed=ROOT/asset
    try:
        # Prefer durable encrypted archive; the research artifact itself expires.
        cmd=["gh","release","download","momentum2-paper-inputs-v1","--pattern",asset,"--output",str(sealed)]
        if subprocess.run(cmd,capture_output=True,timeout=60).returncode:
            subprocess.run(["gh","run","download","48137779748","--name","research-se-identity","--dir",str(ROOT/"identity-download")],check=True,timeout=120)
            candidates=list((ROOT/"identity-download").rglob("se-identity.sealed"))
            if len(candidates)!=1:raise ValueError("IDENTITY_ARTIFACT_UNAVAILABLE")
            sealed.write_bytes(candidates[0].read_bytes())
            subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(sealed)],check=True,timeout=120)
        transfer("unseal",mapping,sealed)
        mp=json.loads(next(mapping.rglob("mapping.json")).read_text())
    except Exception as e:
        obs["sources"]["Yahoo_history"]={"status":"IDENTITY_ARCHIVE_UNAVAILABLE","reason":type(e).__name__}
        Path("se-observation.json").write_text(json.dumps(obs));return
    records=json.loads((ROOT/"se-current-reference.json").read_text()); day=obs["expected_price_as_of"]; anchors=mp["anchors"]
    by_symbol={}; ambiguity=set()
    for rec in records:
        isin=rec["isin"]; pairs=[p for p in anchors.get(isin,[]) if p.get("month","9999")<=day[:7]]
        if not pairs:continue
        last=max(pairs,key=lambda p:p["month"]); symbol=last["symbol"].strip().replace(" ","-").replace(".","-")+".ST"
        if symbol in by_symbol and by_symbol[symbol]["isin"]!=isin:ambiguity.add(symbol)
        by_symbol[symbol]=dict(isin=isin,pairs=pairs,issuer=rec["issuer_lei"])
    for s in ambiguity:by_symbol.pop(s,None)
    out=ROOT/"se-daily-quotes";out.mkdir(exist_ok=True)
    cal=xcals.get_calendar("XSTO")
    begin=str((datetime.fromisoformat(day)-timedelta(days=450)).date())
    days=[str(x.date()) for x in cal.sessions_in_range(begin,day)];month_last={d[:7]:d for d in days}
    end=str((datetime.fromisoformat(day)+timedelta(days=1)).date())
    counts=Counter(); samples=[]; deadline=time.monotonic()+540
    for i in range(0,len(by_symbol),35):
        if time.monotonic()>deadline:break
        syms=sorted(by_symbol)[i:i+35]
        try:frame=yf.download(syms,start=begin,end=end,auto_adjust=False,actions=True,group_by="ticker",threads=4,progress=False,timeout=14)
        except Exception:frame=pd.DataFrame()
        for symbol in syms:
            counts["attempted"]+=1
            identity=by_symbol[symbol]; isin=identity["isin"]
            try:
                f=frame[symbol].dropna(subset=["Close","Open","High","Low","Volume"]).copy()
                if f.empty:raise ValueError("EMPTY")
                f.index=pd.to_datetime(f.index).tz_localize(None); f.index.name="date"
                f.to_csv(out/(isin+".csv"));counts["downloaded"]+=1
                last=f.index[-1].strftime("%Y-%m-%d")
                if last!=day:counts["stale_close"]+=1;continue
                counts["same_day_source_close"]+=1
                checks=[]
                for a in identity["pairs"]:
                    d=month_last.get(a["month"])
                    if d and a.get("close") and pd.Timestamp(d) in f.index and a["month"]<day[:7]:
                        checks.append(abs(float(f.loc[pd.Timestamp(d),"Close"])/a["close"]-1)<.005)
                if checks and all(checks):counts["dated_identity_anchor_matched"]+=1
                else:counts["identity_or_split_unresolved"]+=1
            except Exception:counts["unavailable"]+=1
        print("SWEDEN_QUOTES_PROGRESS",min(i+35,len(by_symbol)),len(by_symbol),dict(counts),flush=True)
    obs["sources"]["Yahoo_history"]={"status":"PROVISIONAL_NOT_EXECUTABLE","as_of":day,"mapped":len(by_symbol),"ambiguous_symbols":len(ambiguity),**counts}
    (out/"manifest.json").write_text(json.dumps(obs["sources"]["Yahoo_history"]))
    (out/"reference.json").write_text(json.dumps(records))
    obs["screening"]["provisional_same_day_quotes"]=counts["same_day_source_close"]
    obs["screening"]["dated_identity_anchor_matched"]=counts["dated_identity_anchor_matched"]
    Path("se-observation.json").write_text(json.dumps(obs))
if __name__=="__main__":
    try:main()
    except Exception as e:
        obs=json.loads(Path("se-observation.json").read_text());obs.setdefault("sources",{})["Yahoo_history"]={"status":"SOURCE_CHECK_FAILED","reason":type(e).__name__};Path("se-observation.json").write_text(json.dumps(obs))
