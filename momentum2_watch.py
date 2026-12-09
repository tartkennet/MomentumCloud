"""Server-side fallback to cron: warm inputs now, observe trading without a browser."""
import json,os,subprocess,time
from datetime import datetime,timezone
from momentum2_data import calendar
from momentum2_valuation import close_available


def overnight_target(now,cal):
    closed=datetime.fromisoformat(cal["expected_close_at"])
    day=cal["expected_close"]
    return day if 0<=(now-closed).total_seconds()<24*3600 else None


def dispatch_due(now,cal,running,last_completed_at,complete,close_verified=False,has_pending=True):
    if running:return False
    if cal.get("regular_close"):
        since_close=(now-datetime.fromisoformat(cal["regular_close"])).total_seconds()
        if since_close>=0:
            return since_close>=900 and not close_verified and (
                last_completed_at is None or (now-last_completed_at).total_seconds()>=600)
    if not complete:return True
    if not cal['trading'] or not has_pending:return False
    return last_completed_at is None or (now-last_completed_at).total_seconds()>=300


def active_run(run, now):
    """Ignore abandoned queued records beyond the workflow's 65-minute job budget."""
    if run.get("status")=="completed":return False
    try:
        updated=datetime.fromisoformat(run["updated_at"].replace("Z","+00:00"))
        return 0 <= (now-updated).total_seconds() < 90*60
    except (KeyError,ValueError,TypeError):
        return True

def main():
    repo=os.environ['GITHUB_REPOSITORY']
    def gh(*args):return subprocess.check_output(['gh',*args],text=True).strip()
    started=time.monotonic()
    while True:
        now=datetime.now(timezone.utc)
        cal=calendar(now)
        target=overnight_target(now,cal)
        if not target and cal['current_session'] is None:return
        if time.monotonic()-started>210*60:
            gh('workflow','run','momentum2_watch.yml','--ref','main','--repo',repo)
            print('WATCH_HANDOFF',now.isoformat(),flush=True)
            return
        raw=json.loads(gh('api','repos/'+repo+'/actions/runs?branch=main&per_page=40'))
        runs=[r for r in raw['workflow_runs'] if r.get('path')=='.github/workflows/momentum2.yml']
        running=any(active_run(r,now) for r in runs)
        completed=[r for r in runs if r['status']=='completed']
        latest=completed[0] if completed else None
        last=datetime.fromisoformat(latest['updated_at'].replace('Z','+00:00')) if latest else None
        bad=[r for r in completed if r['head_sha']==os.environ['GITHUB_SHA']][:3]
        if len(bad)==3 and all(r['conclusion']=='failure' for r in bad):raise RuntimeError('REPEATED_PAPER_JOB_FAILURE')
        # Successful full screening is visible without decrypting financial records.
        complete=False
        close_verified=False
        verified_day=None
        has_pending=True # conservative until first new-format proof
        try:
            branch='momentum2-observed-snapshots'
            meta=json.loads(gh('api','repos/'+repo+'/contents/momentum2-current-manifest.json?ref='+branch,'-H','Accept: application/vnd.github.raw+json'))
            record=meta['run']+'-'+str(meta['attempt'])
            proof=json.loads(gh('api','repos/'+repo+'/contents/momentum2-journal/'+record+'.json?ref='+branch,'-H','Accept: application/vnd.github.raw+json'))
            complete=bool(proof.get('screening',{}).get('complete') and proof.get('screening',{}).get('profile_coverage',0)>=.90)
            verified_day=proof.get('verified_close')
            close_verified=bool(target and verified_day==target)
            if isinstance(proof.get('pending_paper_order_count'),int):has_pending=proof['pending_paper_order_count']>0
        except (subprocess.CalledProcessError,KeyError,ValueError):pass
        available=[d for d in cal["sessions"] if now>=close_available(d)]
        missing_close=bool(available and (not verified_day or verified_day<available[-1]))
        if target and not missing_close and now<close_available(target) and not cal['trading']:
            print('WATCH_WAITING_FOR_DAILY_SOURCE',target,flush=True)
            return
        if target and close_verified and not cal['trading'] and (
            cal['current_session']==target or now.astimezone(close_available(target).tzinfo).hour < 7
        ):
            return
        if missing_close or (target and not close_verified):
            due=not running and missing_close and (
                last is None or (now-last).total_seconds()>=600)
            options=['-f','valuation_only=true']
        elif cal['trading']:
            due=dispatch_due(now,cal,running,last,complete,has_pending=has_pending)
            options=[]
        else:
            due=False
            options=[]
        if due:
            gh('workflow','run','momentum2.yml','--ref','main','--repo',repo,*options)
            print('WATCH_DISPATCH',now.isoformat(),'complete',complete,'trading',cal['trading'],flush=True)
            time.sleep(60)
        elif cal['trading'] and complete and not has_pending:
            # No trading decision to execute. The regular closing run is scheduled separately.
            print('WATCH_IDLE_NO_PENDING_PAPER_ORDER',now.isoformat(),flush=True)
            return
        else:time.sleep(30)


if __name__=='__main__':main()
