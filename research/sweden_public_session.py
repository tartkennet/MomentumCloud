"""Read the public Nasdaq/FRED daily index CSV and Nasdaq's dated trade-file links."""
import argparse
import csv
import io
import json
import math
from datetime import date, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

INDEX = "https://fred.stlouisfed.org/graph/fredgraph.csv"
TRADES = "https://tradereports.nasdaq.com/shares/trade-reports/post-trade"


class TradeLinks(HTMLParser):
    def __init__(self, day):
        super().__init__()
        self.day = day
        self.links = set()

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href")
        if tag == "a" and href:
            url = urlparse(urljoin(TRADES, href))
            if url.scheme == "https" and url.hostname == "tradereports.nasdaq.com" and self.day in url.path and "posttrade" in url.path.lower():
                self.links.add(url.geturl())


def index_row(day):
    response = requests.get(INDEX, params={"id":"NASDAQOMXSGI","cosd":day-timedelta(days=7),"coed":day}, timeout=20)
    response.raise_for_status()
    reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))
    if reader.fieldnames not in (["DATE","NASDAQOMXSGI"],["observation_date","NASDAQOMXSGI"]):
        raise ValueError("Unexpected CSV schema")
    rows = [r for r in reader if r[reader.fieldnames[0]] == day.isoformat()]
    if not rows or (len(rows) == 1 and rows[0]["NASDAQOMXSGI"] in ("",".")):
        return {"status":"DATED_VALUE_ABSENT"}
    if len(rows) != 1:
        raise ValueError("Duplicate date")
    value = float(rows[0]["NASDAQOMXSGI"])
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Invalid index level")
    return {"status":"DATED_DAILY_VALUE","value":value}


def trade_links(day):
    response = requests.get(TRADES,timeout=20)
    response.raise_for_status()
    links = TradeLinks(day.isoformat())
    links.feed(response.text)
    return {"dated_links_in_html":len(links.links)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=date.fromisoformat)
    day = parser.parse_args().session
    result = {"session":day.isoformat()}
    for name, probe in (("fred",index_row),("nasdaq_trade_file_directory",trade_links)):
        try:
            result[name] = probe(day)
        except (requests.RequestException, ValueError) as exc:
            result[name] = {"status":type(exc).__name__}
    print(json.dumps(result, allow_nan=False))
