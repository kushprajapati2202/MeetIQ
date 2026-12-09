"""
Structured data derived from a meeting: action items, tags, a suggested title
and timestamped chapters. Uses Ollama structured outputs (JSON schema) so the
results can be stored and queried instead of living only inside Markdown.
"""
import json
import re
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend import models
from backend.config import OLLAMA_NUM_CTX
from backend.services import llm
from backend.services.dates import meeting_ref_date, resolve_due
from backend.services.llm import fmt_time, parse_time
from backend.services.ollama_service import transcript_lines, split_by_budget

PRIORITIES = ("High", "Medium", "Low")
_EMPTY_VALUES = {"", "-", "none", "n/a", "na", "not specified", "unspecified", "tbd", "unknown"}

ACTION_ITEMS_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "owner": {"type": "string"},
                    "due_date": {"type": "string"},
                    "priority": {"type": "string", "enum": list(PRIORITIES)},
                    "timestamp": {"type": "string"},
                },
                "required": ["description", "owner", "due_date", "priority", "timestamp"],
            },
        }
    },
    "required": ["items"],
}

CHAPTER_ITEM = {
    "type": "object",
    "properties": {"start": {"type": "string"}, "title": {"type": "string"}},
    "required": ["start", "title"],
}

META_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "chapters": {"type": "array", "items": CHAPTER_ITEM},
    },
    "required": ["title", "tags", "chapters"],
}

CHAPTERS_SCHEMA = {
    "type": "object",
    "properties": {
        "chapters": {"type": "array", "items": CHAPTER_ITEM}
    },
    "required": ["chapters"],
}


def _clean(value: Any) -> str:
    value = " ".join(str(value or "").replace("*", "").split())
    return "" if value.lower() in _EMPTY_VALUES else value


def _priority(value: str) -> str:
    value = _clean(value).capitalize()
    return value if value in PRIORITIES else "Medium"


# ---------------------------------------------------------------------------
# Action items
# ---------------------------------------------------------------------------
def parse_action_table(markdown: str) -> Optional[List[Dict[str, Any]]]:
    """Rows of the '## Action Items' table, or None when there is no such table.
    Reading the table the user sees keeps the tracker identical to the minutes."""
    match = re.search(r"^##\s*Action Items\s*$(.*?)(?=^##\s|\Z)", markdown or "", re.M | re.S | re.I)
    if not match:
        return None
    rows = [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("|")]
    if len(rows) < 2:
        return None

    header = [c.strip().lower() for c in rows[0].strip("|").split("|")]

    def col(*names):
        for i, h in enumerate(header):
            if any(n in h for n in names):
                return i
        return None

    idx = {
        "description": col("action", "task", "item"),
        "owner": col("owner", "assignee", "responsible"),
        "due_date": col("due", "deadline", "date"),
        "priority": col("priority"),
        "timestamp": col("time"),
    }
    if idx["description"] is None:
        return None

    items = []
    for row in rows[1:]:
        cells = [c.strip() for c in row.strip("|").split("|")]
        if all(set(c) <= set("-: ") for c in cells):
            continue  # the |---|---| separator
        get = lambda key: cells[idx[key]] if idx[key] is not None and idx[key] < len(cells) else ""
        description = _clean(get("description"))
        if not description or description.lower().startswith("none"):
            continue
        items.append({
            "description": description,
            "owner": _clean(get("owner")),
            "due_date": _clean(get("due_date")),
            "priority": _priority(get("priority")),
            "timestamp_seconds": parse_time(get("timestamp")),
        })
    return items


def extract_action_items_llm(markdown: str, model: str) -> List[Dict[str, Any]]:
    """Fallback for minutes whose action items aren't in a readable table."""
    data = llm.chat_json([
        {"role": "system", "content":
            "Extract the action items from these meeting minutes. Only include tasks that are "
            "explicitly stated. Use an empty string for an unknown owner or due date, and the "
            "MM:SS timestamp mentioned next to the item (empty if none)."},
        {"role": "user", "content": markdown},
    ], model, ACTION_ITEMS_SCHEMA, num_predict=1500)
    items = []
    for raw in data.get("items", []):
        description = _clean(raw.get("description"))
        if description:
            items.append({
                "description": description,
                "owner": _clean(raw.get("owner")),
                "due_date": _clean(raw.get("due_date")),
                "priority": _priority(raw.get("priority")),
                "timestamp_seconds": parse_time(raw.get("timestamp", "")),
            })
    return items


