"""
Minutes of Meeting (MOM) generation with the local Ollama model.

A transcript that fits in the context window is summarised in one pass. A longer
one is split into parts; each part is condensed into timestamped notes (map) and
the minutes are written from those notes (reduce), so nothing past the context
window is silently dropped.
"""
import hashlib
from typing import Any, Dict, Iterator, List, Optional

from backend.config import DEFAULT_OLLAMA_MODEL, OLLAMA_NUM_CTX, STORAGE_DIR
from backend.services import llm
from backend.services.llm import LLMError, estimate_tokens, fmt_time

# Tokens kept free for the model's reply in each kind of call.
MOM_OUTPUT_TOKENS = 2048
# A transcript that leaves at least this much room for the reply is read in one
# pass; splitting it would cost an extra read and write of the whole meeting.
MIN_MOM_OUTPUT_TOKENS = 1500
# About one key point per this many minutes of meeting (4 to 20 in all).
POINT_EVERY_MINUTES = 2
NOTES_OUTPUT_TOKENS = 900
# System prompt + instructions + template, rounded up.
PROMPT_OVERHEAD_TOKENS = 1100
# Consecutive lines by the same speaker are joined for the minutes (one
# timestamp and label instead of many) while the gap stays short and the line
# stays readable. Reading the prompt is most of the time on CPU.
MERGE_GAP_SECONDS = 4.0
MERGE_MAX_CHARS = 700
# Notes for each part of a long meeting are kept, so regenerating the minutes
# (e.g. with another prompt or after an edit elsewhere) only re-reads what changed.
NOTES_CACHE_DIR = STORAGE_DIR / "mom_notes_cache"

SYSTEM_PROMPT = (
    "You are SmartMOM AI. You write Minutes of Meeting (MOM) in Markdown as a numbered list of "
    "key points, one per topic discussed, in the order they came up.\n"
    "RULES:\n"
    "1. Each point is a short bold topic name, a colon, then 1-2 plain sentences saying WHO said, "
    "confirmed, reported or will do WHAT, with every concrete fact kept: names, numbers, counts, "
    "versions, dates, systems and environments.\n"
    "2. Write outcomes, not activity. Never write vague lines like 'Discussion on X' or 'Review of Y'. "
    "Write 'Manny confirmed the keys will be replaced', not 'API keys were discussed'.\n"
    "3. Cover every topic of the meeting, from start to end; merge lines about the same topic into one point.\n"
    "4. Facts only from the transcript. Never invent names, dates or numbers. Leave out anything unclear. "
    "When a speaker corrects themselves ('142... total 176 issues'), use the corrected value.\n"
    "5. End each point with the time it starts like *(⏱️ MM:SS)*.\n"
    "6. In the action items table, Owner and Due Date only when the transcript states them; "
    "otherwise 'Not specified' (never 'ASAP', 'Today' or 'Ongoing').\n"
    "7. Lines marked [ON SCREEN] describe slides or screen-shared content shown at that moment; use them as context. "
    "Lines marked [MARKED] are moments the person recording flagged as important; make sure each is reflected.\n"
    "8. Return ONLY the Markdown, not wrapped in a code block.\n"
)

# The example shows the style only; its content is made up and must not leak
# into real minutes, hence the explicit warning.
MOM_TEMPLATE = """
Write the minutes with exactly this structure:

# Minutes of Meeting (MOM): {title}

## Key Points
1. **Topic**: Who said or did what, with the concrete facts. *(⏱️ MM:SS)*
2. ...

## Action Items
| # | Action Item | Owner | Due Date | Priority | Timestamp |
|---|-------------|-------|----------|----------|-----------|
| 1 | Specific task from the transcript | Owner or Not specified | Date or Not specified | High/Medium/Low | ⏱️ MM:SS |

STYLE EXAMPLE (from a different, invented meeting; copy the style, never its content):
1. **Database Migration**: Priya confirmed the customer tables moved to PostgreSQL 16 last week; two reports still fail and Arjun will fix them by Friday. *(⏱️ 03:10)*
2. **Load Testing**: Ravi reported 42 timeouts at 500 users. The team agreed to add caching before the 12 March release. *(⏱️ 09:45)*
"""

