"""Small private-entitlement and public-source availability audit. No data or keys logged."""
import concurrent.futures as cf, datetime as dt, json, os, urllib.request as u, urllib.parse as p
from urllib.error import HTTPError
def req(name,url,params=None,key=None):
    if params: url += "?" + p.urlencode(params)
    h={"User-Agent":"MomentumCloud private source availability audit/1.0","Accept":"application/json,text/html,text/csv,*/*"}
    if key: h["X-Finnhub-Token"]=key
    try:
        with u.urlopen(u.Request(url,headers=h),timeout=28) as r:
            raw=r.read(8*1024*1024)
            summary={"source":name,"http":r.status,"bytes":len(raw),"content_type":r.headers.get("Content-Type","")}
            try:
                obj=json.loads(raw)
                if isinstance(obj,list):
                    summary["rows"]=len(obj)
                    summary["fields"]=sorted(obj[0]) if obj and isinstance(obj[0],dict) else []
                    if name=="FH_SYMBOLS":
                        symbol=next((i.get("symbol") for i in obj if "VOLV" in i.get("displaySymbol","").upper() and "B" in i.get("displaySymbol","").upper()),None)
                        summary["example_symbol"]=symbol
                elif isinstance(obj,dict):
                    summary["fields"]=sorted(obj)
                    summary["nonempty_fields"]=sorted(k for k,v in obj.items() if v is not None and v!="" and v!=[] and v!={})
                    if name=="FH_CANDLES":
                        dates=obj.get("t",[])
                        summary.update(rows=len(dates),first=dt.datetime.fromtimestamp(dates[0],dt.timezone.utc).date().isoformat() if dates else None,last=dt.datetime.fromtimestamp(dates[-1],dt.timezone.utc).date().isoformat() if dates else None)
                    if name=="FH_QUOTE":
                        summary["date"]=dt.datetime.fromtimestamp(obj.get("t",0),dt.timezone.utc).date().isoformat()
                        summary["positive_close"]=bool(obj.get("c",0)>0)
                if name=="FH_SYMBOLS": return summary
            except (ValueError,TypeError,KeyError,OverflowError): 
                if name=="FRED_OMXSGI":
                    lines=raw.decode().splitlines()
                    summary["last_nonempty"]=next((s.split(",")[0] for s in reversed(lines[1:]) if s.split(",")[-1] not in ("",".","NaN")),None)
                if name=="NASDAQ_POSTTRADE":
                    summary["target_date_present"]="2026-12-14" in raw.decode(errors="ignore")
                if name=="NASDAQ_OMXSGI":
                    summary["index_symbol_present"]="OMXSGI" in raw.decode(errors="ignore")
            return summary
    except HTTPError as e: return {"source":name,"http":e.code}
    except Exception as e: return {"source":name,"error":type(e).__name__}
def log(result): print("SOURCE_PROBE "+json.dumps(result,sort_keys=True),flush=True)
token=os.environ.get("FINNHUB_API_KEY","")
start="2025-10-01";end="2026-12-14"
def epoch(date):return int(dt.datetime.fromisoformat(date).replace(tzinfo=dt.timezone.utc).timestamp())
jobs=[
("NASDAQ_POSTTRADE","https://tradereports.nasdaq.com/shares/trade-reports/post-trade",None,None),
("NASDAQ_OMXSGI","https://indexes.nasdaqomx.com/Index/History/OMXSGI",None,None),
("FRED_OMXSGI","https://fred.stlouisfed.org/graph/fredgraph.csv",{"id":"NASDAQOMXSGI","cosd":"2026-12-01","coed":end},None),
]
f="https://finnhub.io/api/v1"
if token:
    result=req("FH_SYMBOLS",f+"/stock/symbol",{"exchange":"ST"},token);log(result)
    s=result.get("example_symbol") or "VOLV-B.ST"
    jobs += [
      ("FH_PROFILE", f+"/stock/profile2",{"symbol":s},token),
      ("FH_CANDLES", f+"/stock/candle",{"symbol":s,"resolution":"D","from":epoch(start),"to":epoch("2026-12-15")},token),
      ("FH_QUOTE", f+"/quote",{"symbol":s},token),
      ("FH_SPLITS",f+"/stock/split",{"symbol":s,"from":start,"to":end},token),
      ("FH_DIVIDENDS",f+"/stock/dividend",{"symbol":s,"from":start,"to":end},token)]
else:log({"source":"FINNHUB","status":"NOT_CONFIGURED"})
for k in ("ALPACA_API_KEY","BORSDATA_API_KEY","EODHD_API_KEY","DATACEDAR_API_KEY","TWELVEDATA_API_KEY"):
    log({"source":k,"configured":bool(os.environ.get(k))})
with cf.ThreadPoolExecutor(max_workers=6) as ex:
    for result in ex.map(lambda a:req(*a),jobs): log(result)
