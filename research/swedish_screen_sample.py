"""Bounded public GETs for one IPO, one established XSTO share and one First North share."""
import csv
import io
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DAY = "2026-12-08"
SYMBOLS = {"HASKO B":"TX7988818","ATCO A":"TX63","VERT B":"TX3052526"}


def chart(public_id):
    url = ("https://api.nasdaq.com/api/nordic/instruments/" + public_id + "/chart?" +
           urlencode(dict(assetClass="SHARES",fromDate="2026-12-07",toDate=DAY,lang="en")))
    request = Request(url, headers={"Accept":"application/json"})
    with urlopen(request,timeout=15) as response:
        obj = json.load(response)
    data = obj.get("data")
    if not isinstance(data,dict):
        return dict(status="NO_DATA",provider_status=obj.get("status"))
    # Only keys and dated public points for these three specifically selected securities.
    return dict(fields=sorted(data),sample=str(data)[:1500])


if __name__ == "__main__":
    for symbol,public_id in SYMBOLS.items():
        try:
            result=chart(public_id)
        except (OSError,ValueError) as exc:
            result=dict(error=type(exc).__name__,http=getattr(exc,"code",None))
        print(symbol,json.dumps(result),flush=True)
    url="https://fred.stlouisfed.org/graph/fredgraph.csv?"+urlencode(dict(id="NASDAQOMXSGI",cosd="2026-12-07",coed=DAY))
    with urlopen(url,timeout=20) as response:
        rows=list(csv.DictReader(io.StringIO(response.read().decode("utf-8-sig"))))
    print("FRED",json.dumps(rows),flush=True)
