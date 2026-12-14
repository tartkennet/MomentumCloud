"""Daily free-source checks; no historical price or incomplete rank promoted to live."""
import json, tempfile, re, gzip, hashlib, io, os, shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urljoin,urlparse
from html.parser import HTMLParser
import requests
import xml.etree.ElementTree as ET
import pandas as pd
import exchange_calendars as xcals
from sweden_reference import day_snapshot, delta_day
from sweden_clock import latest_completed_session
URL="https://tradereports.nasdaq.com/shares/trade-reports/post-trade"
class Links(HTMLParser):
    def __init__(self):super().__init__();self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=="a":
            href=dict(attrs).get("href","")
            if href:self.links.append(href)
def check():
    now=datetime.now(timezone.utc)
    cal=xcals.get_calendar("XSTO")
    day=latest_completed_session(now,cal)
    today=datetime.fromisoformat(day).date() # source date, not runner date
    out={"expected_price_as_of":day,"sources":{},"screening":{"total":None,"analyzed":0,"qualified":None,"unresolved_inputs":None,"complete":False},"errors":[]}
    with tempfile.TemporaryDirectory() as t:
        sat=today-timedelta(days=(today.weekday()-5)%7)
        try:
            attempts=[]
            for candidate in (sat,sat-timedelta(days=7)):
                result=day_snapshot(str(candidate),Path(t));attempts.append(result)
                if result["status"]=="VERIFIED_DATED_REFERENCE_SNAPSHOT":
                    sat=candidate
                    break
            out["sources"]["ESMA"]={**result,"snapshot_attempts":attempts}
            if result["status"]=="VERIFIED_DATED_REFERENCE_SNAPSHOT":
                ref=json.load(gzip.open(Path(t)/(str(sat)+".json.gz"),"rt"))
                base={(r["isin"],r["mic"]):r for r in ref["records"]}
                current=sat;deltas=[];complete=True
                for dt in range(1,(today-sat).days+1):
                    delta_date=sat+timedelta(days=dt)
                    delta=delta_day(str(delta_date),base);deltas.append(delta)
                    if delta["status"]=="VERIFIED_DATED_DELTA":
                        current=delta_date
                    elif delta_date.weekday()>=5 and delta.get("parts")==0:
                        delta["status"]="NO_WEEKEND_DELTA_PUBLISHED"
                    else:
                        complete=False
                out["sources"]["ESMA"]["delta_results"]=deltas
                rows=[r for r in base.values() if r["currency"]=="SEK" and r["isin"] and (not r.get("first_trade") or r["first_trade"][:10]<=day) and (not r.get("termination") or r["termination"][:10]>day)]
                Path(os.environ.get("RUNNER_TEMP","/tmp"),"se-current-reference.json").write_text(json.dumps(rows))
                total=len({r["isin"] for r in rows})
                out["screening"].update(total=total,unresolved_inputs=total,universe_as_of=str(current),reference_complete_through_current_day=complete and current==today)
        except Exception as e:out["sources"]["ESMA"]={"status":type(e).__name__}
    try:
        r=requests.get(URL,timeout=35); r.raise_for_status(); p=Links();p.feed(r.text)
        links=[urljoin(URL,h) for h in p.links if day in h and "posttrade" in h.lower()]
        daily=[h for h in links if not re.search(re.escape(day)+r"T\d{4}",h)]
        source={"status":"DAILY_FILE_NOT_LINKED","http":r.status_code,"dated_links":len(links),"minute_files":len(links)-len(daily),"date":day,"completeness":"NOT_VERIFIED"}
        if daily:
            link=daily[0]
            if urlparse(link).hostname not in ("tradereports.nasdaq.com","www.nasdaq.com"):raise ValueError("UNAPPROVED_LINK_HOST")
            resp=requests.get(link,stream=True,timeout=(10,60));resp.raise_for_status()
            h=hashlib.sha256();size=0; raw=Path(os.environ.get("RUNNER_TEMP","/tmp"))/"se-trades-day.bin"
            with raw.open("wb") as f:
                for chunk in resp.iter_content(1024*1024):
                    size+=len(chunk)
                    if size>200*1024**2:raise ValueError("DAILY_FILE_TOO_LARGE")
                    h.update(chunk);f.write(chunk)
            source=dict(status="DOWNLOADED_UNPARSED_POST_TRADE",bytes=size,sha256=h.hexdigest(),date=day)
        out["sources"]["Nasdaq_regulatory"]=source
    except Exception as e:out["sources"]["Nasdaq_regulatory"]={"status":type(e).__name__}
    try:
        r=requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv",params={"id":"NASDAQOMXSGI","cosd":str(today-timedelta(days=550)),"coed":day},timeout=40);r.raise_for_status()
        df=pd.read_csv(io.BytesIO(r.content));df.iloc[:,1]=pd.to_numeric(df.iloc[:,1],errors="coerce");df=df.dropna(); latest=str(df.iloc[-1,0])
        levels={str(d):float(v) for d,v in zip(df.iloc[:,0],df.iloc[:,1]) if pd.notna(v) and float(v)>0}
        out["benchmark_levels"]=levels
        out["sources"]["OMXSGI"]={"status":"DATED_INDEX_LEVEL_AVAILABLE" if latest==day else "STALE_INDEX","as_of":latest,"observations":len(df)}
    except Exception as e:out["sources"]["OMXSGI"]={"status":type(e).__name__}
    try:
        r=requests.get("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml",timeout=25);r.raise_for_status()
        tree=ET.fromstring(r.content);dated=next((c for c in tree.iter() if c.attrib.get("time")==day),None)
        if dated is None:raise ValueError("EXPECTED_FX_DATE_ABSENT")
        rates={c.attrib["currency"]:float(c.attrib["rate"]) for c in dated if "currency" in c.attrib}
        fx_day=dated.attrib["time"];rate=rates["SEK"]/rates["USD"]
        out["sources"]["ECB_USDSEK"]={"status":"DATED_REFERENCE_RATE" if fx_day==day else "STALE_REFERENCE_RATE","as_of":fx_day,"rate":rate,"role":"USD-equivalent eligibility thresholds only; no SEK cash conversion"}
    except Exception as e:out["sources"]["ECB_USDSEK"]={"status":type(e).__name__}
    out["errors"]=["DAILY_RAW_OHLC_AND_ACTIONS_NOT_RECONCILED","CURRENT_PROFILES_NOT_VERIFIED","COMPLETE_RANKING_NOT_VERIFIED"]
    if not out["screening"].get("reference_complete_through_current_day"):out["errors"].append("DATED_REFERENCE_INCOMPLETE")
    if out["sources"].get("ECB_USDSEK",{}).get("status")!="DATED_REFERENCE_RATE":out["errors"].append("DATED_FX_UNAVAILABLE")
    if out["sources"].get("OMXSGI",{}).get("status")!="DATED_INDEX_LEVEL_AVAILABLE":out["errors"].append("DATED_INDEX_UNAVAILABLE")
    return out
if __name__=="__main__":
    try:out=check()
    except Exception as e:out={"errors":["SOURCE_CHECK_FAILED",type(e).__name__]}
    Path("se-observation.json").write_text(json.dumps(out,allow_nan=False));print("SWEDEN_SOURCE_CHECK",json.dumps(out),flush=True)
