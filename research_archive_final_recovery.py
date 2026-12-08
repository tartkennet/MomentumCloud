"""Wait for the independent annual dividend recovery, then preserve all completed sealed chunks."""
import os,subprocess,tempfile,json,time,hashlib
from pathlib import Path
from cache_momentum_inputs import transfer
def archive(run,name):
 with tempfile.TemporaryDirectory() as d:
  d=Path(d);folder=d/"inputs";folder.mkdir()
  try:
   subprocess.run(["gh","run","download",str(run),"--name",name,"--dir",str(folder)],check=True,timeout=180)
   dest=d/("research_durable_"+str(run)+"_"+name+".sealed")
   transfer("seal",folder,dest)
   subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(dest)],check=True,timeout=240)
   print("RESEARCH_ARCHIVE",run,name,hashlib.sha256(dest.read_bytes()).hexdigest(),"SEALED",flush=True)
  except Exception as e:print("RESEARCH_ARCHIVE_BLOCKED",run,name,type(e).__name__,flush=True)
archive(48131750778,"research-data-rescue")
run=48156614025
pending=set(range(2020,2027));deadline=time.monotonic()+2100
while pending and time.monotonic()<deadline:
 raw=subprocess.check_output(["gh","api","repos/"+os.environ["GITHUB_REPOSITORY"]+"/actions/runs/"+str(run)+"/artifacts"],text=True,timeout=30)
 available={x["name"] for x in json.loads(raw)["artifacts"] if not x["expired"]}
 for year in sorted(pending):
  name="research-us-dividends-"+str(year)
  if name in available:archive(run,name);pending.remove(year)
 if pending:time.sleep(30)
print("DIVIDEND_ARCHIVE_MISSING_YEARS",sorted(pending),flush=True)
