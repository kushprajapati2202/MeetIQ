"""
Rio's knowledge of the user's meetings: "in which meeting did we discuss X?",
"what did we decide about Y?", "what was my last meeting about?".

Accuracy comes from the data, not the model: the topic is pulled out of the
question, meetings are ranked by semantic search over the transcript chunks
*and* an exact scan of every transcript line, and the answer starts with the
meeting names, dates and times read straight from that ranking. The model only
adds a one or two sentence summary of what was said, from those excerpts.
"""
import re
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend import models
from backend.services import llm, search_service

STOPWORDS = set("""a an the and or of to in on at for with about from by is are was were be been being do does did
have has had we i you they he she it our my your their this that these those any some what which who whom when
where why how discuss discussed discussion talk talked mention mentioned decide decided say said meeting meetings
call calls ever there anything something tell me please can could would will us""".split())

MEETING_WORDS = re.compile(
    r"\b(meetings?|stand-?ups?|recordings?|calls?\b|minutes of|mom\b|discussed|discussion|talked about|"
    r"we talked|we decided|was decided|mentioned|brought up|came up)", re.I)
PERSON_SAID = re.compile(r"\bwhat did \w+ (?:say|said|tell|mention|suggest|propose)\b", re.I)
SUMMARY_RE = re.compile(
    r"\b(last|latest|previous|recent|yesterday'?s?|today'?s?|first)\s+(meeting|call|recording)\b|"
    r"\bsummar(?:y|ise|ize)\b.*\bmeeting\b|\bmeeting\b.*\bsummar(?:y|ise|ize)\b", re.I)
COUNT_RE = re.compile(r"\bhow many (meetings|calls|recordings)\b", re.I)

SUMMARY_PROMPT = ("You are Rio, a voice assistant. Using only these meeting minutes, answer the user's question "
                  "in two or three short spoken sentences: no lists, no markdown, digits for numbers.")
TOPIC_PROMPT = ("You are Rio, a voice assistant. The user asked about something discussed in their meetings. "
                "Using only the transcript excerpts, say in one or two short spoken sentences what was said about "
                "it: who said what or what was decided. Do not repeat the meeting names or dates; they were "
                "already said. No lists, no markdown. If the excerpts don't really cover it, say so briefly.")


def is_meeting_question(text: str) -> bool:
    return bool(MEETING_WORDS.search(text) or PERSON_SAID.search(text) or SUMMARY_RE.search(text)
                or COUNT_RE.search(text))


def extract_topic(question: str) -> str:
    """'In which meeting did we discuss the checkout button?' -> 'checkout button'."""
    t = question.lower().strip(" ?.!")
    t = re.sub(r"^(?:hey |hi |ok )?rio[, ]+", "", t)
    t = re.sub(r"^(?:tell me|can you tell me|do you know|could you tell me|please|find out|check)\s+", "", t)
    t = t.strip()
    t = re.sub(r"\b(?:in|from|during|on|at)\s+(?:my|our|the|any|a|which|what|all)\s+"
               r"(?:meetings?|calls?|recordings?|discussions?|transcripts?)\b", " ", t)
    t = t.strip()
    t = re.sub(r"^(?:in\s+)?(?:which|what|whose)\s+(?:meetings?|calls?|recordings?|day|date)\s*", "", t)
    t = t.strip()
    t = re.sub(r"^(?:when|where|how|what)\s+", "", t)
    t = t.strip()
    t = re.sub(r"^(?:did|do|does|have|has|was|were|is|are)\s+(?:we|i|they|you|anyone|someone|somebody|he|she)?\s*", "", t)
    t = t.strip()
    t = re.sub(r"^(?:ever\s+)?(?:discuss(?:ed)?|talk(?:ed)?(?:\s+about)?|mention(?:ed)?|decide(?:d)?(?:\s+(?:on|about))?|"
               r"cover(?:ed)?|say|said|speak|spoke|bring\s+up|brought\s+up|raise(?:d)?|come\s+up|came\s+up)\s*"
               r"(?:about\s+|on\s+)?", "", t)
    t = t.strip()
    t = re.sub(r"\s+(?:discussed|mentioned|talked about|covered|decided|come up|came up|brought up|raised)$", "", t)
    t = t.strip()
    t = re.sub(r"^(?:the|a|an|about|our|my)\s+", "", t)
    t = t.strip()
    return t.strip() or question.strip(" ?.!")