# Meeting types. Every template keeps the numbered "Topic: who did what" key
# points, the ⏱️ badges and the Action Items table (the tracker parses it); a
# type only shifts the emphasis and may add one section, written only when the
# meeting has something for it.
MOM_TEMPLATES: Dict[str, Dict[str, str]] = {
    "general": {
        "label": "General",
        "description": "Any meeting: key points in time order, then action items.",
        "focus": "",
        "section": "",
    },
    "standup": {
        "label": "Stand-up",
        "description": "One point per person: done, next, blockers.",
        "focus": ("This is a daily stand-up. Make one key point per person, with the person's name as the "
                  "topic: what they finished, what they will do next and any blocker, with the concrete facts."),
        "section": "## Blockers\n- Blocker, who is blocked and who can unblock it *(⏱️ MM:SS)*\n",
    },
    "client": {
        "label": "Client call",
        "description": "Stresses client requirements and what was promised to the client.",
        "focus": ("This is a call with a client. Make sure every requirement the client stated and every "
                  "commitment made to the client (who promised what, by when) is in a key point."),
        "section": "## Commitments to the Client\n- Who promised what, by when *(⏱️ MM:SS)*\n",
    },
    "review": {
        "label": "Review / decision",
        "description": "Each point states the decision or finding and who made it.",
        "focus": ("This is a review or decision meeting. Each key point states the decision taken or the "
                  "finding, who decided or reported it, and the reason when it was given."),
        "section": "## Decisions\n- The decision and who took it *(⏱️ MM:SS)*\n",
    },
}


def template_key(key: Optional[str]) -> str:
    return key if key in MOM_TEMPLATES else "general"


def _prompts_for(template: str, meeting_title: str):
    """System prompt and structure for a template."""
    t = MOM_TEMPLATES[template_key(template)]
    system = SYSTEM_PROMPT
    if t["focus"]:
        system += f"9. {t['focus']}\n"
    structure = MOM_TEMPLATE.format(title=meeting_title)
    if t["section"]:
        heading = t["section"].splitlines()[0].lstrip("# ").strip()
        system += (f"10. Write the '{heading}' section only when the meeting has something for it; "
                   "otherwise leave the whole section out.\n")
        structure = structure.replace("\n## Action Items", "\n" + t["section"] + "\n## Action Items", 1)
    return system, structure


NOTES_INSTRUCTIONS = """
Condense the part of the meeting you are given into notes under exactly these headings. Use short bullets,
each ending with its timestamp like (⏱️ MM:SS). Write "None" under a heading with nothing to report.

### Discussion
### Decisions
### Action items (task, owner, due date if stated)
### Requirements
### Feedback
### Open questions & risks
"""

# The instructions live in the system message so every part starts with the
# same prefix, which Ollama keeps cached between calls instead of re-reading.
NOTES_SYSTEM_PROMPT = (
    "You condense one part of a meeting transcript into factual notes. "
    "Keep every name, number, date, decision and commitment, and who said or will do each thing. "
    "Never invent anything. "
    "Keep the timestamp (MM:SS) on every bullet.\n" + NOTES_INSTRUCTIONS
)

# Kept for callers that import it from here.
format_timestamp = fmt_time


def speaker_label(speaker: Optional[str], names: Optional[Dict[str, str]], voice: str = "") -> str:
    if voice:
        return voice  # recognised by voice: "Priya" or "Speaker 2"
    if not names or speaker not in ("me", "them"):
        return ""
    return names["me_short"] if speaker == "me" else "Others"


