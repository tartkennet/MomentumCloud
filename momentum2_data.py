"""Incremental, entitled data access. Provider failures never become empty signals."""
from __future__ import annotations

import gzip
import json
import math
import os
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import xml.etree.ElementTree as ET

import exchange_calendars as xcals
import pandas as pd
import requests

from momentum_core_data import atomic_json, read_json
from momentum2_strategy import EXCHANGES, NY, RULES, finite


class DataBlocked(RuntimeError):
    pass


def calendar(now):
    exchange = xcals.get_calendar("XNYS")
    today = now.astimezone(NY).date()
    days = exchange.sessions_in_range(today-timedelta(days=550), today+timedelta(days=40))
    completed = [d for d in days if exchange.session_close(d)+pd.Timedelta(minutes=15) <= pd.Timestamp(now)]
    day = completed[-1]
    session = next((d for d in days if d.date()==today), None)
    next_day = next(d for d in days if exchange.session_close(d)>pd.Timestamp(now))
    opened = exchange.session_open(session).to_pydatetime() if session is not None else None
    closed = exchange.session_close(session).to_pydatetime() if session is not None else None
    return dict(exchange="XNYS", expected_close=day.date().isoformat(),
                expected_close_at=exchange.session_close(day).isoformat(),
                next_close_available=(datetime.combine(next_day.date()+timedelta(days=1),
                    datetime.min.time(),NY)+timedelta(minutes=5)).isoformat(),
                expected_close_available=(datetime.combine(day.date()+timedelta(days=1),
                    datetime.min.time(),NY)+timedelta(minutes=5)).isoformat(),
                sessions=[d.date().isoformat() for d in days if d <= day],
                trading_days=[d.date().isoformat() for d in days],
                current_session=today.isoformat() if session is not None else None,
                regular_open=opened.isoformat() if opened else None,
                regular_close=closed.isoformat() if closed else None,
                trading=bool(opened and opened+timedelta(minutes=5) <= now < closed-timedelta(minutes=5)),
                next_open=exchange.session_open(next_day).isoformat(),
                next_close=exchange.session_close(next_day).isoformat())


class Massive:
    """Five requests/minute on the existing free entitlement, Retry-After aware."""
    name = "Massive"
    def __init__(self):
        self.key = os.getenv("POLYGON_API_KEY")
        self.last = 0.
        self.session = requests.Session()
        self.calls = 0

    def get(self, path, params=None):
        if not self.key:
            raise DataBlocked("MASSIVE_NOT_CONFIGURED")
        for attempt in range(3):
            time.sleep(max(0., 12.2-(time.monotonic()-self.last)))
            self.last = time.monotonic()
            self.calls += 1
            try:
                response = self.session.get("https://api.polygon.io"+path,
                    params=dict(params or {}, apiKey=self.key), timeout=(5, 25))
            except requests.RequestException:
                if attempt < 2:
                    continue
                raise DataBlocked("MASSIVE_NETWORK_UNAVAILABLE") from None
            if response.status_code in (429, 502, 503, 504) and attempt < 2:
                retry = response.headers.get("Retry-After", "60" if response.status_code==429 else "3")
                time.sleep(min(120., float(retry) if retry.isdigit() else 60.))
                continue
            if response.status_code != 200:
                raise DataBlocked("MASSIVE_HTTP_"+str(response.status_code))
            try:
                body = response.json()
            except ValueError:
                raise DataBlocked("MASSIVE_INVALID_JSON") from None
            if not isinstance(body, dict):
                raise DataBlocked("MASSIVE_INVALID_RESPONSE")
            return body
        raise DataBlocked("MASSIVE_RETRY_EXHAUSTED")

    def pages(self, path, params):
        result, seen = [], set()
        while True:
            body = self.get(path, params)
            result.extend(body.get("results") or [])
            nxt = body.get("next_url")
            if not nxt:
                return result
            parsed = urlparse(nxt)
            if parsed.hostname not in ("api.polygon.io", "api.massive.com") or parsed.path != path:
                raise DataBlocked("UNTRUSTED_PAGINATION")
            params = {k:v[-1] for k,v in parse_qs(parsed.query).items() if k.lower()!="apikey"}
            signature = json.dumps(params, sort_keys=True)
            if signature in seen:
                raise DataBlocked("REPEATED_PAGINATION")
            seen.add(signature)