def _content_words(text: str) -> List[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 and w not in STOPWORDS]


def _stem(word: str) -> str:
    # "decisions" and "decided" both find "decid"; short words stay whole.
    return word[:5] if len(word) > 5 else word


# Titles the recorder makes up: "Meeting Session - 19:11", "2026-09-14 12-43-21", "Meeting · Fri 25 Sept".
AUTO_TITLE = re.compile(r"^(?:meeting session\s*-\s*\d|\d{4}-\d{2}-\d{2}[ _]\d|meeting\s*·)", re.I)


def meeting_time(meeting: models.Meeting) -> str:
    """'7:11 PM' from the title's clock time, when it has one."""
    m = re.search(r"(\d{1,2})[:\-](\d{2})(?:[:\-]\d{2})?\s*$", meeting.title or "")
    if not m:
        return ""
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return ""
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def meeting_name(meeting: models.Meeting) -> str:
    """How to call the meeting out loud. Titles are often just a timestamp; the
    AI-suggested title says what it was about."""
    suggested = meeting.insight.suggested_title if meeting.insight else ""
    title = (suggested or meeting.title or "").strip()
    if title and not AUTO_TITLE.match(title):
        return title
    when = meeting_time(meeting)
    return f"the {when} meeting" if when else "the meeting"


def spoken_date(meeting: models.Meeting) -> str:
    raw = meeting.meeting_date or (meeting.created_at.date().isoformat() if meeting.created_at else "")
    try:
        d = datetime.strptime(raw[:10], "%Y-%m-%d")
    except ValueError:
        return raw
    return f"{d.day} {d.strftime('%B')}"


def spoken_offset(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "right at the start"
    return f"about {minutes} minute{'s' if minutes != 1 else ''} in"


def _find_meetings(db: Session, topic: str) -> List[Dict[str, Any]]:
    """Meetings ranked by how strongly they cover the topic, with where."""
    search_service.ensure_indexed(db)
    words = _content_words(topic)
    stems = [_stem(w) for w in words]
    phrase = " ".join(words)
    by_meeting: Dict[str, Dict[str, Any]] = {}

    # 1. Semantic search over ~1 minute transcript chunks.
    for hit in search_service.search(db, topic, limit=24, min_score=0.3):
        m = by_meeting.setdefault(hit["meeting_id"], {"semantic": 0.0, "mentions": 0, "exact": False,
                                                       "times": [], "excerpts": []})
        if hit["score"] > m["semantic"]:
            m["semantic"] = hit["score"]
        m["excerpts"].append((hit["score"], hit["start_time"], hit["text"]))

    # 2. Exact scan of every transcript line: the topic's words said together.
    if stems:
        segments = db.query(models.TranscriptSegment.meeting_id, models.TranscriptSegment.start_time,
                            models.TranscriptSegment.text).order_by(models.TranscriptSegment.start_time)
        for meeting_id, start, text in segments:
            lower = text.lower()
            said = set(_stem(w) for w in re.findall(r"[a-z0-9]+", lower))
            if all(any(s.startswith(stem) or stem.startswith(s) for s in said if len(s) > 2) for stem in stems):
                m = by_meeting.setdefault(meeting_id, {"semantic": 0.0, "mentions": 0, "exact": False,
                                                       "times": [], "excerpts": []})
                m["mentions"] += 1
                m["times"].append(start)
                m["exact"] = m["exact"] or (phrase and phrase in re.sub(r"[^a-z0-9 ]", " ", lower))
                m["excerpts"].append((0.9, start, text))

    ranked = []
    for meeting_id, m in by_meeting.items():
        score = m["semantic"] + 0.3 * min(m["mentions"], 4) / 4 + (0.2 if m["exact"] else 0)
        # Semantic-only matches must be strong; a literal mention always counts.
        if m["mentions"] == 0 and m["semantic"] < 0.55:
            continue
        meeting = db.get(models.Meeting, meeting_id)
        if not meeting:
            continue
        first = min(m["times"]) if m["times"] else min(t for _, t, _ in m["excerpts"])
        m["excerpts"].sort(key=lambda e: -e[0])
        ranked.append({"meeting": meeting, "score": score, "mentions": m["mentions"], "first": first,
                       "excerpts": m["excerpts"][:4]})
    ranked.sort(key=lambda r: -r["score"])
    return ranked


def _sources(ranked: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"meeting_id": r["meeting"].id, "title": meeting_name(r["meeting"]), "date": spoken_date(r["meeting"]),
             "time": r["first"], "label": llm.fmt_time(r["first"])} for r in ranked]


