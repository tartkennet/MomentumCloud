"""Recover monthly dated ESMA records including instruments absent today."""
import sys,json,os,calendar,concurrent.futures
from datetime import date,timedelta
from pathlib import Path
from research_esma_snapshots import day_snapshot
year=int(sys.argv[1]);root=Path(os.environ["RUNNER_TEMP"])/"esma-monthly";root.mkdir(exist_ok=True)
days=[]
for month in range(1,13):
 d=date(year,month,calendar.monthrange(year,month)[1]);d-=timedelta(days=(d.weekday()-5)%7)
 if date(2020,12,1)<=d<=date(2026,12,8):days.append(d.isoformat())
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 result=list(pool.map(lambda d:day_snapshot(d,root),days))
summary={"year":year,"attempted":len(days),"verified":sum(r["status"]=="VERIFIED_DATED_REFERENCE_SNAPSHOT" for r in result),"attempts":result,"scope":"monthly snapshots, not daily universe"}
(root/"manifest.json").write_text(json.dumps(summary));Path("research-esma-monthly-aggregate.json").write_text(json.dumps(summary));print("ESMA_MONTHLY",json.dumps(summary),flush=True)
