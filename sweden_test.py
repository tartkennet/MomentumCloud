"""Synthetic fixture only; never reads/writes a production journal."""
from datetime import timedelta,datetime
import math
import exchange_calendars as xcals
import momentum2_strategy as strategy
from sweden_engine import advance,ledger_audit
from sweden_clock import latest_completed_session
def main():
    ex=xcals.get_calendar("XSTO")
    assert latest_completed_session(datetime.fromisoformat("2026-12-12T10:35:00+00:00"),ex)=="2026-12-11"
    assert latest_completed_session(datetime.fromisoformat("2026-12-14T09:00:00+00:00"),ex)=="2026-12-11"
    assert latest_completed_session(datetime.fromisoformat("2026-12-14T18:00:00+00:00"),ex)=="2026-12-14"
    dates=[str(d.date()) for d in ex.sessions_in_range("2024-06-01","2026-02-05")]
    symbols=["TEST%02d"%i for i in range(15)]; bars={}
    for j,d in enumerate(dates):
        bars[d]={}
        for i,t in enumerate(symbols+["OMXSGI"]):
            p=float((10+i)*(1+.0005+i*.00012)**j*(1+.004*math.sin(j*.6+i))*10)
            bars[d][t]=[p*.999,p,500000,p*1.01,p*.99]
    keys=("dated_universe","raw_daily","profiles","corporate_actions","regime_series","fx")
    panel=dict(market="SE",currency="SEK",basis="PIT_VERIFIED_RAW",coverage={k:True for k in keys},
        sources={k:"SYNTHETIC TEST ONLY" for k in keys},regime_symbol="OMXSGI",bars=bars,splits=[],dividends=[],
        records=[dict(ticker=t,name=t,cik=str(i+1),active=True,primary_exchange="XSTO") for i,t in enumerate(symbols)])
    before=strategy.fingerprint();state=None
    for d in ("2026-02-02","2026-02-03","2026-02-04"):
        now=ex.session_close(d).to_pydatetime()+timedelta(minutes=30)
        panel.update(price_as_of=d,usdsek=10.,fx_date=d,
            profiles={t:dict(sector="SECTOR_"+str(i%5),market_cap=1e10,market_cap_basis="SYNTHETIC",shares_as_of=d,price_as_of=d,known_as_of=d) for i,t in enumerate(symbols)})
        state,r=advance(state,panel,now,"2026-02-02",ex)
        assert ledger_audit(state)["status"]=="PASS"
    assert all(a["trades"] and len(a["holdings"])<=10 for a in state["accounts"].values())
    panel["coverage"]["profiles"]=False
    try:advance(state,panel,now,"2026-02-02",ex)
    except ValueError:pass
    else:raise AssertionError("incomplete input accepted")
    assert before==strategy.fingerprint()
    print("SWEDEN_ENGINE_SYNTHETIC_PASS")
if __name__=="__main__":main()
