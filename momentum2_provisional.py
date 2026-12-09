"""Read-only, two-source closing valuation. Never a bookable fill or finalized ledger mark."""
from datetime import datetime, timedelta, timezone
import math,copy
from momentum2_data import DataBlocked,fx_rates
from momentum2_portfolio import value,apply_events,dated_fx
from momentum2_strategy import finite,INITIAL_SEK

def matched_regular_close(ticker, quote, yahoo_price, yahoo_day, day, closed, now):
    if yahoo_day!=day or not finite(yahoo_price) or yahoo_price<=0:raise DataBlocked('SECOND_SOURCE_DATE_OR_PRICE_MISSING')
    try: stamp=datetime.fromtimestamp(quote['t'],timezone.utc);price=quote['c']
    except (ValueError,TypeError,KeyError,OverflowError,OSError):raise DataBlocked('FINNHUB_CLOSE_TIMESTAMP_INVALID')
    if not closed-timedelta(minutes=15)<=stamp<=closed or now<closed+timedelta(minutes=20):raise DataBlocked('FINNHUB_NOT_REGULAR_SESSION_CLOSE')
    if not finite(price) or price<=0 or not math.isclose(price,yahoo_price,abs_tol=.01,rel_tol=.0001):raise DataBlocked('TWO_SOURCE_CLOSE_MISMATCH')
    return dict(ticker=ticker,price=price,as_of=stamp.isoformat(),price_as_of=day,observed_at=now.isoformat(),source='Finnhub regular-session last price + Yahoo dated daily close',provisional=True)

def source_quotes(market,holdings,day,closed,now):
    import yfinance as yf
    import pandas as pd
    symbols={t:t.replace('.','-') for t in holdings};end=(datetime.fromisoformat(day)+timedelta(days=1)).date().isoformat()
    if len(set(symbols.values()))!=len(symbols):raise DataBlocked('AMBIGUOUS_YAHOO_SYMBOL_MAPPING')
    try:frame=yf.download(list(symbols.values()),start=day,end=end,auto_adjust=False,actions=False,group_by='ticker',threads=4,progress=False,timeout=12)
    except Exception:raise DataBlocked('YAHOO_DAILY_SOURCE_UNAVAILABLE') from None
    quotes={};errors={}
    for t,s in symbols.items():
        try:
            try:
                f=frame[s] if isinstance(frame.columns,pd.MultiIndex) else frame
                f=f.dropna(subset=['Close'])
                if f.empty or f.index[-1].strftime('%Y-%m-%d')!=day:raise ValueError('missing batch row')
            except (KeyError,IndexError,ValueError,TypeError):
                # Recover an individual missing row without re-fetching the complete batch.
                try:f=yf.Ticker(s).history(start=day,end=end,auto_adjust=False,actions=False,timeout=12).dropna(subset=['Close'])
                except Exception:raise DataBlocked('YAHOO_INDIVIDUAL_DAILY_SOURCE_UNAVAILABLE') from None
            latest=f.iloc[-1];stamp=f.index[-1].strftime('%Y-%m-%d')
            q=market.client.finnhub.get('/quote',{'symbol':t})
            quotes[t]=matched_regular_close(t,q,float(latest['Close']),stamp,day,closed,now)
        except (KeyError,IndexError,ValueError,TypeError,DataBlocked) as e:errors[t]=str(e) if isinstance(e,DataBlocked) else 'YAHOO_DAILY_ROW_UNAVAILABLE'
    return quotes,errors

def provisional_close(market,state,cache,now):
    day=market.cal['expected_close'];closed=datetime.fromisoformat(market.cal['expected_close_at']);holdings=sorted({t for a in state['accounts'].values() for t in a['holdings']})
    result=dict(status='PROVISIONAL_CLOSE_BLOCKED',price_as_of=day,observed_at=now.isoformat(),expected=len(holdings),covered=0,accounts={},errors={},provisional=True,booked=False)
    if now<closed+timedelta(minutes=20):return dict(result,reason='AWAITING_REGULAR_CLOSE_PLUS_20_MIN')
    try:
        rates=fx_rates(cache,now);fx=dated_fx(rates,day)
        if fx['date']!=day:raise DataBlocked('PROVISIONAL_FX_DATE_MISMATCH')
        candidate=copy.deepcopy(state)
        # Do not publish a split-adjusted valuation based on old quantities. Apply
        # known dated corporate actions on a disposable copy, never the journal.
        if any((a.get('processed_through') or '')<day for a in candidate['accounts'].values()):
            market.days=[day];market.day=day;market.now=closed
            market.actions('splits','execution_date');market.actions('dividends','ex_dividend_date')
            for a in candidate['accounts'].values():apply_events(a,market,fx,closed)
        quotes,errors=source_quotes(market,holdings,day,closed,now)
        result.update(covered=len(quotes),errors=errors,quotes=quotes,fx={k:v for k,v in fx.items() if k!='rates'})
        result['model_coverage']={}
        previous=market.cal['sessions'][-2];prices={t:q['price'] for t,q in quotes.items()}
        for model,a in candidate['accounts'].items():
            missing=sorted(set(a['holdings'])-set(quotes))
            result['model_coverage'][model]=dict(expected=len(a['holdings']),covered=len(a['holdings'])-len(missing),missing=missing)
            if missing or any(t['session']>day for t in a['trades']):continue
            v=value(a,prices,fx['usdsek']);prior=next((x['nav_sek'] for x in reversed(a['equity']) if x['date']==previous),None)
            result['accounts'][model]=dict(**v,daily_change_sek=v['nav_sek']-prior if prior else None,daily_return_pct=100*(v['nav_sek']/prior-1) if prior else None,total_return_pct=100*(v['nav_sek']/INITIAL_SEK-1))
        if len(result['accounts'])==len(candidate['accounts']):return dict(result,status='PROVISIONAL_CLOSE',reason='Two source agreement; authoritative grouped daily data not yet published')
        return dict(result,status='PROVISIONAL_CLOSE_PARTIAL' if result['accounts'] else 'PROVISIONAL_CLOSE_BLOCKED',reason='TWO_SOURCE_COVERAGE_INCOMPLETE')
    except DataBlocked as e:return dict(result,reason=str(e),accounts={})
    except (ValueError,TypeError,KeyError) as e:return dict(result,reason=type(e).__name__,accounts={})
