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
import momentum2_strategy as strategy
import yfinance as yf
import exchange_calendars as xcals
from cache_momentum_inputs import transfer
ROOT=Path(os.environ["RUNNER_TEMP"])
logging.getLogger("yfinance").setLevel(logging.CRITICAL)
def main():
    obs=json.loads(Path("se-observation.json").read_text())
    if not (ROOT/"se-current-reference.json").exists():
        obs.setdefault("sources",{})["Yahoo_history"]={"status":"IDENTITY_REFERENCE_UNAVAILABLE"}
        Path("se-observation.json").write_text(json.dumps(obs))
        return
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
    by_symbol={}; ambiguity=set(); unmapped=[]
    for rec in records:
        isin=rec["isin"]; pairs=[p for p in anchors.get(isin,[]) if p.get("month","9999")<day[:7]]
        if not pairs:unmapped.append(rec);continue
        last=max(pairs,key=lambda p:p["month"]); symbol=last["symbol"].strip().replace(" ","-").replace(".","-")+".ST"
        if symbol in by_symbol and by_symbol[symbol]["isin"]!=isin:ambiguity.add(symbol)
        by_symbol[symbol]=dict(isin=isin,pairs=pairs,issuer=rec["issuer_lei"])
    for s in ambiguity:by_symbol.pop(s,None)
    recovered=0
    for rec in unmapped:
        isin=rec["isin"]
        try:
            # Search by exact instrument identifier, not a guessed ticker.
            result=yf.Search(isin,max_results=6).quotes
            matches=[x for x in result if x.get("symbol","").endswith(".ST") and str(x.get("isin","")).upper()==isin]
            if len(matches)==1 and matches[0]["symbol"] not in by_symbol and matches[0]["symbol"] not in ambiguity:
                by_symbol[matches[0]["symbol"]]={"isin":isin,"pairs":[],"issuer":rec["issuer_lei"]}
                recovered+=1
        except Exception:pass
    out=ROOT/"se-daily-quotes";out.mkdir(exist_ok=True)
    cal=xcals.get_calendar("XSTO")
    begin=str((datetime.fromisoformat(day)-timedelta(days=450)).date())
    days=[str(x.date()) for x in cal.sessions_in_range(begin,day)];month_last={d[:7]:d for d in days}
    end=str((datetime.fromisoformat(day)+timedelta(days=1)).date())
    counts=Counter(); provisional=[]; estimated=[]; eligibility_reasons=Counter(); deadline=time.monotonic()+540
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
                checks=[]; restored=[]
                ratio=f["Stock Splits"].fillna(0).where(lambda x:x>0,1.) if "Stock Splits" in f else pd.Series(1.,index=f.index)
                factor=ratio.iloc[::-1].cumprod().iloc[::-1]/ratio
                for a in identity["pairs"]:
                    d=month_last.get(a["month"])
                    if d and a.get("close") and pd.Timestamp(d) in f.index and a["month"]<day[:7]:
                        p=float(f.loc[pd.Timestamp(d),"Close"])
                        checks.append(abs(p/a["close"]-1)<.005)
                        restored.append(abs(p*float(factor.loc[pd.Timestamp(d)])/a["close"]-1)<.005)
                if checks and (all(checks) or all(restored)):
                    counts["dated_identity_anchor_matched"]+=1
                    if not all(checks):counts["split_reconstruction_anchor_matched"]+=1
                    # Reconstruct the source's native share basis and apply the production
                    # metrics (including actual ATR, drawdown and total-return windows), not
                    # an alternative adjusted-close formula. This is still diagnostic: price
                    # vendor, dividend completeness and historical volume are unverified.
                    consecutive=days[days.index(last)-len(f)+1:days.index(last)+1] if len(f)<=len(days) else []
                    if list(f.index.strftime("%Y-%m-%d"))!=consecutive:
                        eligibility_reasons["SOURCE_HISTORY_GAP"]+=1;continue
                    bars=[];splits=[];dividends=[]
                    for d,b in f.iterrows():
                        dt=d.strftime("%Y-%m-%d");mult=float(factor.loc[d]);split=float(ratio.loc[d]);vol=float(b["Volume"])/mult
                        bars.append(dict(date=dt,open=float(b["Open"])*mult,close=float(b["Close"])*mult,high=float(b["High"])*mult,low=float(b["Low"])*mult,volume=vol))
                        if split!=1:splits.append(dict(execution_date=dt,split_to=split,split_from=1.))
                        div=float(b.get("Dividends",0.) or 0.)
                        if math.isfinite(div) and div>0:dividends.append(dict(ex_dividend_date=dt,cash_amount=div*mult,currency="USD")) # internal native-unit alias; no FX for SEK
                    try:
                        levels=obs.get("benchmark_levels",{});benchmark=[float(levels[d]) for d in days if d in levels]
                        metrics=strategy.metrics(bars[-280:],splits,dividends,day,benchmark[-280:] if day in levels else None)
                        row=dict(metrics,ticker=symbol,currency="SEK",price_as_of=day)
                    except (ValueError,TypeError,ZeroDivisionError):
                        eligibility_reasons["SOURCE_METRICS_UNAVAILABLE"]+=1;continue
                    provisional.append(row)
                    fx=obs.get("sources",{}).get("ECB_USDSEK",{})
                    if fx.get("status")!="DATED_REFERENCE_RATE" or fx.get("as_of")!=day:
                        eligibility_reasons["FX_DATE_UNVERIFIED"]+=1
                    elif row["price"]<strategy.RULES["min_price"]*fx["rate"]:
                        eligibility_reasons["PRICE_BELOW_EQUIVALENT"]+=1
                    elif len(f)<20 or (ratio.iloc[-20:]!=1).any():
                        eligibility_reasons["ADV_SPLIT_OR_HISTORY_UNRESOLVED"]+=1
                    else:
                        adv=row["adv20"]
                        if not math.isfinite(adv):eligibility_reasons["ADV_UNKNOWN"]+=1
                        elif adv<strategy.RULES["min_adv20"]*fx["rate"]:eligibility_reasons["ADV_BELOW_EQUIVALENT"]+=1
                        else:
                            # Dated reported listed shares and sector only; not a current
                            # authoritative cap or a full issuer-wide share-count estimate.
                            known=[a for a in identity["pairs"] if a.get("shares_listed") and a["shares_listed"]>0 and a.get("sector") not in (None,"nan","Unclassified")]
                            if not known:eligibility_reasons["CAP_OR_SECTOR_UNRESOLVED"]+=1
                            else:
                                profile=max(known,key=lambda a:a["month"])
                                # Dated reported listing shares; restore effective splits since
                                # that report, but don't equate listing cap with issuer cap.
                                anchor_day=month_last.get(profile["month"])
                                if anchor_day is None or pd.Timestamp(anchor_day) not in f.index:
                                    eligibility_reasons["PROFILE_ANCHOR_DATE_NOT_IN_HISTORY"]+=1;continue
                                if (pd.Timestamp(day)-pd.Timestamp(anchor_day)).days>120:
                                    eligibility_reasons["PROFILE_DATED_MORE_THAN_120_DAYS"]+=1;continue
                                cap=float(profile["shares_listed"])*float(factor.loc[pd.Timestamp(anchor_day)])*row["price"]
                                if cap<strategy.RULES["min_market_cap"]*fx["rate"]:eligibility_reasons["ESTIMATED_CAP_BELOW_EQUIVALENT"]+=1
                                else:
                                    estimated.append(dict(row,sector=profile["sector"],cik=identity["issuer"],adv20=adv,estimated_market_cap=cap,profile_month=profile["month"]))
                                    eligibility_reasons["PROVISIONALLY_ELIGIBLE"]+=1
                else:counts["identity_or_split_unresolved"]+=1
            except Exception:counts["unavailable"]+=1
        print("SWEDEN_QUOTES_PROGRESS",min(i+35,len(by_symbol)),len(by_symbol),dict(counts),flush=True)
    obs["sources"]["Yahoo_history"]={"status":"PROVISIONAL_NOT_EXECUTABLE","as_of":day,"mapped":len(by_symbol),"ambiguous_symbols":len(ambiguity),"unmapped_isin_search_attempts":len(unmapped),"exact_isin_search_matches":recovered,**counts}
    (out/"manifest.json").write_text(json.dumps(obs["sources"]["Yahoo_history"]))
    (out/"reference.json").write_text(json.dumps(records))
    obs["screening"]["provisional_same_day_quotes"]=counts["same_day_source_close"]
    obs["screening"]["dated_identity_anchor_matched"]=counts["dated_identity_anchor_matched"]
    obs["screening"]["provisional_momentum_records"]=len(provisional)
    unique={}
    for row in sorted(estimated,key=lambda r:(-r["adv20"],r["ticker"])):
        if not row.get("cik"):eligibility_reasons["ISSUER_UNRESOLVED"]+=1;continue
        if row["cik"] in unique:eligibility_reasons["DUPLICATE_ISSUER"]+=1;continue
        unique[row["cik"]]=row
    approx=list(unique.values())
    obs["screening"]["provisional_filter_reasons"]=dict(eligibility_reasons)
    obs["screening"]["provisional_eligible_estimates"]=len(approx)
    obs["provisional_rankings"]={m:[{k:r.get(k) for k in ("ticker","price","price_as_of","rank","score","r63","estimated_market_cap","adv20","profile_month","atr14","exit_distance","exit_method","normalized_weights")} for r in strategy.rank(approx,m)[:10]] for m in strategy.WEIGHTS}
    obs["provisional_rankings_note"]="Production metrics and ranking weights applied to an incomplete, source-reconstructed subset. Listing cap estimates, raw price, dividend completeness and liquidity are not certified; no executable signals. No fallback ranking of unqualified stocks."
    obs["screening"]["production_metrics_used"]=True
    obs["screening"]["positive_three_month_provisional"]=sum(r["r63"]>0 for r in approx)
    Path("se-observation.json").write_text(json.dumps(obs))
if __name__=="__main__":
    try:main()
    except Exception as e:
        obs=json.loads(Path("se-observation.json").read_text());obs.setdefault("sources",{})["Yahoo_history"]={"status":"SOURCE_CHECK_FAILED","reason":type(e).__name__};Path("se-observation.json").write_text(json.dumps(obs))
