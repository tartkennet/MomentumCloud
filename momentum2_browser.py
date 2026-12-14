"""Verify the mobile and desktop user flow without touching accepted paper state."""
import json
import shutil
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright


def main():
    report=json.loads(Path("public/data/momentum2.json").read_text())
    report["delivery"]={"verified":True}
    report["generated_at"]="2026-11-30T22:00:00+00:00"
    fixture=[dict(ticker="TEST"+str(i).zfill(3),name="Isolerad testaktie",price=20,r21=.1,r63=.2,r126=.3,r252=.4,
        relative_strength_63=.1,vol63=.2,volume_ratio=1.1,drawdown_from_high=-.03,sector="Test "+str(i//3),score=100-i,rank=i+1)
        for i in range(60)]
    report["rankings"]={m:fixture[:50] for m in ("A","B","C")}
    report["fx"]=dict(usdsek=10.,date="2026-11-30",source="ISOLATED_TEST")
    report["screening"]=dict(total=5288,analyzed=2495,qualified=60,excluded=5228,complete=False,profile_coverage=.02,
        reasons={"INCREMENTAL_COLLECTION_BUDGET":2793,"MARKET_CAP_UNDER_300M_USD":250})
    report["sources"]=[dict(source="Massive",status="VERIFIED_COMPLETED_SESSIONS",as_of="2026-11-27")]
    report["evaluation"]=dict(named_examples=[dict(ticker="ANF",status="EXCLUDED",reason="INCREMENTAL_COLLECTION_BUDGET")],
        strongest_1m=[dict(ticker="TEST000",return_1m=.1,trend_start="2026-09-20",
        first_observed_at="2026-11-30T22:00:00+00:00",earlier_exclusion={"reason":"MARKET_CAP_NOT_VERIFIABLE"})])
    report["accounts"]["A"]["positions"]=[dict(ticker="TEST000",name="Isolerat testbolag",quantity=230,value_sek=234567.89,
        return_pct=-12.34,price_usd=123.45,purchase_price_usd=134.56,price_delayed=True,
        price_as_of="2026-12-01T20:45:00+00:00",daily_change_sek=1234.56,daily_return_pct=1.23,
        fx_effect_sek=-2345.67,score=99,exit_level=18)]
    report["accounts"]["A"]["pending"]=dict(orders=[dict(ticker="TEST001",side="BUY",quantity=2,reason="INITIAL_PAPER_PORTFOLIO")])
    blocked=False
    def reply(route):
        if blocked:
            return route.fulfill(status=503,content_type="application/json",body=json.dumps(dict(version=report["version"],delivery={"verified":False},accounts={},errors=["CURRENT_JOURNAL_UNAVAILABLE"])))
        from urllib.parse import urlparse,parse_qs
        query=parse_qs(urlparse(route.request.url).query)
        model=query.get("model",[None])[0]
        if model:
            offset=int(query.get("offset",[0])[0])
            result=dict(version=report["version"],mode="PAPER_ONLY",model=model,generation=report["generated_at"],
                        total=len(fixture),rows=fixture[offset:offset+500],delivery={"verified":True})
        else:result=report
        route.fulfill(status=200,content_type="application/json",body=json.dumps(result))
    out=Path("momentum2_browser_checks")
    out.mkdir(exist_ok=True)
    server=ThreadingHTTPServer(("127.0.0.1",8769),partial(SimpleHTTPRequestHandler,directory="public"))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as pw:
            executable=shutil.which("google-chrome") or shutil.which("chromium")
            if not executable:
                raise RuntimeError("CI_BROWSER_NOT_INSTALLED")
            browser=pw.chromium.launch(executable_path=executable,headless=True)
            result=[]
            for width in (1440,390,320):
                page=browser.new_page(viewport={"width":width,"height":920})
                errors=[]
                page.on("pageerror",lambda e:errors.append(str(e)))
                page.route("**/api/momentum2*",reply)
                page.goto("http://127.0.0.1:8769/index.html",wait_until="networkidle")
                for name in ("overview","models","ranking","transactions","research","operations"):
                    page.locator("nav [data-tab="+name+"]").click()
                    page.locator("#"+name).wait_for(state="visible")
                    if name in ("overview","ranking"):
                        container=page.locator("#positions" if name=="overview" else "#rank-table")
                        container.locator("tbody tr").first.wait_for()
                        assert container.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1"),(width,name)
                        if width<=1100:
                            assert container.locator(".mobile-label:visible").first.is_visible(),(width,name)
                        if name=="overview":
                            cells=container.locator("tbody tr").first.locator("td")
                            assert "Isolerat testbolag" in cells.nth(0).inner_text()
                            assert "+" in cells.nth(1).locator(".holding-performance.gain").inner_text()
                            assert "12,34" in cells.nth(2).locator(".holding-performance.loss").inner_text()
                    if not page.evaluate("document.documentElement.scrollWidth<=innerWidth"):
                        page.screenshot(path=str(out/("overflow-"+str(width)+"-"+name+".png")),full_page=True)
                        offenders=page.evaluate("[...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>innerWidth+1&&!e.closest('[hidden]')).map(e=>({tag:e.tagName,id:e.id,width:e.getBoundingClientRect().width,right:e.getBoundingClientRect().right})).slice(0,12)")
                        print("OVERFLOW",width,name,page.evaluate("({inner:innerWidth,scroll:document.documentElement.scrollWidth,x:scrollX})"),json.dumps(offenders),flush=True)
                        raise AssertionError((width,name))
                page.locator("nav [data-tab=ranking]").click()
                page.locator("#rank-count").select_option("all")
                page.wait_for_function("document.querySelectorAll('#rank-table tbody tr').length===60")
                assert page.locator("#rank-table").evaluate("(el) => el.scrollWidth <= el.clientWidth + 1")
                page.locator("#rank-model").select_option("B")
                page.wait_for_function("document.querySelectorAll('#rank-table tbody tr').length===60")
                page.locator("nav [data-tab=models]").click()
                page.locator("#capital").fill("100")
                page.locator("#capital-form button").click()
                assert "kapitalunderskott" in page.locator("#capital-preview").inner_text()
                assert page.locator("#capital-preview tbody tr").count()==10
                assert all(int(x)>0 for x in page.locator("#capital-preview tbody tr td:nth-child(2)").all_text_contents())
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                page.locator("nav [data-tab=overview]").click()
                page.screenshot(path=str(out/("mobile-"+str(width)+".png")),full_page=True)
                blocked=True
                page.evaluate("load()")
                assert "DELIVERY BLOCKED" in page.locator("#status").inner_text()
                assert page.locator("#positions tbody tr").count()==0
                assert page.locator("#primary-metrics").inner_text()==""
                blocked=False
                page.evaluate("load()")
                page.locator("#positions tbody tr").first.wait_for()
                assert not errors,errors
                result.append(dict(width=width,panels=6,overflow=False,script_errors=0))
                page.close()
            browser.close()
        (out/"results.json").write_text(json.dumps(result,indent=2))
        print("MOMENTUM2_BROWSER_PASS",result,flush=True)
    finally:
        server.shutdown()


if __name__=="__main__":
    main()
