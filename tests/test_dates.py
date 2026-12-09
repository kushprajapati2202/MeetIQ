from datetime import date

import pytest

from backend.services.dates import normalize_meeting_date, resolve_due

TUESDAY = date(2026, 9, 29)


@pytest.mark.parametrize("text,expected", [
    ("Friday", "2026-10-02"),
    ("by Fri", "2026-10-02"),
    ("next Monday", "2026-10-05"),
    ("Tuesday", "2026-10-06"),  # the same weekday means next week's
    ("tomorrow", "2026-09-30"),
    ("EOD", "2026-09-29"),
    ("end of month", "2026-09-30"),
    ("next week", "2026-10-09"),
    ("in 2 weeks", "2026-10-13"),
    ("5 Oct", "2026-10-05"),
    ("October 5th", "2026-10-05"),
    ("14/08/2026", "2026-08-14"),
    ("2026-10-02", "2026-10-02"),
    ("5 Jan", "2027-01-05"),
    ("Not specified", None),
    ("ASAP", None),
    ("monthly report", None),
    ("", None),
])
def test_resolve_due(text, expected):
    assert resolve_due(text, TUESDAY) == expected


def test_normalize_meeting_date():
    assert normalize_meeting_date("Aug 14, 2026") == "2026-08-14"
    assert normalize_meeting_date("14/08/2026") == "2026-08-14"
    assert normalize_meeting_date("2026-08-14") == "2026-08-14"
    assert normalize_meeting_date("sometime") == "sometime"
