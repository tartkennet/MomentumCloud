import unittest
from datetime import datetime,date,timezone,timedelta
from zoneinfo import ZoneInfo
from sweden_clock import latest_completed_session

class Day:
    def __init__(self, date): self._date=date
    def date(self): return self._date
class Calendar:
    def sessions_in_range(self,start,end):
        d=date.fromisoformat(start); final=date.fromisoformat(end); days=[]
        while d<=final:
            if d.weekday()<5 and d!=date(2026,12,25):days.append(Day(d))
            d+=timedelta(days=1)
        return days
    def session_close(self,day):
        class Close:
            def to_pydatetime(self):return datetime.combine(day.date(),datetime.strptime("17:30","%H:%M").time(),ZoneInfo("Europe/Stockholm"))
        return Close()

class SessionSelection(unittest.TestCase):
    def test_delay_and_holiday(self):
        for moment,expected in [
            ("2026-12-11T15:00:00+00:00","2026-12-10"),
            ("2026-12-11T16:49:00+00:00","2026-12-10"),
            ("2026-12-11T16:50:00+00:00","2026-12-11"),
            ("2026-12-12T10:35:00+00:00","2026-12-11"),
            ("2026-12-14T09:00:00+00:00","2026-12-11"),
            ("2026-12-14T18:00:00+00:00","2026-12-14"),
            ("2026-12-25T18:00:00+00:00","2026-12-24"),
        ]:
            with self.subTest(moment=moment):
                self.assertEqual(latest_completed_session(datetime.fromisoformat(moment),Calendar()),expected)
if __name__=="__main__":unittest.main()
