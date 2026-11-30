"""Verify deployed UI and accepted journal using actual production responses."""
import json
import os
import shutil
import time
from pathlib import Path
import requests


def main():
    base="https://momentum-cloud.vercel.app"
    out=Path("momentum2_production_checks")
    out.mkdir(exist_ok=True)
    run=os.environ["GITHUB_RUN_ID"]
    current=None
    for attempt in range(12):
        response=requests.get(base+"/api/momentum2",params={"verification":str(time.time_ns())},timeout=(5,20),headers={"cache-control":"no-cache"})
        if response.status_code==200:
            current=response.json()
            if current.get("journal_evidence",{}).get("run")==run:
                break
        time.sleep(20)
    assert current and current.get("journal_evidence",{}).get("run")==run,"CURRENT_JOURNAL_NOT_DELIVERED"
    assert current["live_approved"] is False and current["broker_orders_enabled"] is False
    assert current["initial_sek"]==25000 and current["start_date"]=="2026-12-01"
    page=requests.get(base,timeout=(5,20))
    assert page.status_code==200 and "/momentum2.js" in page.text
    results=dict(status="PASS",http_dashboard=page.status_code,http_api=200,run=run,
                 cohort=current["version"],screening=current.get("screening"),paper_status=current["status"],
                 verified_fills={m:len(a.get("trades",[])) for m,a in current["accounts"].items()},
                 first_execution_session="2026-12-01",execution_verified=False,
                 reason=current.get("source_capabilities",{}).get("intraday"))
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=shutil.which("google-chrome") or shutil.which("chromium"),headless=True)
            for width in (390,320):
                tab=browser.new_page(viewport={"width":width,"height":900})
                errors=[]
                tab.on("pageerror",lambda e:errors.append(str(e)))
                tab.goto(base,wait_until="networkidle")
                tab.locator("#primary-metrics .card").first.wait_for()
                for name in ("overview","models","ranking","transactions","research","operations"):
                    tab.locator("nav [data-tab="+name+"]").click()
                    tab.locator("#"+name).wait_for(state="visible")
                    assert tab.evaluate("document.documentElement.scrollWidth<=innerWidth"),(width,name)
                assert not errors,errors
                tab.locator("nav [data-tab=overview]").click()
                tab.screenshot(path=str(out/("production-"+str(width)+".png")),full_page=True)
                tab.close()
            browser.close()
        results["mobile_browser"]="PASS"
    except ImportError:
        results["mobile_browser"]="NOT_INSTALLED_IN_DATA_JOB"
    (out/"result.json").write_text(json.dumps(results,indent=2))
    print("MOMENTUM2_PRODUCTION_VERIFIED",json.dumps(results),flush=True)


if __name__=="__main__":
    main()