class Market:
    def __init__(self, root, now, budget_seconds=2100):
        self.root, self.now = Path(root), now
        self.client = Massive()
        self.deadline = time.monotonic()+budget_seconds
        self.status = []
        self.cal = calendar(now)
        self.day = self.cal["expected_close"]
        self.bars_by_day = {}
        self.splits, self.dividends = [], []
        self.missing_profiles = []
        from momentum2_profiles import Finnhub,load_bulk
        self.client.finnhub=Finnhub()
        self.bulk=load_bulk(now)
        if self.bulk:
            self.status.append(dict(source="SEC public bulk",status="LIVE_METADATA_ONLY",as_of=self.bulk["observed_at"],share_facts=len(self.bulk["shares"])))

    def budget(self):
        if time.monotonic()+35 > self.deadline:
            raise DataBlocked("INCREMENTAL_COLLECTION_BUDGET")

    def raw(self, day):
        path = self.root/"raw-v1"/(day+".json.gz")
        if path.exists():
            body = read_json(path)
            if body.get("basis")!="RAW" or body.get("date")!=day:
                raise DataBlocked("INVALID_RAW_CACHE")
            return body["bars"]
        self.budget()
        body = self.client.get("/v2/aggs/grouped/locale/us/market/stocks/"+day,
                               {"adjusted":"false", "include_otc":"false"})
        rows = {r["T"]:[r.get("o"),r.get("c"),r.get("v"),r.get("h"),r.get("l")] for r in body.get("results",[]) if r.get("T")}
        if len(rows)<1000 or "SPY" not in rows:
            raise DataBlocked("INCOMPLETE_GROUPED_SESSION")
        atomic_json(path, dict(version=1, basis="RAW", date=day, bars=rows))
        return rows

    def load(self):
        # The free plan never supplies the current NY date, including its evening.
        if self.day >= self.now.astimezone(NY).date().isoformat():
            available = [d for d in self.cal["sessions"] if d<self.now.astimezone(NY).date().isoformat()]
            self.day = available[-1]
            self.status.append(dict(source="Massive", status="EOD_DELAYED_UNTIL_MIDNIGHT_ET",
                                    expected=self.cal["expected_close"], available=self.day))
        self.days = [d for d in self.cal["sessions"] if d<=self.day][-280:]
        # Populate newest first, then reuse the existing full-market raw archive.
        for day in reversed(self.days):
            self.bars_by_day[day] = self.raw(day)
        p = self.root/"universe-v1"/(self.day+".json.gz")
        if p.exists():
            data = read_json(p)
            if data.get("date")!=self.day or data.get("basis")!="PIT_REFERENCE_V1":
                raise DataBlocked("UNIVERSE_CACHE_IDENTITY")
            self.records = data["records"]
        else:
            self.budget()
            self.records = self.client.pages("/v3/reference/tickers",
                dict(market="stocks", type="CS", active="true", date=self.day, limit=1000, sort="ticker", order="asc"))
            if len(self.records)<1000:
                raise DataBlocked("INCOMPLETE_US_UNIVERSE")
            atomic_json(p, dict(date=self.day, basis="PIT_REFERENCE_V1", records=self.records))
        self.records = [r for r in self.records if r.get("type")=="CS" and r.get("primary_exchange") in EXCHANGES]
        self.actions("splits", "execution_date")
        self.actions("dividends", "ex_dividend_date")
        self.status.append(dict(source="Massive", status="VERIFIED_COMPLETED_SESSIONS", as_of=self.day,
                                total_reference=len(self.records), requests=self.client.calls))
        return self

    def actions(self, kind, column):
        directory = self.root/"momentum2-actions"
        path = directory/(kind+".json")
        old = read_json(path) if path.exists() else None
        start = self.days[0]
        through=max(self.day,self.now.astimezone(NY).date().isoformat())
        if old and old["start"]<=start and old["through"]>=through:
            rows = old["rows"]
        else:
            self.budget()
            begin = old["through"] if old and old["start"]<=start else start
            params = {column+(".gt" if old and old["start"]<=start else ".gte"):begin,
                      column+".lte":through, "limit":5000, "sort":column+".asc"}
            added = self.client.pages("/stocks/v1/"+kind, params)
            rows = (old["rows"] if old and old["start"]<=start else [])+added
            rows = list({r.get("id") or json.dumps(r,sort_keys=True):r for r in rows}.values())
            atomic_json(path, dict(start=min(start, old["start"]) if old else start, through=through, rows=rows))
        setattr(self, kind, rows)

    def history(self, ticker):
        from backtest_momentum_v3 import STOCK_CORPORATE_ACTIONS
        lineage=[]
        current,cutoff=ticker,self.day
        seen={ticker}
        while True:
            matches=[(old,e) for old,e in STOCK_CORPORATE_ACTIONS.items() if e.get("reason")=="TICKER_CHANGE"
                     and e.get("shares_per_share")==1 and e.get("successor_ticker")==current and e["effective_date"]<=cutoff]
            if not matches:break
            if len(matches)!=1 or matches[0][0] in seen:
                raise DataBlocked("AMBIGUOUS_TICKER_LINEAGE")
            old,event=matches[0]
            lineage.append((event["effective_date"],old))
            seen.add(old)
            current,cutoff=old,event["effective_date"]
        result = []
        for day in self.days:
            symbol=ticker
            for effective,old in lineage:
                if day<effective:symbol=old
            bar = self.bars_by_day[day].get(symbol)
            if bar and all(finite(bar[i]) and bar[i]>0 for i in (0,1)) and finite(bar[2]) and bar[2]>=0:
                result.append(dict(date=day, open=bar[0], close=bar[1], volume=bar[2],
                                   high=bar[3] if len(bar)>3 else None, low=bar[4] if len(bar)>4 else None))
            elif result:
                # Missing internal observations must not be interpreted as adjacent sessions.
                return []
        return result

    def profile(self, record):
        ticker = record["ticker"]
        path = self.root/"momentum2-profiles"/self.day/(ticker+".json")
        cached=read_json(path) if path.exists() else None
        same_issuer=lambda p:p.get("ticker")==ticker and str(p.get("cik","")).zfill(10)==str(record.get("cik","")).zfill(10) and p.get("type")=="CS"
        if cached and same_issuer(cached):
            result=cached
        else:
            # Shares outstanding can be reused for at most seven calendar days,
            # with a newly dated close and an explicit estimate label.
            prior = sorted((self.root/"momentum2-profiles").glob("*/"+ticker+".json"))
            old = read_json(prior[-1]) if prior else None
            if old and not same_issuer(old):
                old=None
            if old and not 0<=(datetime.fromisoformat(self.day)-datetime.fromisoformat(old.get("shares_as_of",old["price_as_of"]))).days<=7:
                old = None
            if old and 0<=(datetime.fromisoformat(self.day)-datetime.fromisoformat(old.get("shares_as_of",old["price_as_of"]))).days<=7:
                result = dict(old)
                shares = result.get("weighted_shares_outstanding")
                if not finite(shares) or shares<=0:
                    old = None
                else:
                    factor=math.prod(s["split_to"]/s["split_from"] for s in self.splits
                                     if s["ticker"]==ticker and old["shares_as_of"]<s["execution_date"]<=self.day)
                    result["market_cap"] = shares*factor*self.bars_by_day[self.day][ticker][1]
                    result.update(price_as_of=self.day,market_cap_basis="DATED_CLOSE_X_RECENT_REPORTED_SHARES_AND_EFFECTIVE_SPLITS",
                                  effective_split_factor=factor)
            if not old:
                from momentum2_profiles import sec_profile
                result=sec_profile(record,self,self.bulk)
                if result is None and os.getenv("FINNHUB_API_KEY"):
                    self.budget()
                    try:result=self.client.finnhub.profile(record,self,self.bulk)
                    except DataBlocked as error:
                        if str(error).startswith("FINNHUB_AUTH") or str(error) in ("FINNHUB_HTTP_401","FINNHUB_HTTP_403"):
                            self.status.append(dict(source="Finnhub profiles",status=str(error)))
                        result=None
            if result is None:
                self.budget()
                body = self.client.get("/v3/reference/tickers/"+ticker, {"date":self.day})
                profile = body.get("results") or {}
                if (profile.get("ticker")!=ticker or profile.get("type")!="CS"
                        or str(profile.get("cik","")).zfill(10)!=str(record.get("cik","")).zfill(10)):
                    raise DataBlocked("PROFILE_IDENTITY_MISMATCH")
                result = {k:profile.get(k) for k in ("ticker","cik","market_cap","weighted_shares_outstanding",
                         "sic_code","sic_description","description","primary_exchange","type","name")}
                result.update(price_as_of=self.day, observed_at=datetime.now(timezone.utc).isoformat(),
                              market_cap_basis="PROVIDER_DATED_REFERENCE", shares_as_of=self.day)
            atomic_json(path, result)
        if result["price_as_of"]!=self.day:
            raise DataBlocked("PROFILE_DATE_MISMATCH")
        from best_v2_sources import classify
        try:
            result["sector"] = classify(dict(result),require_description=not result.get("live_only",False))["sector"]
        except (ValueError, TypeError, RuntimeError):
            result["sector"] = result.get("sector") or "Unclassified"
        return result


