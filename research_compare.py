"""ISOLATED research: price-only A/B/C diagnostic, not certified MomentumCloud replay.
Never writes production journals, never transmits raw inputs, never submits orders.
"""
import argparse, gzip, json, pathlib, math, warnings, logging, re
import numpy as np
import pandas as pd
import requests
import xml.etree.ElementTree as ET
import exchange_calendars as xcals
from momentum2_strategy import WEIGHTS, RULES
warnings.filterwarnings("ignore", category=RuntimeWarning)
INITIAL=25000.
END="2026-12-01" # exclusive; freeze before paper cohort
START="2020-12-01" # warmup before desired 5-year window

def json_default(value):
    if isinstance(value,np.generic):return value.item()
    raise TypeError(type(value).__name__)

def read(p):
    return json.loads(gzip.open(p,"rt").read() if str(p).endswith(".gz") else p.read_text())

def fx():
    r=requests.get("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml",timeout=60)
    r.raise_for_status()
    out={}
    for el in ET.fromstring(r.content).iter():
        if "time" in el.attrib:
            q={x.attrib.get("currency"):float(x.attrib["rate"]) for x in el if "rate" in x.attrib}
            if "SEK" in q and "USD" in q: out[el.attrib["time"]]=q["SEK"]/q["USD"]
    return pd.Series(out,dtype=float).sort_index()

def us(root):
    files=sorted((root/"raw-v1").glob("*.json.gz"))
    files=[p for p in files if START<=p.name[:10]<END]
    refs=sorted((root/"universe-v1").glob("*.json.gz"))
    if not files or not refs: raise ValueError("US_CACHE_MISSING")
    # Last known current common stock universe is a diagnostic proxy; NOT point-in-time.
    ref=read(refs[-1])
    tickers=sorted({r["ticker"] for r in ref["records"] if r.get("type")=="CS" and r.get("primary_exchange") in ("XNYS","XNAS","XASE")})
    idx=pd.Index([p.name[:10] for p in files])
    columns=pd.Index(tickers)
    matrices=[np.full((len(idx),len(columns)),np.nan,dtype=np.float32) for _ in range(6)]
    col={t:i for i,t in enumerate(tickers)}
    usable_counts=[]; ohlc_counts=[]
    for i,p in enumerate(files):
        n_usable=0; n_ohlc=0
        for t,b in read(p)["bars"].items():
            j=col.get(t)
            if j is None or len(b)<3:continue
            for k in range(min(5,len(b))):
                if b[k] is not None: matrices[k][i,j]=b[k]
            if all(b[k] is not None for k in range(3)):n_usable+=1
            if len(b)>=5 and all(b[k] is not None for k in range(5)):n_ohlc+=1
        usable_counts.append(n_usable);ohlc_counts.append(n_ohlc)
    # RAW prices normalized for split events only; dividend handling uses observed cash on ex date.
    split=np.ones_like(matrices[0]); div=np.zeros_like(split)
    first,last=idx[0],idx[-1]
    coverage={}
    for kind,daykey in [("splits","execution_date"),("dividends","ex_dividend_date")]:
        f=root/"momentum2-actions"/(kind+".json")
        if not f.exists(): raise ValueError("US_CORPORATE_ACTION_CACHE_MISSING")
        data=read(f)
        # Reuse older, explicitly date-bounded Core events before requesting anything.
        prior=[]
        for old_file in root.glob(kind+"-*-v1.json.gz"):
            match=re.fullmatch(kind+r"-(\d{4}-\d{2}-\d{2})-(\d{4}-\d{2}-\d{2})-v1\.json\.gz",old_file.name)
            if match:
                prior.append((match[1],match[2],old_file))
        reused=0
        while data.get("start") and data["start"]>first:
            before=(pd.Timestamp(data["start"])-pd.Timedelta(days=1)).date().isoformat()
            candidates=sorted((a,b,p) for a,b,p in prior if a<data["start"] and b>=before)
            if not candidates:break
            a,b,p=candidates[0]
            rows=read(p)
            if not isinstance(rows,list) or any(not isinstance(e,dict) or not a<=str(e.get(daykey,""))<=b for e in rows):
                prior.remove((a,b,p));continue
            data=dict(data,start=a,rows=[e for e in rows if e[daykey]<data["start"]]+data["rows"])
            reused+=1
        coverage[kind+"_archived_blocks"]=reused
        # Attempt entitled older events only; preserve original cache and never bypass a denial.
        if data.get("start") and data["start"]>first:
            try:
                from momentum2_data import Massive
                client=Massive()
                added=client.pages("/stocks/v1/"+kind,{daykey+".gte":first,daykey+".lt":data["start"],"limit":5000,"sort":daykey+".asc"})
                data=dict(data,start=first,rows=added+data["rows"])
            except Exception as e:
                coverage[kind+"_backfill"]=type(e).__name__ + (":"+str(e) if type(e).__name__ in ("DataBlocked","ModuleNotFoundError") else "")
        coverage[kind]=[data.get("start"),data.get("through")]
        for e in data.get("rows",[]):
            t,d=e.get("ticker"),e.get(daykey)
            if t not in col or d not in idx: continue
            i,j=idx.get_loc(d),col[t]
            if kind=="splits":
                a,b=e.get("split_to"),e.get("split_from")
                if a and b:split[i,j]*=a/b
            elif e.get("currency","USD")=="USD" and e.get("cash_amount") is not None: div[i,j]+=e["cash_amount"]
    # Keep only the period where corporate action data are explicitly covered.
    lo=max([first]+[x[0] for x in (coverage["splits"],coverage["dividends"]) if x[0]])
    hi=min([last]+[x[1] for x in (coverage["splits"],coverage["dividends"]) if x[1]])
    good=(idx>=lo)&(idx<=hi)
    cal=xcals.get_calendar("XNYS")
    expected={x.date().isoformat() for x in cal.sessions_in_range(first,last)}
    days=pd.Index(sorted(x for x in expected if lo<=x<=hi))
    def align(m,fill=np.nan):
        return pd.DataFrame(m[good],index=idx[good]).reindex(days,fill_value=fill).to_numpy()
    return days,columns,[align(m) for m in matrices[:5]],align(split,1),align(div,0),dict(raw_sessions=len(files),raw_first=first,raw_last=last,missing_raw_sessions=len(expected-set(idx)),reference_date=ref.get("date"),reference_count=len(tickers),dated_universe_files=len(refs),usable_price_sessions=sum(n>0 for n in usable_counts),sessions_with_full_ohlc=sum(n>0 for n in ohlc_counts),usable_price_rows=sum(usable_counts),full_ohlc_rows=sum(ohlc_counts),action_coverage=coverage)