def _merged_turns(segments: List[Dict[str, Any]], names: Optional[Dict[str, str]]) -> List[Dict[str, Any]]:
    """Consecutive segments by the same speaker joined into one turn."""
    turns: List[Dict[str, Any]] = []
    for s in segments:
        text = " ".join((s.get("text") or "").split())
        if not text:
            continue
        who = speaker_label(s.get("speaker"), names, s.get("voice") or "")
        last = turns[-1] if turns else None
        if (last and last["who"] == who and s["start_time"] - last["end"] <= MERGE_GAP_SECONDS
                and len(last["text"]) + len(text) < MERGE_MAX_CHARS):
            last["text"] += " " + text
            last["end"] = s["end_time"]
        else:
            turns.append({"start": s["start_time"], "end": s["end_time"], "who": who, "text": text})
    return turns


def transcript_lines(segments: List[Dict[str, Any]],
                     screen_notes: Optional[List[Dict[str, Any]]] = None,
                     notes: Optional[List[Dict[str, Any]]] = None,
                     names: Optional[Dict[str, str]] = None,
                     compact: bool = False) -> List[Dict[str, Any]]:
    """Timestamped lines (with the speaker when known), with screen-share
    descriptions and marked moments merged in by time. compact joins a
    speaker's consecutive lines under one start time, about a third fewer
    tokens for the model to read."""
    lines = []
    if compact:
        for turn in _merged_turns(segments, names):
            who = turn["who"]
            lines.append({"t": turn["start"],
                          "text": f"[{fmt_time(turn['start'])}] {who + ': ' if who else ''}{turn['text']}"})
    else:
        for s in segments:
            if not (s.get("text") or "").strip():
                continue
            who = speaker_label(s.get("speaker"), names, s.get("voice") or "")
            lines.append({"t": s["start_time"],
                          "text": f"[{fmt_time(s['start_time'])} - {fmt_time(s['end_time'])}] "
                                  f"{who + ': ' if who else ''}{s['text']}"})
    for note in screen_notes or []:
        summary = " ".join(note["description"].split())
        lines.append({"t": note["time_seconds"],
                      "text": f"[{fmt_time(note['time_seconds'])}] [ON SCREEN] {summary}"})
    for note in notes or []:
        text = " ".join((note.get("text") or "").split()) or "(no note)"
        lines.append({"t": note["time_seconds"],
                      "text": f"[{fmt_time(note['time_seconds'])}] [MARKED] {text}"})
    lines.sort(key=lambda line: line["t"])
    return lines


def speaker_context(names: Optional[Dict[str, str]]) -> str:
    if not names:
        return ""
    if names.get("voices"):
        return ("\nSpeakers: each line starts with who said it, recognised from their voice. "
                "'Speaker N' is a voice that hasn't been named yet. Lines without a name are too "
                "short to recognise. When someone commits to a task, use their name as the owner.\n")
    return (f"\nSpeakers: lines labelled '{names['me_short']}' were spoken by {names['me']}; lines "
            f"labelled 'Others' by {names['them']}; which of them spoke is not known. Unlabelled lines "
            f"could be anyone. When {names['me_short']} commits to a task, {names['me_short']} is the owner. "
            "For 'Others', only name an owner if the words say who will do it; otherwise write "
            "'Not specified'. Never guess an owner.\n")