def fx_rates(root, now):
    root = Path(root)
    errors = []
    try:
        r = requests.get("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml", timeout=(5,20))
        r.raise_for_status()
        parsed = ET.fromstring(r.content)
        rates = {}
        for node in parsed.iter():
            if "time" not in node.attrib:
                continue
            quotes = {x.attrib.get("currency"):float(x.attrib["rate"]) for x in node if "rate" in x.attrib}
            if quotes.get("USD") and quotes.get("SEK"):
                rates[node.attrib["time"]] = quotes["SEK"]/quotes["USD"]
        if not rates:
            raise ValueError("EMPTY_ECB_FIX")
        source = "ECB"
    except (requests.RequestException, ValueError, ET.ParseError):
        errors.append("ECB_TRANSPORT_UNAVAILABLE")
        try:
            r = requests.get("https://api.frankfurter.dev/v1/"+(now.date()-timedelta(days=90)).isoformat()+
                             ".."+now.date().isoformat(), params={"base":"USD","symbols":"SEK"}, timeout=(5,20))
            r.raise_for_status()
            rates = {day:row["SEK"] for day,row in r.json()["rates"].items()}
            source = "FRANKFURTER_ECB_RELAY"
        except (requests.RequestException, ValueError, KeyError):
            raise DataBlocked("FX_PROVIDERS_UNAVAILABLE") from None
    usable = [d for d,v in rates.items() if d<=now.date().isoformat() and finite(v) and v>0]
    if not usable:
        raise DataBlocked("INVALID_FX_OBSERVATIONS")
    day = max(usable)
    if (now.date()-datetime.fromisoformat(day).date()).days>5:
        raise DataBlocked("STALE_FX_FIX")
    result = dict(date=day, usdsek=rates[day], observed_at=now.isoformat(), source=source,
                  execution_rate=False, rates={d:rates[d] for d in usable}, transport_warnings=errors)
    atomic_json(root/"momentum2-fx.json", result)
    return result