def se():
    import yfinance as yf
    logging.getLogger("yfinance").disabled=True
    query=yf.EquityQuery("eq",["region","se"])
    names=[];total=None
    pages=0; pagination_error=None
    for offset in range(0,10000,250):
        try:result=yf.screen(query,offset=offset,size=250,sortField="ticker",sortAsc=True)
        except Exception as e:
            pagination_error=type(e).__name__;break
        pages+=1
        total=result.get("total",total)
        chunk=result.get("quotes",[])
        if not chunk:break
        names.extend(x["symbol"] for x in chunk if x.get("quoteType")=="EQUITY" and x["symbol"].endswith(".ST"))
        if total is not None and offset+len(chunk)>=total:break
        if len(chunk)<250:break
    names=sorted(set(names))
    if len(names)<100: raise ValueError("SWEDISH_UNIVERSE_INSUFFICIENT")
    # Do not log instruments or raw licensed data. Use moderate batches.
    frames={}; failed=0
    for i in range(0,len(names),35):
        group=names[i:i+35]
        try:
            data=yf.download(group,start=START,end=END,auto_adjust=False,actions=True,group_by="ticker",threads=4,progress=False,timeout=22)
            for t in group:
                try:
                    d=data[t].dropna(subset=["Close","Open"])
                    if len(d)>=64:frames[t]=d
                    else:failed+=1
                except (KeyError,AttributeError):failed+=1
        except Exception: failed+=len(group)
    if len(frames)<100:raise ValueError("SWEDISH_HISTORY_INSUFFICIENT")
    observed=sorted(set().union(*[set(d.index.strftime("%Y-%m-%d")) for d in frames.values()]))
    idx=pd.Index([d.date().isoformat() for d in xcals.get_calendar("XSTO").sessions_in_range(observed[0],observed[-1])])
    columns=pd.Index(sorted(frames))
    fields=[np.full((len(idx),len(columns)),np.nan,dtype=np.float32) for _ in range(5)]
    splits=np.ones_like(fields[0]); divs=np.zeros_like(splits)
    for j,t in enumerate(columns):
        d=frames[t].copy();d.index=d.index.strftime("%Y-%m-%d"); d=d.reindex(idx)
        # Yahoo historical OHLC is split-adjusted; reconstruct historical raw share basis.
        sp=d.get("Stock Splits",pd.Series(0,index=idx)).fillna(0).replace(0,1)
        future=sp.iloc[::-1].cumprod().iloc[::-1]/sp
        for k,f in enumerate(["Open","Close","Volume","High","Low"]):
            fields[k][:,j]=(d[f]/future if f=="Volume" else d[f]*future).to_numpy()
        splits[:,j]=sp.to_numpy()
        divs[:,j]=(d.get("Dividends",pd.Series(0,index=idx)).fillna(0)*future).to_numpy()
    return idx,columns,fields,splits,divs,dict(screener_total=total,stockholm_symbols=len(names),downloaded=len(frames),failed=failed,reference_scope="current Yahoo Stockholm equity list; delisted missing",pages=pages,pagination_error=pagination_error,first_day=idx[0],last_day=idx[-1],sessions=len(idx))