def _topic_answer(db: Session, question: str, model: str) -> Tuple[List[Dict[str, Any]], Iterator[str]]:
    topic = extract_topic(question)
    ranked = _find_meetings(db, topic)[:3]
    if not ranked:
        return [], iter([f"I couldn't find {topic} in any of your meetings."])

    # Only meetings where the words were actually said, when there are any;
    # otherwise the closest match by meaning, said as such.
    literal = [r for r in ranked if r["mentions"]]
    ranked = literal or ranked[:1]
    top = ranked[0]
    where = f"{meeting_name(top['meeting'])} on {spoken_date(top['meeting'])}, {spoken_offset(top['first'])}"
    lead = f"That came up in {where}." if literal else f"The closest match is {where}."
    others = ranked[1:]
    if others:
        also = " and ".join(f"{meeting_name(r['meeting'])} on {spoken_date(r['meeting'])}" for r in others)
        lead += f" It was also mentioned in {also}."
    lead = lead[0].upper() + lead[1:]

    excerpts = "\n\n".join(
        f"Meeting \"{meeting_name(r['meeting'])}\" ({spoken_date(r['meeting'])}), at {llm.fmt_time(t)}:\n{text}"
        for r in ranked for _, t, text in r["excerpts"][:3]
    )

    def tokens() -> Iterator[str]:
        yield lead + " "
        yield from llm.chat_stream([
            {"role": "system", "content": TOPIC_PROMPT},
            {"role": "user", "content": f"Topic: {topic}\n\nExcerpts:\n{excerpts[:6000]}"},
        ], model, num_predict=160, temperature=0.1, keep_alive="30m")

    return _sources(ranked), tokens()


def _pick_meeting(db: Session, question: str) -> Optional[models.Meeting]:
    q = question.lower()
    active = db.query(models.Meeting).filter(models.Meeting.deleted_at.is_(None))
    meetings = active.order_by(models.Meeting.created_at.desc())
    if "first" in q:
        return active.order_by(models.Meeting.created_at.asc()).first()
    for m in meetings:
        # "the meeting on 14 September"
        if spoken_date(m).lower() in q:
            return m
    return meetings.first()


def _summary_answer(db: Session, question: str, model: str) -> Tuple[List[Dict[str, Any]], Iterator[str]]:
    meeting = _pick_meeting(db, question)
    if not meeting:
        return [], iter(["You don't have any recorded meetings yet."])
    mom = db.query(models.MOM).filter(models.MOM.meeting_id == meeting.id).first()
    notes = (mom.markdown_content if mom and mom.markdown_content else "").strip()
    if not notes:
        segments = db.query(models.TranscriptSegment.text).filter(models.TranscriptSegment.meeting_id == meeting.id)\
                     .order_by(models.TranscriptSegment.start_time).limit(120)
        notes = " ".join(t for (t,) in segments)
    lead = f"Your meeting {meeting_name(meeting)} on {spoken_date(meeting)}. "
    sources = [{"meeting_id": meeting.id, "title": meeting_name(meeting), "date": spoken_date(meeting),
                "time": 0, "label": "0:00"}]
    if not notes:
        return sources, iter([lead + "It has no transcript yet."])

    def tokens() -> Iterator[str]:
        yield lead
        yield from llm.chat_stream([
            {"role": "system", "content": SUMMARY_PROMPT},
            {"role": "user", "content": f"Minutes:\n{notes[:6000]}\n\nQuestion: {question}"},
        ], model, num_predict=200, temperature=0.1, keep_alive="30m")

    return sources, tokens()


def answer(db: Session, question: str, model: str) -> Tuple[List[Dict[str, Any]], Iterator[str]]:
    """(sources, spoken answer tokens)."""
    if COUNT_RE.search(question):
        active = db.query(models.Meeting).filter(models.Meeting.deleted_at.is_(None))
        count = active.count()
        last = active.order_by(models.Meeting.created_at.desc()).first()
        reply = f"You have {count} recorded meetings."
        if last:
            reply += f" The latest is {meeting_name(last)} on {spoken_date(last)}."
        return [], iter([reply])
    if SUMMARY_RE.search(question) and not re.search(r"\b(discuss|mention|talk|decide)", question, re.I):
        return _summary_answer(db, question, model)
    return _topic_answer(db, question, model)
