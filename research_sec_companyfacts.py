"""SEC nightly XBRL bulk shares as filed, no current-share leakage into history."""
import os,json,gzip,tempfile,zipfile,hashlib,math
from pathlib import Path
from collections import Counter
import requests
ROOT=Path(os.environ["RUNNER_TEMP"])/"sec-companyfacts";ROOT.mkdir(exist_ok=True)
URL="https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip"
headers={"User-Agent":"MomentumCloud personal research contact research@momentum-cloud.vercel.app"}
summary={"status":"DATA_BLOCKED","source":URL}
try:
 with tempfile.TemporaryFile() as f:
  h=hashlib.sha256();size=0
  with requests.get(URL,headers=headers,stream=True,timeout=(15,90)) as r:
   r.raise_for_status()
   for chunk in r.iter_content(2*1024*1024):
    size+=len(chunk)
    if size>3*1024**3:raise ValueError("SIZE_LIMIT")
    f.write(chunk);h.update(chunk)
  f.seek(0);count=Counter();issuers=set()
  with zipfile.ZipFile(f) as z,gzip.open(ROOT/"shares.jsonl.gz","wt") as out:
   for item in z.infolist():
    if not item.filename.endswith(".json") or item.file_size>50*1024**2:continue
    try:
     doc=json.loads(z.read(item));cik=doc["cik"]
     for ns,tag in (("dei","EntityCommonStockSharesOutstanding"),("us-gaap","CommonStockSharesOutstanding")):
      facts=doc.get("facts",{}).get(ns,{}).get(tag,{}).get("units",{}).get("shares",[])
      seen=set()
      for x in facts:
       v=x.get("val");filed=x.get("filed","");end=x.get("end","");acc=x.get("accn")
       if not ("2020-06-01"<=filed<="2026-12-07" and "2020-01-01"<=end<=filed and acc and type(v) in (float,int) and math.isfinite(v) and v>0):continue
       k=(tag,filed,end,acc,v)
       if k in seen:continue
       seen.add(k);out.write(json.dumps(dict(cik=cik,tag=tag,filed=filed,period_end=end,adsh=acc,value=v,form=x.get("form"),source="SEC_COMPANYFACTS_AS_FILED"))+"\n")
       count[tag]+=1;issuers.add(cik)
    except (ValueError,TypeError,KeyError):count["parse_error"]+=1
  summary.update(status="AVAILABLE_AS_FILED_SHARE_FACTS",sha256=h.hexdigest(),bytes=size,unique_issuers=len(issuers),counts=dict(count))
except Exception as e:summary.update(reason=str(e.response.status_code) if isinstance(e,requests.RequestException) and e.response is not None else type(e).__name__)
(ROOT/"manifest.json").write_text(json.dumps(summary));Path("research-sec-companyfacts-aggregate.json").write_text(json.dumps(summary));print("SEC_COMPANYFACTS",json.dumps(summary),flush=True)
