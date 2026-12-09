"""
Dates typed by people or written by the model, turned into YYYY-MM-DD.

Meeting dates are normalised when saved. Action-item due dates keep the text the
minutes used ("Friday", "end of month") for display, and are also resolved
against the meeting's date so the tracker can sort them and show what's overdue.
"""
import re
from datetime import date, datetime, timedelta
from typing import Optional

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_WEEKDAYS = {d: i for i, d in enumerate(["mon", "tue", "wed", "thu", "fri", "sat", "sun"])}
_ORDINAL = r"(\d{1,2})(?:st|nd|rd|th)?"


def _safe(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _month(word: str) -> Optional[int]:
    return _MONTHS.get(word[:3].lower()) if len(word) >= 3 else None


def parse_explicit(text: str, ref: Optional[date] = None) -> Optional[date]:
    """A calendar date written out in full or in part. Numeric dates are read
    day first (14/08/2026), as in India and the UK; a missing year is the next
    occurrence on or after ref."""
    s = (text or "").strip().lower().replace(",", " ")
    if not s:
        return None
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s)
    if m:
        return _safe(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b", s)
    if m:
        year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        return _safe(year, int(m[2]), int(m[1]))

    year = None
    y = re.search(r"\b(20\d{2})\b", s)
    if y:
        year = int(y[1])
        s = s.replace(y[1], " ")
    day = month = None
    m = re.search(rf"\b{_ORDINAL}\s+(?:of\s+)?([a-z]{{3,}})\b", s)  # 5th October
    if m and _month(m[2]):
        day, month = int(m[1]), _month(m[2])
    else:
        m = re.search(rf"\b([a-z]{{3,}})\s+{_ORDINAL}\b", s)  # October 5
        if m and _month(m[1]):
            day, month = int(m[2]), _month(m[1])
    if not month:
        return None
    ref = ref or date.today()
    if year:
        return _safe(year, month, day)
    found = _safe(ref.year, month, day)
    if found and found < ref - timedelta(days=60):
        found = _safe(ref.year + 1, month, day)  # "5 Jan" said in December
    return found


def normalize_meeting_date(text: str) -> str:
    """YYYY-MM-DD when the text is a recognisable date, else the text unchanged."""
    text = (text or "").strip()
    found = parse_explicit(text)
    return found.isoformat() if found else text


def resolve_due(text: str, ref: Optional[date] = None) -> Optional[str]:
    """The due date as YYYY-MM-DD, relative to ref (the meeting's date), or None
    when the text doesn't name a day ("Not specified", "soon")."""
    ref = ref or date.today()
    s = " ".join((text or "").lower().replace(",", " ").split())
    if not s:
        return None

    found = parse_explicit(s, ref)
    if found:
        return found.isoformat()
    if re.search(r"\b(today|eod|end of (the )?day|tonight)\b", s):
        return ref.isoformat()
    if re.search(r"\btomorrow\b", s):
        return (ref + timedelta(days=1)).isoformat()
    m = re.search(r"\bin (\d+|a|one|two|three) (day|week|month)s?\b", s)
    if m:
        n = {"a": 1, "one": 1, "two": 2, "three": 3}.get(m[1]) or int(m[1])
        days = {"day": 1, "week": 7, "month": 30}[m[2]] * n
        return (ref + timedelta(days=days)).isoformat()
    if re.search(r"\b(eow|end of (the )?week|this week)\b", s):
        return (ref + timedelta(days=(4 - ref.weekday()) % 7)).isoformat()
    if re.search(r"\bnext week\b", s):
        return (ref + timedelta(days=7 - ref.weekday() + 4)).isoformat()  # Friday next week
    if re.search(r"\b(eom|end of (the )?month|this month)\b", s):
        nxt = date(ref.year + (ref.month == 12), ref.month % 12 + 1, 1)
        return (nxt - timedelta(days=1)).isoformat()
    # "Friday" and "next Friday" both mean the coming one, as most people use them.
    m = re.search(r"\b(mon|tue|wed|thu|fri|sat|sun)(?:day|s|sday|nesday|rsday|urday|r|rs)?\b", s)
    if m:
        ahead = (_WEEKDAYS[m[1]] - ref.weekday()) % 7 or 7
        return (ref + timedelta(days=ahead)).isoformat()
    return None


def meeting_ref_date(meeting_date: str, created_at: Optional[datetime]) -> date:
    """The day a meeting happened, for resolving relative due dates."""
    found = parse_explicit(meeting_date or "")
    if found:
        return found
    return created_at.date() if created_at else date.today()
