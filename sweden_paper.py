"""Independent Swedish paper cohort. Never imports or writes the US journal."""
import copy, json, os, math, sys, tempfile, subprocess, hashlib, shutil
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from collections import Counter
import momentum2_strategy as strategy

VERSION="momentumcloud-2.0-se-20261208"
BRANCH="momentum2-se-observed-snapshots"
TZ=ZoneInfo("Europe/Stockholm")
INITIAL=25000
def new_state(now):
    return dict(version=VERSION,market="SE",start_date=now.astimezone(TZ).date().isoformat(),created_at=now.isoformat(),initial_sek=INITIAL,
        accounts={m:dict(cash_sek=INITIAL,positions=[],trades=[],decisions=[],curve=[],exposure_target=1) for m in strategy.WEIGHTS},runs=[])

def verify(state):
    assert state["version"]==VERSION and state["market"]=="SE" and state["initial_sek"]==INITIAL
    assert set(state["accounts"])==set(strategy.WEIGHTS)
    if "engine" in state:
        from sweden_engine import ledger_audit
        ledger_audit(state["engine"])
        return True
    for a in state["accounts"].values():
        cash=INITIAL; held=Counter(); ids=set()
        for t in a["trades"]:
            assert t["id"] not in ids and t["decision_at"]<t["quote_as_of"]<=t["recorded_at"]
            ids.add(t["id"]); q=t["quantity"]; p=t["price_sek"]
            assert type(q) is int and q>0 and math.isfinite(p) and p>0
            assert math.isclose(t["fees_sek"],max(1,q*p*.0025)+q*p*.0015,abs_tol=1e-6)
            signed=q if t["side"]=="BUY" else -q
            cash-=signed*p+t["fees_sek"]; held[t["ticker"]]+=signed
            assert cash>=-1e-6 and held[t["ticker"]]>=0
        assert math.isclose(cash,a["cash_sek"],abs_tol=1e-6)
        assert {k:v for k,v in held.items() if v}=={p["ticker"]:p["quantity"] for p in a["positions"]}
    return True

def report(state,now,observation):
    verify(state)
    accounts={}
    for m,a in state["accounts"].items():
        nav=a["cash_sek"] if not a["positions"] else None
        accounts[m]=dict(a,nav_sek=nav,return_pct=100*(nav/INITIAL-1) if nav is not None else None,
            daily_change_sek=None,daily_change_pct=None,fees_sek=sum(t["fees_sek"] for t in a["trades"]))
    return dict(schema_version=2,version=VERSION,market="SE",mode="PAPER_ONLY",live_approved=False,broker_orders_enabled=False,
        primary_model="A",start_date=state["start_date"],initial_sek=INITIAL,generated_at=now.isoformat(),last_success_at=None,
        price_as_of=None,ranking_verification={"verified":False},status="DATA_BLOCKED",accounts=accounts,
        weights=strategy.WEIGHTS,risk_rules={**strategy.RULES,"fx_fee":0,"commission_min_sek":1,"threshold_currency":"USD equivalent in SEK"},
        benchmark={"name":"OMX Stockholm GI","status":"DATA_BLOCKED"},currency="SEK",screening=observation.get("screening",{}),
        sources=observation.get("sources",{}),provisional_rankings=observation.get("provisional_rankings",{}),provisional_rankings_note=observation.get("provisional_rankings_note"),errors=observation.get("errors",[]),expected_price_as_of=observation.get("expected_price_as_of"),
        journal_evidence={"run":os.getenv("GITHUB_RUN_ID"),"attempt":os.getenv("GITHUB_RUN_ATTEMPT"),"source_commit":os.getenv("GITHUB_SHA")},
        accounting_audit={"status":"PASS","models":3},historical_backtest={"status":"DATA_BLOCKED","reason":"Missing independently verified complete point-in-time panel."})

def git(*args,cwd=None):
    return subprocess.check_output(["git",*args],cwd=cwd,text=True).strip()