def replay(data, rates, market, begin, end, policy='BASELINE', fee_scale=1.):
    idx,cols,fields,splits,divs,_=data
    o,c,v,h,l=[m.astype(float) for m in fields]
    ex=np.ones(len(idx)) if market=="SE" else rates.reindex(rates.index.union(idx)).sort_index().ffill().reindex(idx).to_numpy()
    # Signal returns on split/dividend-aware history, with strict consecutive observations.
    prev=np.roll(c,1,axis=0);prev[0]=np.nan
    gross=(c+divs)*splits/prev
    gross[~np.isfinite(gross)|(gross<=0)]=np.nan
    log=np.log(gross)
    f=pd.DataFrame(log,index=idx)
    rs={}
    for n in [21,63,126,252]:
        rs["r"+str(n)]=np.expm1(f.rolling(n,min_periods=n).sum().to_numpy())
    for n in [126,252]:
        rs["r"+str(n)+"_skip21"]=np.expm1(f.rolling(n-21,min_periods=n-21).sum().shift(21).to_numpy())
    adv=pd.DataFrame(c*v).rolling(20,min_periods=20).mean().to_numpy()
    tr=np.maximum(h-l,np.maximum(np.abs(h-prev/splits),np.abs(l-prev/splits)))
    # Split-adjust each trailing range to today's share basis (only prior effective splits).
    atr=np.full_like(c,np.nan)
    for i in range(13,len(idx)):
        factor=np.cumprod(splits[i-13:i+1][::-1],axis=0)[::-1]/splits[i-13:i+1]
        atr[i]=np.mean(tr[i-13:i+1]/factor,axis=0)
    # Production fallback when 14 valid high/low ranges are not available.
    fallback=pd.DataFrame(gross-1).rolling(21,min_periods=21).std(ddof=1).to_numpy()*c
    exit_unit=np.where(np.isfinite(atr)&(atr>0),atr,fallback)
    def fee(n,i):
        return fee_scale*(max((1. if market=="SE" else ex[i]),n*.0025)+n*(.0015+(0 if market=="SE" else .0025)))
    # No historical market cap or sector classifier in this diagnostic. No market regime.
    # SEK threshold translated using contemporaneous FX to match USD price/ADV in Sweden.
    limitfx=np.ones(len(idx)) if market=="US" else rates.reindex(rates.index.union(idx)).sort_index().ffill().reindex(idx).to_numpy()
    start=np.searchsorted(idx,begin); stop=np.searchsorted(idx,end,side="right")
    if start<64 or stop-start<60:raise ValueError("INSUFFICIENT_COMMON_TEST_PERIOD")
    results={}
    for model,weights in WEIGHTS.items():
        cash=INITIAL; q={}; peaks={}; cool={}; pending=None; curve=[]; cost=0.; traded=0.; buys=sells=0; missing=0; last={}; risk_sells=0; rotation_sells=0; cash_weights=[]
        for i in range(start,stop):
            if not np.isfinite(ex[i]) or not np.isfinite(limitfx[i]):raise ValueError("FX_GAP")
            for j in list(q):
                if splits[i,j]!=1:
                    q[j]*=splits[i,j];peaks[j]/=splits[i,j];last[j]/=splits[i,j]
                cash+=q[j]*divs[i,j]*ex[i]*(1-fee_scale*(0 if market=="SE" else .0025))
            if pending is not None:
                picks,forced=pending
                for j in list(q):
                    if j not in picks or j in forced:
                        if not np.isfinite(o[i,j]) or o[i,j]<=0:missing+=1;continue
                        n=q.pop(j)*o[i,j]*ex[i]; ch=fee(n,i);cash+=n-ch;cost+=ch;traded+=n;sells+=1
                        risk_sells+=int(j in forced);rotation_sells+=int(j not in forced)
                        peaks.pop(j,None);last.pop(j,None)
                # Approximately equal-weight whole-share allocation; no forced rebalance of retained positions.
                nav=cash+sum(q[j]*(o[i,j]*ex[i] if np.isfinite(o[i,j]) else last[j]) for j in q)
                for j in picks:
                    if j in q or len(q)>=10 or not np.isfinite(o[i,j]) or o[i,j]<=0:continue
                    p=o[i,j]*ex[i];qty=max(1,int(min(cash,nav/10)//p)) if p<=nav*RULES["max_position_weight"] else 0
                    while qty>0 and qty*p+fee(qty*p,i)>cash:qty-=1
                    if qty<=0:continue
                    n=qty*p;ch=fee(n,i);cash-=n+ch;cost+=ch;traded+=n;buys+=1;q[j]=qty;peaks[j]=o[i,j];last[j]=p
                pending=None
            forced=set()
            for j in q:
                if np.isfinite(c[i,j]) and c[i,j]>0:
                    last[j]=c[i,j]*ex[i];peaks[j]=max(peaks[j],c[i,j])
                    if policy!="MONTHLY_NO_STOP" and np.isfinite(exit_unit[i,j]) and c[i,j]<peaks[j]-RULES["atr_multiple"]*exit_unit[i,j]:
                        forced.add(j);cool[j]=i+RULES["cooldown_sessions"]
                else:missing+=1 # stale mark only; report count, do not claim exact performance
            nav=cash+sum(q[j]*last[j] for j in q);curve.append(nav);cash_weights.append(cash/nav if nav>0 else 0.)
            monthly=i==start or (i+1<stop and idx[i][:7]!=idx[i+1][:7])
            if i+1<stop and policy=="MONTHLY_RISK_ONLY" and forced and not monthly:
                # Daily protective exits leave proceeds in cash until scheduled rotation.
                pending=([j for j in q if j not in forced],forced)
            if i+1<stop and (monthly or (policy=="BASELINE" and (forced or len(q)<10))):
                eligible=np.isfinite(rs["r63"][i])&(rs["r63"][i]>0)&(c[i]>=RULES["min_price"]*limitfx[i])&(adv[i]>=RULES["min_adv20"]*limitfx[i])
                js=np.flatnonzero(eligible)
                num=np.zeros(len(js));den=np.zeros(len(js))
                for key,w in weights.items():
                    vals=rs[key][i,js]; ok=np.isfinite(vals)
                    if ok.any():
                        ranks=pd.Series(vals[ok]).rank(method="average").to_numpy()
                        num[ok]+=w*(ranks-.5)/ok.sum();den[ok]+=w
                scores=np.divide(num,den,out=np.full(len(js),-1.),where=den>0)
                ranked=sorted(zip(js,scores),key=lambda a:(-a[1],str(cols[a[0]])))
                ranked=[j for j,s in ranked if s>=0 and c[i,j]*ex[i]*1.03<=nav*RULES["max_position_weight"]]
                retained=[j for j in ranked[:RULES["rank_buffer"]] if j in q and j not in forced and cool.get(j,-1)<i]
                picks=list(dict.fromkeys(retained+[j for j in ranked if j not in forced and cool.get(j,-1)<i]))[:10]
                pending=(picks,forced)
        ar=np.array(curve);dd=ar/np.maximum.accumulate(ar)-1;yrs=(pd.Timestamp(idx[stop-1])-pd.Timestamp(idx[start])).days/365.25
        results[model]=dict(final_sek=round(float(ar[-1]),2),total_return_pct=round(float((ar[-1]/INITIAL-1)*100),2),annualized_pct=round(float(((ar[-1]/INITIAL)**(1/yrs)-1)*100),2),max_drawdown_pct=round(float(dd.min()*100),2),fees_sek=round(cost,2),buys=buys,sells=sells,turnover_pct=round(traded/INITIAL*100,2),missing_held_price_or_execution_observations=missing,risk_sells=risk_sells,rotation_sells=rotation_sells,average_cash_pct=round(float(np.mean(cash_weights)*100),2))
    return dict(start=idx[start],end=idx[stop-1],sessions=stop-start,policy=policy,fee_scale=fee_scale,models=results)

def main(root, output):
    out=dict(status="PRELIMINARY_MOMENTUM_DIAGNOSTIC_NOT_CERTIFIED",live_approved=False,broker_orders_enabled=False,
             limitations=["Current-universe survivorship and listing bias in both markets","Historical market cap, sector caps, issuer deduplication and regime filters omitted","Approximate next-open fills, dividend credited ex-date, retained holdings not resized; no daily spare-cash churn","Missing held quotes carry last known mark; missing counts disclosed; no delisting loss model; legacy OHLC gaps use production volatility fallback","No true total-return benchmark or certified production strategy result"])
    sources={}
    for market,loader in [("US",lambda:us(root)),("SE",se)]:
        try:
            d=loader();sources[market]=d;out[market+"_coverage"]=d[-1]
            print("RESEARCH_COVERAGE",market,json.dumps(d[-1],default=json_default),flush=True)
        except Exception as e:
            out[market+"_error"]=type(e).__name__+":"+str(e)[:140] if isinstance(e,ValueError) else type(e).__name__
            print("RESEARCH_INPUT_BLOCKED",market,type(e).__name__,flush=True)
    try:
        rates=fx()
        if not sources:raise ValueError("NO_MARKET_INPUTS")
        # Same test interval, up to 5 years, after full 252-session warm-up.
        eligible={m:d for m,d in sources.items() if len(d[0])>312}
        for m,d in sources.items():
            if m not in eligible:out[m+"_replay_error"]="INSUFFICIENT_ACTION_COVERED_SESSIONS:"+str(len(d[0]))
        if not eligible:raise ValueError("NO_CONTIGUOUS_WARMUP")
        begin=max(["2021-12-01"]+[str(d[0][252]) for d in eligible.values()])
        end=min(str(d[0][-1]) for d in eligible.values())
        out["common_interval"]=len(eligible)==2
        for m,d in eligible.items():
            try: out[m]=replay(d,rates,m,begin,end)
            except Exception as e:out[m+"_replay_error"]=type(e).__name__+":"+str(e)[:140] if isinstance(e,ValueError) else type(e).__name__
        # Fixed research-only alternatives chosen before examining their results.
        # Last twelve months are a separate historical check, not a truly unseen out-of-sample period.
        out["variants"]={}
        for m,d in eligible.items():
            windows=[("full",begin,end)]
            if m=="SE" and begin>"2021-12-01":
                windows.append(("swedish_five_year","2021-12-01",str(d[0][-1])))
            if begin<"2025-12-01" and end>="2026-10-01":
                windows.append(("recent_year","2025-12-01",end))
            variants=out["variants"][m]={}
            for label,lo,hi in windows:
                variants[label]={}
                for policy,cost_factor in [("BASELINE",1.),("BASELINE",0.),("MONTHLY_RISK_ONLY",1.),("MONTHLY_NO_STOP",1.)]:
                    key=policy+("_ZERO_COST_COUNTERFACTUAL" if cost_factor==0 else "")
                    try:
                        if label=="full" and policy=="BASELINE" and cost_factor==1. and m in out:
                            variants[label][key]=out[m]
                        else:
                            variants[label][key]=replay(d,rates,m,lo,hi,policy,cost_factor)
                    except Exception as e:
                        variants[label][key]={"error":type(e).__name__}
        if "SE" in eligible and begin>"2021-12-01":
            try: out["SE_full_window"]=replay(eligible["SE"],rates,"SE","2021-12-01",str(eligible["SE"][0][-1]))
            except Exception as e: out["SE_full_window_error"]=type(e).__name__
    except Exception as e:out["replay_error"]=type(e).__name__
    pathlib.Path(output).write_text(json.dumps(out,indent=2,allow_nan=False,default=json_default))
    print("RESEARCH_AGGREGATE",json.dumps(out,allow_nan=False,default=json_default),flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--cache",required=True,type=pathlib.Path)
    p.add_argument("--output",required=True)
    args=p.parse_args();main(args.cache,args.output)

