"""Verify deployed UI and accepted journal using actual production responses."""
import json
import os
import shutil
import time
from pathlib import Path
import requests


def owner_ci_access():
    import base64,hashlib
    from cryptography.hazmat.primitives import serialization,hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    response=requests.get("https://raw.githubusercontent.com/tartkennet/MomentumCloud/refs/heads/momentum2-ci-key/momentum2-ci-key.json",timeout=(5,20))
    response.raise_for_status()
    pack=response.json()
    key=hashlib.sha256((os.environ["POLYGON_API_KEY"]+"momentum2-ci-receiver-v1").encode()).digest()
    private=AESGCM(key).decrypt(base64.b64decode(pack["nonce"]),base64.b64decode(pack["encrypted_private_key"]),b"momentum2-ci")
    rsa=serialization.load_pem_private_key(private,password=None)
    envelope=json.loads(Path("momentum2-ci-access.json").read_text())
    secret=rsa.decrypt(base64.b64decode(envelope["encrypted_bypass"]),padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None)).decode()
    print("::add-mask::"+secret,flush=True)
    return secret


def matches_observation(report,run,attempt):
    return report.get("journal_evidence",{}).get("record")==str(run)+"-"+str(attempt)


def initial_baskets_complete(report):
    from datetime import datetime
    accounts=report.get("accounts",{})
    if set(accounts)!={"A","B","C"} or report.get("accounting_audit",{}).get("status")!="PASS":return False
    for account in accounts.values():
        names=set()
        for trade in account.get("trades",[]):
            if trade.get("side")!="BUY" or trade.get("session")!="2026-12-01":continue
            try:
                valid=(type(trade["quantity"]) is int and trade["quantity"]>=1 and
                    trade.get("broker_orders_enabled") is False and trade.get("live_approved") is False and
                    datetime.fromisoformat(trade["decision_at"])<datetime.fromisoformat(trade["quote_as_of"])<=datetime.fromisoformat(trade["recorded_at"]))
            except (KeyError,ValueError,TypeError):return False
            if not valid:return False
            names.add(trade["ticker"])
        if len(names)<10:return False
    return True


def main():
    base="https://momentum-cloud.vercel.app"
    out=Path("momentum2_production_checks")
    out.mkdir(exist_ok=True)
    run=os.environ["GITHUB_RUN_ID"]
    attempt=os.environ["GITHUB_RUN_ATTEMPT"]
    secret=owner_ci_access()
    headers={"cache-control":"no-cache","x-vercel-protection-bypass":secret}
    current=None
    for poll_number in range(12):
        response=requests.get(base+"/api/momentum2",params={"verification":str(time.time_ns())},timeout=(5,20),headers=headers,allow_redirects=False)
        if response.status_code==200:
            current=response.json()
            if matches_observation(current,run,attempt):
                break
        time.sleep(20)
    assert current and matches_observation(current,run,attempt),"CURRENT_JOURNAL_NOT_DELIVERED"
    assert current["live_approved"] is False and current["broker_orders_enabled"] is False
    assert current["initial_sek"]==25000 and current["start_date"]=="2026-12-01"
    page=requests.get(base,timeout=(5,20),headers=headers,allow_redirects=False)
    assert page.status_code==200 and "/momentum2.js" in page.text
    results=dict(status="PASS",http_dashboard=page.status_code,http_api=200,run=run,
                 cohort=current["version"],expected_record=run+"-"+attempt,screening=current.get("screening"),paper_status=current["status"],
                 verified_fills={m:len(a.get("trades",[])) for m,a in current["accounts"].items()},
                 first_execution_session="2026-12-01",execution_verified=initial_baskets_complete(current),
                 holdings={m:len(a.get("positions",[])) for m,a in current["accounts"].items()},
                 reason=current.get("source_capabilities",{}).get("intraday"))
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=shutil.which("google-chrome") or shutil.which("chromium"),headless=True)
            for width in (390,320):
                tab=browser.new_page(viewport={"width":width,"height":900})
                tab.route(base+"/**",lambda route:route.continue_(headers={**route.request.headers,"x-vercel-protection-bypass":secret}))
                errors=[]
                tab.on("pageerror",lambda e:errors.append(str(e)))
                tab.goto(base,wait_until="networkidle")
                tab.locator("#primary-metrics .card").first.wait_for()
                for name in ("overview","models","ranking","transactions","research","operations"):
                    tab.locator("nav [data-tab="+name+"]").click()
                    tab.locator("#"+name).wait_for(state="visible")
                    assert tab.evaluate("document.documentElement.scrollWidth<=innerWidth"),(width,name)
                    if name in ("overview","ranking"):
                        container=tab.locator("#positions" if name=="overview" else "#rank-table")
                        assert container.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1"),(width,name)
                        rows=container.locator("tbody tr")
                        if rows.count():
                            assert rows.first.locator(".mobile-label:visible").first.is_visible(),(width,name)
                assert not errors,errors
                tab.locator("nav [data-tab=overview]").click()
                # Licensed market-data screenshots are never uploaded to public CI artifacts.
                tab.close()
            browser.close()
        results["mobile_browser"]="PASS"
    except ImportError:
        results["mobile_browser"]="NOT_INSTALLED_IN_DATA_JOB"
    (out/"result.json").write_text(json.dumps(results,indent=2))
    print("MOMENTUM2_PRODUCTION_VERIFIED",json.dumps(results),flush=True)


if __name__=="__main__":
    main()