def main():
    from momentum2_private import seal_report
    from cache_momentum_inputs import transfer
    now=datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        d=Path(d); private=d/"private";private.mkdir()
        remote=git("ls-remote","--heads","origin","refs/heads/"+BRANCH)
        prior_report=None
        if remote:
            git("fetch","--no-tags","origin","refs/heads/"+BRANCH)
            base=git("rev-parse","FETCH_HEAD")
            meta=json.loads(git("show",base+":sweden-manifest.json"))
            sealed=d/"prior.sealed"
            subprocess.run(["gh","release","download","momentum2-paper-inputs-v1","--pattern",meta["asset"],"--output",str(sealed)],check=True,timeout=180)
            assert hashlib.sha256(sealed.read_bytes()).hexdigest()==meta["sha256"]
            transfer("unseal",private,sealed)
            state=json.loads((private/"state.json").read_text())
            prior_report=json.loads((private/"report.json").read_text())
            assert strategy.digest(state)==meta["state_sha256"]
            verify(state)
        else:
            base=git("rev-parse","HEAD");state=new_state(now)
        observation_path=Path("se-observation.json")
        observation=json.loads(observation_path.read_text()) if observation_path.exists() else {"errors":["INITIALIZED_AWAITING_DAILY_SOURCE_CHECK"]}
        # A delayed runner on a weekend or before the next close must still
        # observe the latest completed session; never regress accepted state.
        if prior_report and observation.get("expected_price_as_of") and prior_report.get("price_as_of") and observation["expected_price_as_of"]<prior_report["price_as_of"]:
            raise RuntimeError("REFUSING_REGRESSIVE_SWEDISH_OBSERVATION")

        raw=Path(os.environ.get("RUNNER_TEMP","/tmp"))/"se-trades-day.bin"
        if raw.exists() and observation.get("sources",{}).get("Nasdaq_regulatory",{}).get("status")=="DOWNLOADED_UNPARSED_POST_TRADE":
            archive=d/"exchange";archive.mkdir()
            shutil.copyfile(raw,archive/"nasdaq-post-trade.bin")
            (archive/"manifest.json").write_text(json.dumps(observation["sources"]["Nasdaq_regulatory"]))
            raw_asset="sweden_exchange_"+observation["expected_price_as_of"]+"_"+os.environ["GITHUB_RUN_ID"]+"_"+os.environ.get("GITHUB_RUN_ATTEMPT","1")+".sealed"
            raw_sealed=d/raw_asset;transfer("seal",archive,raw_sealed)
            subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(raw_sealed)],check=True,timeout=180)
            observation["sources"]["Nasdaq_regulatory"]["archive_sha256"]=hashlib.sha256(raw_sealed.read_bytes()).hexdigest()
            observation["sources"]["Nasdaq_regulatory"]["archive_asset"]=raw_asset
        daily_quotes=Path(os.environ.get("RUNNER_TEMP","/tmp"))/"se-daily-quotes"
        if (daily_quotes/"manifest.json").exists():
            quote_asset="sweden_quotes_"+observation["expected_price_as_of"]+"_"+os.environ["GITHUB_RUN_ID"]+"_"+os.environ.get("GITHUB_RUN_ATTEMPT","1")+".sealed"
            quote_sealed=d/quote_asset;transfer("seal",daily_quotes,quote_sealed)
            subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(quote_sealed)],check=True,timeout=180)
            observation["sources"]["Yahoo_history"]["archive_asset"]=quote_asset
            observation["sources"]["Yahoo_history"]["archive_sha256"]=hashlib.sha256(quote_sealed.read_bytes()).hexdigest()
        state["runs"].append({"at":now.isoformat(),"source_run":os.getenv("GITHUB_RUN_ID"),"observation":observation})
        r=report(state,now,observation)
        levels=observation.get("benchmark_levels",{})
        anchor=levels.get(state["start_date"])
        if anchor:
            points=[{"date":d,"nav_sek":INITIAL*v/anchor,"return_pct":100*(v/anchor-1)} for d,v in sorted(levels.items()) if d>=state["start_date"]]
            r["benchmark"]={"name":"OMX Stockholm GI","status":"VERIFIED" if points[-1]["date"]==observation.get("expected_price_as_of") else "VERIFIED_PRIOR_DATE",
                            "as_of":points[-1]["date"],"source":"FRED NASDAQOMXSGI","anchor":anchor,"curve":points}
        panel_path=Path("se-verified-panel.json")
        if panel_path.exists():
            try:
                from sweden_engine import advance
                import exchange_calendars as xcals
                engine,accepted=advance(state.get("engine"),json.loads(panel_path.read_text()),now,state["start_date"],xcals.get_calendar("XSTO"))
                if accepted:
                    state["engine"]=engine
                    state["accounts"]=accepted["accounts"]
                    r.update(accepted,version=VERSION,market="SE",currency="SEK",generated_at=now.isoformat(),mode="PAPER_ONLY",
                             journal_evidence=r["journal_evidence"],historical_backtest=r["historical_backtest"])
                    r["sources"]=observation.get("sources",{})
                    # Preserve the independently dated, start-anchored index report above.
                elif prior_report and prior_report.get("price_as_of")==observation.get("expected_price_as_of") and prior_report.get("ranking_verification",{}).get("verified"):
                    # Idempotent same-session retries must not falsely invalidate a previously
                    # accepted result or duplicate paper trades. Retain the successful journal.
                    evidence=r["journal_evidence"]
                    r=copy.deepcopy(prior_report)
                    r["journal_evidence"]=evidence
                    r["checked_at"]=now.isoformat()
            except (ValueError,RuntimeError) as e:
                r["errors"].append(str(e))
        if r["status"]=="DATA_BLOCKED" and prior_report and prior_report.get("ranking_verification",{}).get("verified") and prior_report.get("price_as_of")==observation.get("expected_price_as_of"):
            evidence=r["journal_evidence"]
            current_errors=r["errors"]
            r=copy.deepcopy(prior_report)
            r["journal_evidence"]=evidence
            r["checked_at"]=now.isoformat()
            r["latest_source_check_errors"]=current_errors
        if "engine" in state and r["status"]=="DATA_BLOCKED" and prior_report:
            # Preserve accepted holdings, deals and prior marked values with explicit
            # price dates. A failed refresh never advances last_success_at.
            for k in ("accounts","price_as_of","last_success_at","top50","benchmark"):
                if k in prior_report:r[k]=prior_report[k]
            r["ranking_verification"]={"verified":False,"as_of":r["price_as_of"]}
            for a in r["accounts"].values():
                a["daily_change_sek"]=None;a["daily_change_pct"]=None
        verify(state)
        (private/"state.json").write_text(json.dumps(state,allow_nan=False))
        (private/"report.json").write_text(json.dumps(r,allow_nan=False))
        asset="sweden_journal_"+os.environ["GITHUB_RUN_ID"]+"_"+os.environ.get("GITHUB_RUN_ATTEMPT","1")+".sealed"
        sealed=d/asset; transfer("seal",private,sealed)
        subprocess.run(["gh","release","upload","momentum2-paper-inputs-v1",str(sealed)],check=True,timeout=180)
        meta={"asset":asset,"sha256":hashlib.sha256(sealed.read_bytes()).hexdigest(),"state_sha256":strategy.digest(state),"run":os.environ["GITHUB_RUN_ID"],"attempt":os.environ.get("GITHUB_RUN_ATTEMPT","1"),"source_commit":os.environ["GITHUB_SHA"],"expected_price_as_of":r.get("expected_price_as_of")}
        work=d/"work";git("worktree","add","--detach",str(work),base)
        try:
            def write(path,obj):
                p=work/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(obj,allow_nan=False))
            write("public/data/momentum2-se.enc.json",seal_report(r))
            write("sweden-manifest.json",meta)
            cfg=json.loads((work/"vercel.json").read_text());cfg.setdefault("git",{}).setdefault("deploymentEnabled",{})[BRANCH]=False;write("vercel.json",cfg)
            git("add","public/data/momentum2-se.enc.json","sweden-manifest.json","vercel.json",cwd=work)
            git("-c","user.name=github-actions[bot]","-c","user.email=41898282+github-actions[bot]@users.noreply.github.com","commit","-m","Sweden independent paper observation "+meta["run"],cwd=work)
            git("push","origin","HEAD:refs/heads/"+BRANCH,cwd=work)
            expected=git("rev-parse","HEAD",cwd=work)
            actual=git("ls-remote","--heads","origin","refs/heads/"+BRANCH,cwd=work).split()[0]
            if expected!=actual:raise RuntimeError("SWEDEN_JOURNAL_PUBLICATION_UNVERIFIED")
        finally:git("worktree","remove","--force",str(work))
        print("SWEDEN_PUBLISHED",r["status"],r["screening"],flush=True)

if __name__=="__main__":main()
