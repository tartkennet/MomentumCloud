"""Read pre-existing Swedish quote files. Stdout contains only fixed labels and counts."""
import argparse
import csv
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import exchange_calendars


def coverage(directory, day):
    records = json.loads((directory / "reference.json").read_text())
    venues = defaultdict(set)
    for record in records:
        isin = record["isin"]
        if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
            raise ValueError("Invalid reference identifier")
        mic = record["mic"]
        venues[isin].add(mic if mic in {"XSTO", "SSME", "FNSE"} else "other")
    calendar = exchange_calendars.get_calendar("XSTO")
    dates = calendar.sessions_in_range(str(date.fromisoformat(day)-timedelta(days=550)), day)[-280:]
    sessions = {str(d.date()) for d in dates}
    if len(sessions) != 280 or day not in sessions:
        raise ValueError("Invalid session window")
    counts = defaultdict(Counter)
    for isin, locations in venues.items():
        venue = next(iter(locations)) if len(locations) == 1 else "multiple"
        path = directory / (isin + ".csv")
        status = "missing_file"
        if path.is_file():
            seen = set()
            status = "stale_or_missing_signal_date"
            with path.open() as source:
                for row in csv.DictReader(source):
                    stamp = row["date"][:10]
                    if stamp not in sessions:
                        continue
                    if stamp in seen:
                        status = "duplicate_session"
                        break
                    seen.add(stamp)
                    try:
                        o,h,l,c,v = (float(row[k]) for k in ("Open","High","Low","Close","Volume"))
                        valid = all(math.isfinite(x) for x in (o,h,l,c,v)) and 0 < l <= min(o,c) <= max(o,c) <= h and v >= 0
                    except (TypeError, ValueError, KeyError):
                        valid = False
                    if not valid:
                        status = "invalid_bar"
                        break
                else:
                    if day in seen:
                        status = "complete_candidate_window" if seen == sessions else "short_or_gapped_candidate_window"
        counts[venue][status] += 1
    return {"session":day, "reference_isins":len(venues), "candidate_coverage_by_mic":dict(counts)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("day", type=date.fromisoformat)
    args = parser.parse_args()
    try:
        print(json.dumps(coverage(args.directory, args.day.isoformat()), sort_keys=True))
    except Exception:
        parser.exit(1, "Input audit failed; no private details emitted.\n")
