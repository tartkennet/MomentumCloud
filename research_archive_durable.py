"""Preserve already collected inputs before seven-day artifact expiry. Private encrypted files only."""
import os,subprocess,tempfile,json,hashlib
from pathlib import Path
from cache_momentum_inputs import transfer
RECORDS=[[48132786623,"research-benchmark-levels"],[48133160529,"research-esma-snapshots"],[48132071317,"research-nasdaq-monthly"],[48138016820,"research-sec-history-bulk"],[48137779748,"research-se-identity"],[48138557134,"research-se-full-quote"],[48139050101,"research-se-split-reconciled"],[48138872314,"research-us-early-universe"],[48154134869,"research-us-actions"],[48154326851,"research-us-pit-profiles"]]
for run,name in RECORDS:
    with tempfile.TemporaryDirectory() as d:
        d=Path(d);download=d/"download";download.mkdir()
        asset="research_durable_"+str(run)+"_"+name+".sealed"
        try:
            subprocess.run(["gh","run","download",str(run),"--name",name,"--dir",str(download)],check=True,timeout=180)
            dest=d/asset;transfer("seal",download,dest)
            # Unique, immutable research artifact, never overwrite a production journal.
            subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(dest)],check=True,timeout=240)
            print("RESEARCH_ARCHIVE",run,name,hashlib.sha256(dest.read_bytes()).hexdigest(),"SEALED",flush=True)
        except Exception as e:
            print("RESEARCH_ARCHIVE_BLOCKED",run,name,type(e).__name__,flush=True)
