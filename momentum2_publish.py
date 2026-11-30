"""Compare-and-swap publication and immutable archive registration."""
import argparse
import copy
import json
import os
import tempfile
from pathlib import Path

from momentum_core_data import atomic_json,read_json
from publish_h3_snapshot import git
from momentum2_strategy import VERSION,digest
from momentum2_portfolio import audit

BRANCH = "momentum2-observed-snapshots"
LEGACY = ("best-v2-user-snapshots","best-v2-observed-snapshots","best-observed-snapshots",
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


def publish(folder, manifest):
    folder=Path(folder).resolve()
    state,report = read_json(folder/"state.json"),read_json(folder/"report.json")
    meta=read_json(manifest)
    audit(state)
    assert report["version"]==VERSION and report["live_approved"] is False and report["broker_orders_enabled"] is False
    remote=git("ls-remote","--heads","origin","refs/heads/"+BRANCH)
    if remote:
        git("fetch","--no-tags","origin","refs/heads/"+BRANCH)
        base=git("rev-parse","FETCH_HEAD")
    else:
        base=git("rev-parse","HEAD")
    if not state.get("archive"):
        state["archive"]=dict(registered_at=state["created_at"],legacy_accounts=archives(),read_only=True)
    if (folder/"backtest.json").exists():
        state["historical_backtest"]=read_json(folder/"backtest.json")
        report["historical_backtest"]=state["historical_backtest"]
    report["archive"]=state["archive"]
    report["state_sha256"]=digest(state)
    with tempfile.TemporaryDirectory(prefix="momentum2-publish-") as tmp:
        work=Path(tmp)/"work"
        git("worktree","add","--detach",str(work),base)
        try:
            path=work/"momentum2-state.json"
            if path.exists():
                old=read_json(path)
                assert state["previous_state_sha256"]==digest(old),"JOURNAL_COMPARE_AND_SWAP_FAILED"
                for model in ("A","B","C"):
                    for field in ("trades","equity","decisions","attempts","events"):
                        prior=old["accounts"][model][field]
                        assert state["accounts"][model][field][:len(prior)]==prior,"ACCEPTED_HISTORY_CHANGED"
            journal=work/"momentum2-journal"
            journal.mkdir(exist_ok=True)
            record=os.environ["GITHUB_RUN_ID"]+"-"+os.environ.get("GITHUB_RUN_ATTEMPT","1")
            destination=journal/(record+".json")
            assert not destination.exists(),"IMMUTABLE_OBSERVATION_ALREADY_PUBLISHED"
            report["journal_evidence"]=dict(record=record,**meta)
            atomic_json(destination,dict(manifest=meta,report_sha256=digest(report),state_sha256=digest(state),
                status=report["status"],price_as_of=report.get("price_as_of"),
                screening=report.get("screening"),errors=report.get("errors"),
                trades={m:[t["id"] for t in a["trades"]] for m,a in state["accounts"].items()}))
            atomic_json(path,state)
            atomic_json(work/"public/data/momentum2.json",report)
            atomic_json(work/"momentum2-current-manifest.json",meta)
            # Ensure this data branch never triggers a Vercel deployment.
            config=read_json(work/"vercel.json")
            config.setdefault("git",{}).setdefault("deploymentEnabled",{})[BRANCH]=False
            atomic_json(work/"vercel.json",config)
            git("add","momentum2-state.json","momentum2-journal","momentum2-current-manifest.json","public/data/momentum2.json","vercel.json",cwd=work)
            git("-c","user.name=github-actions[bot]","-c","user.email=41898282+github-actions[bot]@users.noreply.github.com",
                "commit","-m","Momentum 2 verified observation "+record,cwd=work)
            git("push","origin","HEAD:refs/heads/"+BRANCH,cwd=work)
            print("MOMENTUM2_PUBLISHED",record,report["status"],flush=True)
        finally:
            git("worktree","remove","--force",str(work))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--folder",required=True)
    p.add_argument("--manifest",required=True)
    a=p.parse_args()
    publish(a.folder,a.manifest)