def validate_quote(quote, now, committed, market, valuation=False):
    timestamp = datetime.fromisoformat(quote["as_of"])
    if timestamp.tzinfo is None or timestamp>now or timestamp<=datetime.fromisoformat(committed):
        raise DataBlocked("QUOTE_PRECEDES_DECISION_OR_IS_FUTURE")
    if timestamp.astimezone(NY).date()!=now.astimezone(NY).date():
        raise DataBlocked("QUOTE_WRONG_SESSION")
    if (not valuation and not market["trading"]) or not (datetime.fromisoformat(market["regular_open"]) < timestamp < datetime.fromisoformat(market["regular_close"])):
        raise DataBlocked("QUOTE_OUTSIDE_EXCHANGE_SESSION")
    age = (now-timestamp).total_seconds()
    if age>RULES["quote_max_age_seconds"]:
        raise DataBlocked("STALE_EXECUTION_QUOTE")
    if not finite(quote["price"]) or quote["price"]<=0:
        raise DataBlocked("INVALID_EXECUTION_PRICE")
    return dict(quote, observed_at=now.isoformat(), delay_seconds=age, provisional=True)


def execution_quote(client, ticker, now, committed, market, valuation=False):
    entered=time.monotonic()
    def observed(quote):
        received_at=now+timedelta(seconds=max(0.,time.monotonic()-entered))
        return validate_quote(quote,received_at,committed,calendar(received_at),valuation=valuation)
    failures=[]
    if os.getenv("FINNHUB_API_KEY"):
        from momentum2_profiles import Finnhub
        source=getattr(client,"finnhub",None)
        if source is None:
            source=Finnhub();client.finnhub=source
        cached=source.quote_cache.get(ticker)
        if cached and (now-datetime.fromisoformat(cached["as_of"])).total_seconds()<=60:
            try:return observed(cached)
            except DataBlocked:pass
        try:
            data=source.get("/quote",{"symbol":ticker})
            quote=dict(ticker=ticker,price=data["c"],as_of=datetime.fromtimestamp(data["t"],timezone.utc).isoformat(),
                source="Finnhub quote",mode="OBSERVED_LAST_PRICE_PAPER_ASSUMPTION")
            result=observed(quote)
            source.quote_cache[ticker]=quote
            return result
        except (DataBlocked,KeyError,ValueError,TypeError) as error:
            failures.append(str(error) if isinstance(error,DataBlocked) else "FINNHUB_INVALID_QUOTE")
    else:
        failures.append("FINNHUB_NOT_CONFIGURED")
    start = datetime.fromisoformat(market["regular_open"])+timedelta(minutes=5)
    try:
        if getattr(client,"intraday_denied",False):
            raise DataBlocked("MASSIVE_HTTP_403")
        body = client.get("/v2/aggs/ticker/"+ticker+"/range/1/minute/"+
                          str(int(start.timestamp()*1000))+"/"+str(int(now.timestamp()*1000)),
                          {"adjusted":"false", "sort":"desc", "limit":3})
        if body.get("ticker")!=ticker or body.get("adjusted") is not False:
            raise DataBlocked("QUOTE_PROVIDER_IDENTITY")
        rows = [r for r in body.get("results",[]) if r.get("v",0)>0 and r.get("t",0)+60000<=now.timestamp()*1000]
        if not rows:
            raise DataBlocked("NO_COMPLETED_MINUTE")
        row = rows[0]
        result = dict(ticker=ticker, price=row["c"], as_of=datetime.fromtimestamp((row["t"]+60000)/1000,timezone.utc).isoformat(),
                      source="Massive completed unadjusted minute", mode="DELAYED_MINUTE_PAPER_ASSUMPTION")
        return observed(result)
    except DataBlocked as exc:
        failures.append(str(exc))
        if str(exc)=="MASSIVE_HTTP_403":
            client.intraday_denied=True
    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if key and secret:
        try:
            r = requests.get("https://data.alpaca.markets/v2/stocks/"+ticker+"/trades/latest",
                             params={"feed":"iex"},headers={"APCA-API-KEY-ID":key,"APCA-API-SECRET-KEY":secret},timeout=(5,15))
            r.raise_for_status()
            payload = r.json()
            if payload.get("symbol")!=ticker:
                raise DataBlocked("ALPACA_IDENTITY")
            trade = payload["trade"]
            stamp = pd.Timestamp(trade["t"]).to_pydatetime().isoformat()
            result = dict(ticker=ticker,price=trade["p"],as_of=stamp,source="Alpaca IEX",
                          mode="SINGLE_EXCHANGE_OBSERVED_PAPER_ASSUMPTION")
            return observed(result)
        except (requests.RequestException, ValueError, KeyError, DataBlocked):
            failures.append("ALPACA_QUOTE_UNAVAILABLE")
    else:
        failures.append("ALPACA_NOT_CONFIGURED")
    raise DataBlocked("EXECUTION_DATA_BLOCKED|"+"|".join(failures))


def benchmark_indexes(client, root, day):
    results = {}
    for symbol,label in (("I:SP500TR","S&P 500 Total Return"),("I:XNDX","Nasdaq 100 Total Return")):
        path = Path(root)/"momentum2-index"/(day+"-"+symbol.replace(":","")+".json")
        if path.exists():
            results[label] = read_json(path)
            continue
        try:
            body = client.get("/v2/aggs/ticker/"+symbol+"/range/1/day/"+day+"/"+day,{"adjusted":"true","limit":1})
            rows = body.get("results") or []
            if body.get("ticker")!=symbol or not rows or not finite(rows[0].get("c")):
                raise DataBlocked("TOTAL_RETURN_INDEX_NOT_AVAILABLE")
            result = dict(label=label,ticker=symbol,date=day,level=rows[0]["c"],verified=True,
                          status="VERIFIED",source="Massive total-return index")
            atomic_json(path,result)
        except DataBlocked as exc:
            result = dict(label=label,ticker=symbol,status="DATA_BLOCKED",reason=str(exc),verified=False)
        results[label] = result
    return results
