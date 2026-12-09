"""
Who took part in a meeting. Participants are typed as comma-separated names,
while the Voices library holds recognised people; this module joins the two so
names stay consistent across participants, speakers and action-item owners.
"""
import re
from typing import Iterable, List, Optional

from sqlalchemy.orm import Session

from backend import models


def split_names(text: str) -> List[str]:
    """Names from a comma/semicolon/'and'-separated list, without duplicates."""
    out: List[str] = []
    for part in re.split(r",|;|\n|\band\b|&", text or ""):
        name = " ".join(part.split())
        if name and not any(same_person(name, n) for n in out):
            out.append(name)
    return out


def join_names(names: Iterable[str]) -> str:
    return ", ".join(split_names(", ".join(names)))


def _tokens(name: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", (name or "").lower())


def same_person(a: str, b: str) -> bool:
    """'Priya', 'priya' and 'Priya Shah' are the same person; 'Priya Shah' and
    'Priya Nair' are not."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    shorter, longer = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return len(shorter) == 1 and shorter[0] == longer[0]


def recognised_names(db: Session, meeting_id: str, confirmed_only: bool = False) -> List[str]:
    query = db.query(models.Person.name)\
              .join(models.MeetingSpeaker, models.MeetingSpeaker.person_id == models.Person.id)\
              .filter(models.MeetingSpeaker.meeting_id == meeting_id)
    if confirmed_only:
        query = query.filter(models.MeetingSpeaker.confirmed == 1)
    return [r[0] for r in query.all()]


def meeting_people(db: Session, meeting: models.Meeting) -> List[str]:
    """Everyone known to have been in the meeting: host, participants and
    recognised voices."""
    return split_names(", ".join([meeting.host_name or "", meeting.participants or "",
                                  *recognised_names(db, meeting.id)]))


def sync_participants(db: Session, meeting_id: str) -> Optional[str]:
    """Add people named by voice to the meeting's participants. Only names you
    gave or confirmed: an automatic match can change later, and a wrong guess
    written into the participants would stay there. Returns the new
    participants text, or None when nothing changed. Doesn't commit."""
    meeting = db.get(models.Meeting, meeting_id)
    if not meeting:
        return None
    current = split_names(meeting.participants or "")
    added = [n for n in recognised_names(db, meeting_id, confirmed_only=True)
             if not any(same_person(n, c) for c in current) and not same_person(n, meeting.host_name or "")]
    if not added:
        return None
    meeting.participants = join_names(current + added)
    return meeting.participants


def known_names(db: Session) -> List[str]:
    """Names to suggest when typing participants: the Voices library first, then
    names used in earlier meetings."""
    names = [p.name for p in db.query(models.Person).order_by(models.Person.name).all()]
    for host, participants in db.query(models.Meeting.host_name, models.Meeting.participants)\
                                .filter(models.Meeting.deleted_at.is_(None)).all():
        for n in split_names(f"{host or ''}, {participants or ''}"):
            if not any(same_person(n, k) for k in names):
                names.append(n)
    return names
