"""Read-only audit of one frozen Swedish observation. Detailed output stays local."""
import csv
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_momentum_inputs import transfer

FILES = {
    "quotes": ("sweden_quotes_2026-12-08_48179831920.sealed", "e048ad1e39b3cadcc3378c91c6cc4fdc0179b74a365aacb35b98f497a26a89c0"),
    "journal": ("sweden_journal_48179831920_1.sealed", "8e1f613362b1aaef38538d2346f594fee9ae9949a892eb60a4d920877ad7e9a8"),
}


def audit(root):
    for directory, (filename, digest) in FILES.items():
        archive = root / filename
        if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise ValueError("Source archive digest mismatch")
        transfer("unseal", root / directory, archive)
    quote_dir = root / "quotes"
    state = json.loads((root / "journal" / "state.json").read_text())
    observation = state["runs"][-1]["observation"]
    day = observation["expected_price_as_of"]
    counts = Counter()
    records = json.loads((quote_dir / "reference.json").read_text())
    rows = []
    for isin in sorted({r["isin"] for r in records}):
        path = quote_dir / (isin + ".csv")
        history = []
        if path.exists():
            with path.open() as handle:
                history = list(csv.DictReader(handle))
        status = "missing"
        if history:
            status = "same_day" if history[-1]["date"][:10] == day else "stale"
        counts[status] += 1
        rows.append({"isin": isin, "source_rows": len(history), "quote_status": status,
                     "first": history[0]["date"] if history else None,
                     "last": history[-1]["date"] if history else None})
    (root / "instrument-coverage.json").write_text(json.dumps(rows))
    from exchange_calendars import get_calendar
    from datetime import date, timedelta
    sessions = get_calendar("XSTO").sessions_in_range(str(date.fromisoformat(day)-timedelta(days=550)),day)[-280:]
    levels = observation.get("benchmark_levels", {})
    missing = [str(d.date()) for d in sessions if not levels.get(str(d.date()))]
    return dict(date=day, raw_candidate_files=dict(counts), screening=observation["screening"],
                regulatory=observation["sources"].get("Nasdaq_regulatory"), fx=observation["sources"].get("ECB_USDSEK"),
                benchmark_missing_sessions=missing, benchmark_source=observation["sources"].get("OMXSGI"))


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1])), sort_keys=True))
