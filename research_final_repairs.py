"""Repair missing January 2025 reference publication and archive latest profile estimates."""
import os,json,tempfile,subprocess,hashlib
from pathlib import Path
from research_esma_snapshots import day_snapshot
from cache_momentum_inputs import transfer
with tempfile.TemporaryDirectory() as d:
 root=Path(d);a=root/"profile";a.mkdir()
 subprocess.run(["gh","run","download","48158922959","--name","research-us-pit-profiles","--dir",str(a)],check=True,timeout=180)
 sealed=root/"research_durable_48158922959_research-us-pit-profiles.sealed";transfer("seal",a,sealed)
 subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(sealed)],check=True,timeout=180)
 print("LATEST_PIT_ARCHIVED",hashlib.sha256(sealed.read_bytes()).hexdigest(),flush=True)
 ref=root/"january";ref.mkdir();results=[]
 for date in ("2025-01-26","2025-01-18","2025-01-11"):
  r=day_snapshot(date,ref);results.append(r)
  if r["status"]=="VERIFIED_DATED_REFERENCE_SNAPSHOT":break
 (ref/"manifest.json").write_text(json.dumps(results))
 sealed=root/"research_esma_jan2025_repair.sealed";transfer("seal",ref,sealed)
 subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(sealed)],check=True,timeout=180)
 print("ESMA_JAN2025_REPAIR",json.dumps(results),flush=True)
