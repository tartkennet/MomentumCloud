"""Replay independently certified, date-named panels, without writing a journal.

Usage: python research/replay_sweden.py PANEL_DIRECTORY START_DATE END_DATE
The directory is private. Any missing input or unhandled event stops the run.
The caller must independently certify daily inputs and the applicable fee schedule.
"""
import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

import exchange_calendars

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sweden_engine import advance, ledger_audit


def replay(directory, start, end):
    calendar = exchange_calendars.get_calendar("XSTO")
    dates = calendar.sessions_in_range(start, end)
    if dates.empty or str(dates[0].date()) != start or str(dates[-1].date()) != end:
        raise ValueError("Start and end must be trading sessions")
    state = None
    for session in dates:
        day = str(session.date())
        panel = json.loads((directory / (day + ".json")).read_text())
        # The production adapter only books ordinary cash dividends and plain splits.
        # Require the independent event audit to explicitly account for exits and special terms.
        if panel.get("exit_and_special_action_audit", {}).get("status") != "VERIFIED_NONE_AFFECTING_HELD_OR_PENDING":
            raise ValueError(f"{day}: settlement audit missing or unsupported event")
        if panel.get("avanza_mini_fee_audit", {}).get("status") != "VERIFIED_FOR_SESSION":
            raise ValueError(f"{day}: dated brokerage schedule missing")
        close = calendar.session_close(day).to_pydatetime() + timedelta(minutes=30)
        state, report = advance(state, panel, close, start, calendar)
        if not report:
            raise ValueError(f"{day}: session did not advance")
        repeated, duplicate = advance(state, panel, close, start, calendar)
        if repeated != state or duplicate is not None:
            raise ValueError(f"{day}: duplicate changed the replay")
    return dict(first=start, last=end, sessions=len(dates), ledger=ledger_audit(state),
                execution="historical paper simulation at verified opens", accounts=report["accounts"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("start")
    parser.add_argument("end")
    args = parser.parse_args()
    print(json.dumps(replay(args.directory, args.start, args.end), allow_nan=False))