def _key(description: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", description.lower()).strip()


def _ref_date(db: Session, meeting_id: str):
    meeting = db.get(models.Meeting, meeting_id)
    return meeting_ref_date(meeting.meeting_date if meeting else "", meeting.created_at if meeting else None)


def set_due(item: models.ActionItem, ref) -> None:
    item.due_on = resolve_due(item.due_date or "", ref)


def replace_action_items(db: Session, meeting_id: str, items: List[Dict[str, Any]]) -> List[models.ActionItem]:
    """Replace the meeting's AI-extracted items, keeping the 'done' state of items
    that survive. Items added by hand, and items from the minutes the user has
    since edited, are kept as they are; an edited item takes the place of the
    row in the minutes it came from instead of that row being added again."""
    previous = db.query(models.ActionItem).filter(models.ActionItem.meeting_id == meeting_id,
                                                  models.ActionItem.source == "ai").all()
    done = {_key(p.description) for p in previous if p.status == "done"}
    for p in previous:
        db.delete(p)
    db.flush()
    # populate_existing: a session that loaded these rows earlier sees edits made since.
    kept = db.query(models.ActionItem).filter(models.ActionItem.meeting_id == meeting_id,
                                              models.ActionItem.source != "ai")\
             .order_by(models.ActionItem.position).populate_existing().all()
    edited_by_key = {}
    for row in kept:
        if row.source == "edited":
            edited_by_key.setdefault(row.ai_key or _key(row.description), row)
            edited_by_key.setdefault(_key(row.description), row)
    ref = _ref_date(db, meeting_id)

    ordered: List[models.ActionItem] = []
    placed = set()
    for item in items:
        key = _key(item["description"])
        if key in edited_by_key:
            row = edited_by_key[key]
            if row.id not in placed:
                ordered.append(row)
                placed.add(row.id)
            continue
        row = models.ActionItem(
            meeting_id=meeting_id,
            status="done" if key in done else "open",
            source="ai",
            **item,
        )
        set_due(row, ref)
        db.add(row)
        ordered.append(row)
    ordered += [row for row in kept if row.id not in placed]
    for position, row in enumerate(ordered):
        row.position = position
    db.commit()
    return ordered


def mark_edited(item: models.ActionItem) -> None:
    """The user changed an item that came from the minutes: keep it from now on."""
    if item.source == "ai":
        item.ai_key = _key(item.description)
        item.source = "edited"


def sync_action_items(db: Session, meeting_id: str, markdown: str, model: Optional[str] = None,
                      force_llm: bool = False) -> Optional[List[models.ActionItem]]:
    """Refresh the tracker from the minutes. Without a model, only the table is
    read, and nothing changes if it can't be (e.g. the user removed it)."""
    items = None if force_llm else parse_action_table(markdown)
    if items is None and model:
        items = extract_action_items_llm(markdown, model)
    if items is None:
        return None
    return replace_action_items(db, meeting_id, items)


# ---------------------------------------------------------------------------
# Tags, suggested title, chapters
# ---------------------------------------------------------------------------
def _clean_tags(raw_tags) -> List[str]:
    tags: List[str] = []
    for tag in raw_tags or []:
        tag = _clean(tag).lower().strip("#")
        if tag and tag not in tags and len(tag) <= 40:
            tags.append(tag)
    return tags[:6]


def _accept_chapters(raw, starts: List[float], first: float, last: float,
                     chapters: List[Dict[str, Any]]) -> None:
    """Validate model-proposed chapters and append them, snapped to the start of
    the transcript line they point into."""
    for chapter in raw or []:
        t = parse_time(chapter.get("start", ""))
        title = _clean(chapter.get("title", ""))
        if t is None or not title or not (first - 1 <= t <= last + 1):
            continue
        t = max([s for s in starts if s <= t + 0.5] or [first])
        if chapters and t - chapters[-1]["start"] < 30:
            continue  # too close to the previous chapter
        chapters.append({"start": round(t, 2), "title": title[:80]})


def _meta_from_minutes(markdown: str, segments: List[Dict[str, Any]], model: str) -> Dict[str, Any]:
    """Title, tags and chapters in one call over the minutes, which are short and
    already carry timestamps, so long meetings aren't read a second time."""
    data = llm.chat_json([
        {"role": "system", "content":
            "From these meeting minutes, give: a specific title of at most 8 words naming the main topic "
            "(never generic like 'Meeting Minutes' or 'Team Meeting'); 3 to 6 short "
            "lowercase topic tags (1-3 words each, e.g. 'billing api', 'q3 roadmap'); and 3 to 8 "
            "chapters, i.e. the main topics in the order they were discussed, each with the MM:SS "
            "time from the ⏱️ badge where the topic starts and a 2-6 word title. Use only what "
            "appears in the minutes."},
        {"role": "user", "content": markdown[:12000]},
    ], model, META_SCHEMA, num_predict=700)
    starts = sorted(s["start_time"] for s in segments) or [0.0]
    ends = [s["end_time"] for s in segments] or [0.0]
    chapters: List[Dict[str, Any]] = []
    raw = sorted(data.get("chapters", []), key=lambda c: parse_time(c.get("start", "")) or 0)
    _accept_chapters(raw, starts, starts[0], max(ends), chapters)
    return {"title": _clean(data.get("title", ""))[:120], "tags": _clean_tags(data.get("tags")),
            "chapters": chapters}


def _chapters_from_transcript(segments: List[Dict[str, Any]], model: str) -> List[Dict[str, Any]]:
    """Topic changes, found part by part so long meetings stay within context.
    Used when there are no minutes to derive them from."""
    lines = transcript_lines(segments)
    if not lines:
        return []
    starts = sorted(s["start_time"] for s in segments)
    chapters: List[Dict[str, Any]] = []
    for part in split_by_budget(lines, OLLAMA_NUM_CTX - 1500):
        first, last = part[0]["t"], part[-1]["t"]
        minutes = max(1, int((last - first) / 60))
        data = llm.chat_json([
            {"role": "system", "content":
                "Split this meeting transcript into chapters where the topic changes. Give each chapter "
                "the MM:SS start time of its first line and a title of 2-6 words. "
                f"Return between 1 and {max(1, min(8, minutes // 4 + 1))} chapters, in order."},
            {"role": "user", "content": "\n".join(line["text"] for line in part)},
        ], model, CHAPTERS_SCHEMA, num_predict=600)
        _accept_chapters(data.get("chapters"), starts, first, last, chapters)
    return chapters


def generate_insights(db: Session, meeting_id: str, markdown: str,
                      segments: List[Dict[str, Any]], model: str) -> models.MeetingInsight:
    if markdown.strip():
        meta = _meta_from_minutes(markdown, segments, model)
    else:
        meta = {"title": "", "tags": [], "chapters": _chapters_from_transcript(segments, model)}
    chapters = meta["chapters"]
    if chapters and segments:
        chapters[0]["start"] = min(chapters[0]["start"], min(s["start_time"] for s in segments))
    insight = db.get(models.MeetingInsight, meeting_id) or models.MeetingInsight(meeting_id=meeting_id)
    insight.suggested_title = meta["title"]
    insight.tags_json = json.dumps(meta["tags"])
    insight.chapters_json = json.dumps(chapters)
    insight.model_used = model
    db.add(insight)
    db.commit()
    return insight


def insight_dict(insight: Optional[models.MeetingInsight]) -> Dict[str, Any]:
    if not insight:
        return {"suggested_title": "", "tags": [], "chapters": [], "model_used": ""}
    return {
        "suggested_title": insight.suggested_title or "",
        "tags": json.loads(insight.tags_json or "[]"),
        "chapters": [
            {**c, "label": fmt_time(c["start"])} for c in json.loads(insight.chapters_json or "[]")
        ],
        "model_used": insight.model_used or "",
    }


# Titles the recorder and older versions give a meeting before anyone names it.
_DEFAULT_TITLE_RE = re.compile(r"^(Meeting Session - \d{1,2}:\d{2}|Meeting · .+|Untitled meeting)$")


def is_default_title(title: str) -> bool:
    return bool(_DEFAULT_TITLE_RE.match((title or "").strip()))


_GENERIC_WORDS = {"meeting", "minutes", "mom", "session", "team", "update", "updates", "discussion",
                  "notes", "call", "sync", "summary", "progress", "weekly", "daily", "review", "of", "the", "and",
                  "adjourned", "adjournment", "closing", "opening", "wrap", "recap", "general", "agenda",
                  "catch", "up", "catchup", "standup", "check", "in", "overview", "briefing", "brief",
                  "a", "an", "on", "for", "to", "with", "our", "quick", "short", "internal"}


def is_specific_title(title: str) -> bool:
    """Worth replacing a default title with: says something beyond 'Meeting Minutes'."""
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return len([w for w in words if w not in _GENERIC_WORDS]) >= 1
