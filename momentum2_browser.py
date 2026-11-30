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
                page.route("**/api/momentum2",lambda route:route.fulfill(status=200,content_type="application/json",body=json.dumps(report)))
                page.goto("http://127.0.0.1:8769/index.html",wait_until="networkidle")
                for name in ("overview","models","ranking","transactions","research","operations"):
                    page.locator("nav [data-tab="+name+"]").click()
                    page.locator("#"+name).wait_for(state="visible")
                    if not page.evaluate("document.documentElement.scrollWidth<=innerWidth"):
                        page.screenshot(path=str(out/("overflow-"+str(width)+"-"+name+".png")),full_page=True)
                        offenders=page.evaluate("[...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>innerWidth+1&&!e.closest('[hidden]')).map(e=>({tag:e.tagName,id:e.id,width:e.getBoundingClientRect().width,right:e.getBoundingClientRect().right})).slice(0,12)")
                        print("OVERFLOW",width,name,page.evaluate("({inner:innerWidth,scroll:document.documentElement.scrollWidth,x:scrollX})"),json.dumps(offenders),flush=True)
                        raise AssertionError((width,name))
                page.locator("nav [data-tab=models]").click()
                page.locator("#capital").fill("1000")
                page.locator("#capital-form button").click()
                assert "INVEST" not in page.locator("#capital-preview").inner_text().upper()
                page.locator("nav [data-tab=overview]").click()
                page.screenshot(path=str(out/("mobile-"+str(width)+".png")),full_page=True)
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
