"""Sandvik technical pilot. Download price CSV from Nasdaq; no data licence assumed for redistribution."""
import csv, json, statistics, sys
from datetime import date
from pathlib import Path
from decimal import Decimal as D, ROUND_CEILING
here = Path(__file__).resolve().parent
def run(path, fee_multiplier=1):
    rows = {}
    with open(path, encoding="utf-8-sig", newline="") as stream:
        assert stream.readline().strip() == "sep=;"
        for row in csv.DictReader(stream, delimiter=';'):
            day = date.fromisoformat(row['Date'])
            assert day not in rows
            if row['Opening price'] and row['Closing price'] and row['Total volume']:
                rows[day]=(D(row['Opening price']),D(row['Closing price']),int(row['Total volume'].replace(',','')))
    inputs=json.loads((here/'inputs.json').read_text())
    output=[]
    for p in inputs['periods']:
        signal,entry,end,pub=(date.fromisoformat(p[k]) for k in ('signal','entry','end','published'))
        assert 0 < (signal-pub).days <= 540
        assert entry == min(d for d in rows if d>signal)
        ws=[rows[d] for d in sorted(rows) if d<=signal][-20:]
        assert len(ws)==20 and all(c>0 and v>0 for _,c,v in ws)
        rev,ebit,profit,ocf,capex,cash,equity,short,long=p['current']
        prevrev,prevebit,prevcash,prevequity,prevshort,prevlong=p['previous']
        cap=rows[signal][1]*inputs['sharesIssued']
        roic=D('.79')*ebit/(D(equity+short+long-cash+prevequity+prevshort+prevlong-prevcash)/2)
        fcf=D(ocf-capex)*1000000/cap
        adv=statistics.mean(c*v for _,c,v in ws)
        criteria={'Omsättningen ska öka':rev>prevrev,'Rörelseresultatet ska öka':ebit>prevebit>0,'Nettovinsten ska vara positiv':profit>0,
                  'Fritt kassaflöde ska vara positivt':fcf>0,'ROIC minst 10 %':roic>=D('.1'),'Skuld/eget kapital högst 1,5':D(short+long)/equity<=D('1.5'),
                  'Börsvärde minst 10 mdkr':cap>=10000000000,'Kurs minst 50 kr':rows[signal][1]>=50,'20 dagars snittomsättning minst 50 mkr':adv>=50000000}
        fails=[label for label,flag in criteria.items() if not flag]
        start,budget=D('25000'),D('2500')
        rate,slip,minfee=D('.0025')*fee_multiplier,D('.0005')*fee_multiplier,D('1')*fee_multiplier
        fee=lambda x:max(minfee,x*rate).quantize(D('.01'),rounding=ROUND_CEILING)
        # Separate Q3 slices. Next session close, not open, matches the benchmark's timestamps.
        buy,sell=rows[entry][1]*(1+slip),rows[end][1]*(1-slip)
        n=0 if fails else int(budget//buy)
        while n and n*buy+fee(n*buy)>budget:n-=1
        bought=n*buy
        assert not n or bought+fee(bought)<=budget
        unspent=start-bought-(fee(bought) if n else 0)
        sold=n*sell
        final=unspent+sold-(fee(sold) if n else 0)
        peak=start
        dd=D(0)
        for day in sorted(d for d in rows if entry<=d<=end):
            nav=final if day==end else unspent+n*rows[day][1]
            peak=max(nav,peak)
            dd=min(dd,nav/peak-1)
        ix=D(str(p['indexEnd']))/D(str(p['indexStart']))-1
        r=final/start-1
        def pct(k):return float(round(k*100,4))
        output.append(dict(year=p['year'],signal=p['signal'],start=p['entry'],end=p['end'],report=p['published'],roic=pct(roic),
          salesGrowth=pct(D(rev)/prevrev-1),ebitGrowth=pct(D(ebit)/prevebit-1),fcfYield=pct(fcf),failed=fails,shares=n,
          pilotReturn=pct(r),indexReturn=pct(ix),difference=pct(r-ix),drawdown=pct(dd),capital=float(round(final,2))))
    return output
if __name__=='__main__':
    a,b=run(sys.argv[1]),run(sys.argv[1],2)
    for x,y in zip(a,b):
        x['doubleCostsReturn']=y['pilotReturn']
        assert x['pilotReturn']>=y['pilotReturn']
    assert [len(x['failed']) for x in a]==[0,2,1]
    print(json.dumps(a,ensure_ascii=False,indent=2))