def load_meeting_material(db, meeting_id: str) -> Dict[str, Any]:
    """Everything the model reads about a meeting: transcript lines with
    speakers, screen-share text, marked moments and who took part."""
    from backend import models  # local import: this module is also used without a DB
    meeting = db.get(models.Meeting, meeting_id)
    segs = db.query(models.TranscriptSegment)\
             .filter(models.TranscriptSegment.meeting_id == meeting_id)\
             .order_by(models.TranscriptSegment.segment_index).all()
    from backend.services.voice_service import speaker_names as voice_names
    voices = voice_names(db, meeting_id)
    segments = [{"start_time": s.start_time, "end_time": s.end_time, "text": s.text, "speaker": s.speaker,
                 "voice": voices.get(s.voice_speaker_id, "")}
                for s in segs]
    frames = db.query(models.SlideFrame)\
               .filter(models.SlideFrame.meeting_id == meeting_id, models.SlideFrame.status == "done")\
               .order_by(models.SlideFrame.time_seconds).all()
    notes = db.query(models.MeetingNote).filter(models.MeetingNote.meeting_id == meeting_id)\
              .order_by(models.MeetingNote.time_seconds).all()
    names = None
    if any(s["voice"] for s in segments):
        names = {"voices": True, "me_short": "", "me": "", "them": ""}
    elif any(s["speaker"] for s in segments):
        host = (meeting.host_name if meeting else "") or ""
        others = (meeting.participants if meeting else "") or ""
        names = {
            "me_short": host or "Me",
            "me": host or "the person who recorded the meeting",
            "them": f"the other participants ({others})" if others else "the other participants",
        }
    return {
        "meeting": meeting,
        "segments": segments,
        "screen_notes": [{"time_seconds": f.time_seconds, "description": f.description} for f in frames],
        "notes": [{"time_seconds": n.time_seconds, "text": n.text} for n in notes],
        "names": names,
        "participants": ", ".join(p for p in [(meeting.host_name if meeting else ""),
                                              (meeting.participants if meeting else "")] if p),
    }


def split_by_budget(lines: List[Dict[str, Any]], budget_tokens: int) -> List[List[Dict[str, Any]]]:
    """Consecutive groups of lines, each within budget_tokens."""
    parts: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    used = 0
    for line in lines:
        cost = estimate_tokens(line["text"]) + 1
        if current and used + cost > budget_tokens:
            parts.append(current)
            current, used = [], 0
        current.append(line)
        used += cost
    if current:
        parts.append(current)
    return parts


def _condense(text: str, label: str, title: str, model: str, header: str = "") -> str:
    messages = [
        {"role": "system", "content": NOTES_SYSTEM_PROMPT},
        {"role": "user", "content": f'Meeting title: "{title}"\n{header}{label}:\n{text}'},
    ]
    key = hashlib.sha256(f"{model}\n{NOTES_OUTPUT_TOKENS}\n".encode() + repr(messages).encode()).hexdigest()
    cached = NOTES_CACHE_DIR / f"{key}.md"
    try:
        return cached.read_text(encoding="utf-8")
    except OSError:
        pass
    notes = llm.strip_code_fence(llm.chat(messages, model, num_predict=NOTES_OUTPUT_TOKENS))
    if notes:
        try:
            NOTES_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cached.write_text(notes, encoding="utf-8")
        except OSError as e:
            print(f"MOM notes cache note: {e}")
    return notes


