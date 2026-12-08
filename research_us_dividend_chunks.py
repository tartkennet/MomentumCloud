"""Bounded yearly US dividend recovery. Logs contain counts only."""
import os,json,sys
from pathlib import Path
from momentum2_data import Massive,DataBlocked
from momentum_core_data import atomic_json
year=int(sys.argv[1]);start=f"{year}-01-01" if year!=2020 else "2020-06-01";end=f"{year}-12-31" if year!=2026 else "2026-12-07"
root=Path(os.environ["RUNNER_TEMP"])/"us-dividends";root.mkdir(exist_ok=True)
client=Massive()
try:
 rows=client.pages("/stocks/v1/dividends",{"ex_dividend_date.gte":start,"ex_dividend_date.lte":end,"limit":5000,"sort":"ex_dividend_date.asc"})
 rows=list({r.get("id") or json.dumps(r,sort_keys=True):r for r in rows}.values())
 if not rows or any(not r.get("ticker") or not r.get("ex_dividend_date") or not start<=r["ex_dividend_date"]<=end for r in rows):raise DataBlocked("INVALID_ACTION_ROWS")
 atomic_json(root/"dividends.json",dict(start=start,through=end,rows=rows))
 summary=dict(status="AVAILABLE_DATED_PROVIDER_ROWS",count=len(rows),first=min(r["ex_dividend_date"] for r in rows),last=max(r["ex_dividend_date"] for r in rows),missing_pay_date=sum(not r.get("pay_date") for r in rows))
except Exception as e:summary=dict(status="DATA_BLOCKED",reason=str(e) if isinstance(e,DataBlocked) else type(e).__name__)
summary.update(year=year,from_date=start,to_date=end,api_calls=client.calls)
(root/"manifest.json").write_text(json.dumps(summary));Path("research-us-dividend-aggregate.json").write_text(json.dumps(summary));print("US_DIVIDEND_CHUNK",json.dumps(summary),flush=True)
