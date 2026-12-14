"""Select the most recent Stockholm regular session whose close is available."""
from datetime import timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Stockholm")

def latest_completed_session(now, exchange):
    today = now.astimezone(TZ).date()
    days = exchange.sessions_in_range(str(today-timedelta(days=30)),str(today))
    completed = [d for d in days if now >= exchange.session_close(d).to_pydatetime()+timedelta(minutes=20)]
    if not completed:
        raise ValueError("NO_COMPLETED_SWEDISH_SESSION")
    return str(completed[-1].date())
