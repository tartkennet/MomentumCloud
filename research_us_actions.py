"""Read-only historical US corporate-action recovery, exact production Massive endpoints."""
import os,json
from pathlib import Path
from momentum2_data import Massive,DataBlocked
from momentum_core_data import atomic_json
ROOT=Path(os.environ['RUNNER_TEMP'])/'us-actions';ROOT.mkdir(exist_ok=True)
client=Massive(); start='2020-06-01'; through='2026-12-07';results={}
for kind,column in [('splits','execution_date'),('dividends','ex_dividend_date')]:
    try:
        rows=client.pages('/stocks/v1/'+kind,{column+'.gte':start,column+'.lte':through,'limit':5000,'sort':column+'.asc'})
        rows=list({r.get('id') or json.dumps(r,sort_keys=True):r for r in rows}.values())
        if not rows or any(not r.get('ticker') or not r.get(column) or not start<=r[column]<=through for r in rows):raise DataBlocked('INVALID_ACTION_ROWS')
        if kind=='splits' and any(not r.get('split_from') or not r.get('split_to') for r in rows):raise DataBlocked('INVALID_SPLIT_RATIO')
        atomic_json(ROOT/(kind+'.json'),dict(start=start,through=through,rows=rows))
        results[kind]={'status':'AVAILABLE_DATED_PROVIDER_ROWS','count':len(rows),'first':min(r[column] for r in rows),'last':max(r[column] for r in rows),'missing_pay_date':sum(not r.get('pay_date') for r in rows) if kind=='dividends' else None}
    except DataBlocked as e:results[kind]={'status':'DATA_BLOCKED','reason':str(e)}
    print('US_ACTIONS',kind,json.dumps(results[kind]),flush=True)
summary=dict(status='PARTIAL_ACTION_RECOVERY_NOT_FULL_PANEL',date_window=[start,through],results=results,api_calls=client.calls)
(ROOT/'manifest.json').write_text(json.dumps(summary,indent=2));Path('research-us-actions-aggregate.json').write_text(json.dumps(summary,indent=2));print('US_ACTIONS_AGGREGATE',json.dumps(summary),flush=True)
