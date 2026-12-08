"""CAS encrypted owner-only journal and immutable legacy archives."""
import argparse,hashlib,json,os,subprocess,tempfile
from datetime import datetime,timezone
from pathlib import Path
from momentum_core_data import atomic_json,read_json
from publish_h3_snapshot import git
from momentum2_strategy import VERSION,digest
from momentum2_portfolio import audit
from momentum2_private import seal_report
from cache_momentum_inputs import transfer
BRANCH="momentum2-observed-snapshots"
LEGACY=("best-v2-user-snapshots","best-v2-observed-snapshots","best-observed-snapshots",
        "quality-observed-snapshots","h3-observed-snapshots","h3-sek-valuations")

def archives():
    records = []
    for branch in LEGACY:
        remote = git("ls-remote","--heads","origin","refs/heads/"+branch)
        if not remote:
            continue
        sha = remote.split()[0]
        name = "archive-20261130-"+branch
        existing = git("ls-remote","--tags","origin","refs/tags/"+name)
        if not existing:
            git("fetch","--no-tags","origin","refs/heads/"+branch)
            git("push","origin",sha+":refs/tags/"+name)
        else:
            sha = existing.split()[0]
        records.append(dict(name=branch,archive_branch=name,commit=sha,
            url="https://github.com/"+os.environ["GITHUB_REPOSITORY"]+"/tree/"+sha))
    return records



def publish(folder,manifest):
    folder=Path(folder).resolve()
    state,report=read_json(folder/"state.json"),read_json(folder/"report.json")
    meta=read_json(manifest)
    audit(state)
    assert report["version"]==VERSION and report["live_approved"] is False and report["broker_orders_enabled"] is False
    remote=git("ls-remote","--heads","origin","refs/heads/"+BRANCH)
    if remote:
        git("fetch","--no-tags","origin","refs/heads/"+BRANCH)
        base=git("rev-parse","FETCH_HEAD")
        prior_meta=json.loads(git("show","FETCH_HEAD:momentum2-current-manifest.json"))
        old=read_json("momentum2_previous/state.json")
        assert digest(old)==prior_meta["state_sha256"]==state["previous_state_sha256"],"JOURNAL_COMPARE_AND_SWAP_FAILED"
        for model in ("A","B","C"):
            for field in ("trades","equity","decisions","attempts","events"):
                prior=old["accounts"][model][field]
                assert state["accounts"][model][field][:len(prior)]==prior,"ACCEPTED_HISTORY_CHANGED"
    else:
        base=git("rev-parse","HEAD")
        assert state["previous_state_sha256"] is None
    if not state.get("archive"):
        state["archive"]=dict(registered_at=datetime.now(timezone.utc).isoformat(),legacy_accounts=archives(),read_only=True)
    if (folder/"backtest.json").exists():
        state["historical_backtest"]=read_json(folder/"backtest.json")
        report["historical_backtest"]=state["historical_backtest"]
    report["archive"]=state["archive"]
    report["state_sha256"]=digest(state)
    record=os.environ["GITHUB_RUN_ID"]+"-"+os.environ.get("GITHUB_RUN_ATTEMPT","1")
    report["journal_evidence"]=dict(record=record,run=meta["run"],attempt=meta["attempt"],source_commit=meta["source_commit"])
    meta.update(state_sha256=digest(state),report_sha256=digest(report),private_delivery=True)
    with tempfile.TemporaryDirectory(prefix="momentum2-owner-") as tmp:
        tmp=Path(tmp)
        private=tmp/"private"
        private.mkdir()
        atomic_json(private/"state.json",state)
        atomic_json(private/"report.json",report)
        asset="momentum2_journal_"+str(meta["cache_slot"])+".sealed"
        sealed=tmp/asset
        transfer("seal",private,sealed)
        subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(sealed),"--clobber","--repo",os.environ["GITHUB_REPOSITORY"]],check=True,timeout=180)
        meta.update(journal_asset=asset,journal_sha256=hashlib.sha256(sealed.read_bytes()).hexdigest())
        work=tmp/"work"
        git("worktree","add","--detach",str(work),base)
        try:
            journal=work/"momentum2-journal"
            journal.mkdir(exist_ok=True)
            destination=journal/(record+".json")
            assert not destination.exists(),"IMMUTABLE_OBSERVATION_ALREADY_PUBLISHED"
            atomic_json(destination,dict(manifest=meta,status=report["status"],price_as_of=report.get("price_as_of"),
                pending_paper_order_count=sum(len((a.get("pending") or {}).get("orders",[])) for a in state["accounts"].values()),
                screening=report.get("screening"),verified_close=report.get("valuation_update",{}).get("verified_close"),
                trades={m:[t["id"] for t in a["trades"]] for m,a in state["accounts"].items()}))
            atomic_json(work/"momentum2-state.enc.json",seal_report(state))
            atomic_json(work/"public/data/momentum2.enc.json",seal_report(report))
            atomic_json(work/"momentum2-current-manifest.json",meta)
            config=read_json(work/"vercel.json")
            config.setdefault("git",{}).setdefault("deploymentEnabled",{})[BRANCH]=False
            atomic_json(work/"vercel.json",config)
            git("add","momentum2-state.enc.json","momentum2-journal","momentum2-current-manifest.json","public/data/momentum2.enc.json","vercel.json",cwd=work)
            git("-c","user.name=github-actions[bot]","-c","user.email=41898282+github-actions[bot]@users.noreply.github.com","commit","-m","Owner-only Momentum observation "+record,cwd=work)
            git("push","origin","HEAD:refs/heads/"+BRANCH,cwd=work)
            print("MOMENTUM2_PUBLISHED",record,report["status"],"ENCRYPTED_OWNER_ONLY",flush=True)
        finally:
            git("worktree","remove","--force",str(work))
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--folder",required=True)
    p.add_argument("--manifest",required=True)
    args=p.parse_args()
    publish(args.folder,args.manifest)