def generate_mom_events(
    segments: List[Dict[str, Any]],
    meeting_title: str = "Meeting",
    model_name: str = DEFAULT_OLLAMA_MODEL,
    screen_notes: Optional[List[Dict[str, Any]]] = None,
    notes: Optional[List[Dict[str, Any]]] = None,
    names: Optional[Dict[str, str]] = None,
    participants: str = "",
    template: str = "general",
) -> Iterator[Dict[str, Any]]:
    """
    Yields progress events while writing the minutes:
      {"type": "progress", "stage": str, "step": int, "total": int}
      {"type": "token", "text": str}          pieces of the final Markdown
    Raises LLMError if Ollama fails and ValueError for a disallowed model.
    """
    llm.check_model(model_name)
    lines = transcript_lines(segments, screen_notes, notes, names, compact=True)
    header = speaker_context(names)
    if participants:
        header += f"Participants: {participants}\n"
    if not lines:
        yield {"type": "token", "text": f"# Minutes of Meeting (MOM): {meeting_title}\n\n"
                                        "*No spoken transcript recorded for this session.*"}
        return

    final_budget = OLLAMA_NUM_CTX - PROMPT_OVERHEAD_TOKENS - MOM_OUTPUT_TOKENS
    full_text = "\n".join(line["text"] for line in lines)

    if estimate_tokens(full_text) <= OLLAMA_NUM_CTX - PROMPT_OVERHEAD_TOKENS - MIN_MOM_OUTPUT_TOKENS:
        source_label, source_text, total = "Raw Spoken Transcript", full_text, 1
    else:
        # Map: condense each part of the meeting into notes.
        part_budget = OLLAMA_NUM_CTX - 600 - NOTES_OUTPUT_TOKENS
        parts = split_by_budget(lines, part_budget)
        total = len(parts) + 1
        notes = []
        for i, part in enumerate(parts, start=1):
            span = f"{fmt_time(part[0]['t'])}–{fmt_time(part[-1]['t'])}"
            yield {"type": "progress", "stage": f"Reading part {i} of {len(parts)} ({span})",
                   "step": i, "total": total}
            text = "\n".join(line["text"] for line in part)
            notes.append(f"#### Part {i} ({span})\n" +
                         _condense(text, f"Transcript part {i} of {len(parts)}", meeting_title, model_name, header))

        # Very long meetings: merge neighbouring notes until they fit.
        while estimate_tokens("\n\n".join(notes)) > final_budget and len(notes) > 1:
            yield {"type": "progress", "stage": f"Merging notes from {len(notes)} parts",
                   "step": total - 1, "total": total}
            notes = [
                _condense("\n\n".join(notes[i:i + 2]), "Notes from consecutive parts", meeting_title, model_name, header)
                for i in range(0, len(notes), 2)
            ]
        source_label = (f"Condensed notes from all {len(parts)} parts of the meeting, in order, covering "
                        f"{fmt_time(lines[0]['t'])} to {fmt_time(lines[-1]['t'])} (timestamps preserved). "
                        "The minutes must cover every part, including the last one")
        source_text = "\n\n".join(notes)

    yield {"type": "progress", "stage": "Writing the minutes", "step": total, "total": total}
    system_prompt, structure = _prompts_for(template, meeting_title)
    # Small models stop after the first few topics unless told how many to find.
    minutes = max(1, int((lines[-1]["t"] - lines[0]["t"]) / 60))
    points = max(4, min(20, round(minutes / POINT_EVERY_MINUTES)))
    user_prompt = (f'Meeting title: "{meeting_title}"\n{header}\n{source_label}:\n{source_text}\n\n'
                   f"The meeting lasts about {minutes} minutes: write about {points} key points in time order, "
                   f"from {fmt_time(lines[0]['t'])} to {fmt_time(lines[-1]['t'])}, each about a different topic, "
                   "then the action items table.\n"
                   + structure)
    room = OLLAMA_NUM_CTX - estimate_tokens(system_prompt + user_prompt)
    for piece in llm.chat_stream([
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ], model_name, num_predict=min(MOM_OUTPUT_TOKENS, room)):
        yield {"type": "token", "text": piece}


def analyze_transcript_to_markdown(
    transcript_segments: List[Dict[str, Any]],
    meeting_title: str = "Meeting",
    model_name: str = DEFAULT_OLLAMA_MODEL,
    screen_notes: Optional[List[Dict[str, Any]]] = None,
    notes: Optional[List[Dict[str, Any]]] = None,
    names: Optional[Dict[str, str]] = None,
    participants: str = "",
    template: str = "general",
) -> str:
    """
    The complete minutes as Markdown. Raises LLMError when Ollama can't produce
    them; there is deliberately no template fallback, since placeholder minutes
    would read as real ones.
    """
    print(f"🤖 Sending transcript to local Ollama model: {model_name}...")
    pieces = []
    for event in generate_mom_events(transcript_segments, meeting_title, model_name, screen_notes,
                                     notes, names, participants, template):
        if event["type"] == "token":
            pieces.append(event["text"])
        else:
            print(f"   … {event['stage']}")
    content = llm.strip_code_fence("".join(pieces))
    if not content:
        raise LLMError(f"Model '{model_name}' returned empty minutes.")
    print(f"✅ Ollama generated point-to-point MOM report ({len(content)} chars)")
    return content
