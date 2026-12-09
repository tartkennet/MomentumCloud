"""Bounded read-only public sample. No journal, secrets or strategy imports."""
import csv
import io
import json
import subprocess
import tempfile
from html.parser import HTMLParser
from urllib.parse import urlencode
from urllib.request import urlopen

PAGE = "https://spotlightstockmarket.se/en/market-overview/share-prices/search-share-prices-and-trades/"
DAY = "2026-11-09"


class TableRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None
        self.controls = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("type") == "radio":
            self.controls.append((attrs.get("name"), attrs.get("value"), "checked" in attrs))
        if tag == "tr":
            self.row = []
        elif tag in ("th", "td") and self.row is not None:
            self.cell = []

    def handle_data(self, value):
        if self.cell is not None:
            self.cell.append(value)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def get(url):
    with urlopen(url, timeout=15) as response:
        body = response.read(4_000_001)
        if len(body) > 4_000_000:
            raise ValueError("Response exceeded sample limit")
        return body.decode("utf-8-sig")


def spotlight(adjusted, result_type):
    query = urlencode(dict(companyAndMdaInsRefs="9100", endDate="11/9/2026", isAdjusted=adjusted,
                           resultType=result_type, startDate="10/9/2026" if result_type == 0 else "11/9/2026"))
    parser = TableRows()
    url = PAGE + "?" + query
    parser.feed(get(url))
    if not parser.rows:
        # The public page can render its controls and results after JavaScript loads.
        with tempfile.TemporaryDirectory() as profile:
            rendered = subprocess.run(
                ["google-chrome", "--headless", "--disable-gpu", "--user-data-dir=" + profile,
                 "--virtual-time-budget=14000", "--dump-dom", url],
                capture_output=True, timeout=40, check=True)
        parser = TableRows()
        parser.feed(rendered.stdout.decode("utf-8"))
    headers = [r for r in parser.rows if any("date" in c.lower() or "time" in c.lower() for c in r)]
    matches = [r for r in parser.rows if "APRTEC" in r and any(DAY in c for c in r)]
    return dict(requested_adjusted=adjusted, result_type=result_type, controls=parser.controls,
                headers=headers[:3], matching_rows=len(matches), sample=matches[:1],
                verified_raw=False)


def fred():
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?" + urlencode(dict(id="NASDAQOMXSGI",cosd="2026-12-07",coed="2026-12-08"))
    reader = csv.DictReader(io.StringIO(get(url)))
    if reader.fieldnames not in (["DATE", "NASDAQOMXSGI"], ["observation_date", "NASDAQOMXSGI"]):
        raise ValueError("Unexpected FRED schema")
    return {r[reader.fieldnames[0]]:r["NASDAQOMXSGI"] for r in reader}


if __name__ == "__main__":
    for label, func in (("fred",fred),("adjusted",lambda:spotlight("True",0)),("raw",lambda:spotlight("False",0)),("trades",lambda:spotlight("False",1))):
        try:
            result = func()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result = dict(error=type(exc).__name__,http=getattr(exc,"code",None))
        print(label,json.dumps(result,ensure_ascii=True),flush=True)
