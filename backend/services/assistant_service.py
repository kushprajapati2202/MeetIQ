"""
Conversational features: chat with one meeting, ask across all meetings, and
compose text from the minutes (follow-up email, translation).
"""
from typing import Any, Dict, Iterator, List

from sqlalchemy.orm import Session

from backend import models
from backend.config import OLLAMA_NUM_CTX
from backend.services import llm, search_service
from backend.services.llm import estimate_tokens, fmt_time
from backend.services.ollama_service import transcript_lines, load_meeting_material, speaker_context

# Room kept for the system prompt, chat history and the answer.
CHAT_RESERVED_TOKENS = 2600
HISTORY_MESSAGES = 6
RETRIEVAL_TOKENS = 2000
MINUTES_CHARS = 4500  # ~1500 tokens

CHAT_SYSTEM_PROMPT = (
    "You answer questions about one recorded meeting, using only the transcript (and minutes, if given) provided. "
    "Cite the moment each fact comes from with its timestamp in square brackets, like [12:34]. "
    "If the transcript does not contain the answer, say it was not discussed; never guess. "
    "Be concise and direct."
)

ASK_SYSTEM_PROMPT = (
    "You answer questions about the user's past meetings using only the numbered excerpts provided. "
    "Cite sources with their number in square brackets, like [2]. Mention which meeting and when "
    "where it helps. If the excerpts don't contain the answer, say so; never guess."
)


def _meeting_context(db: Session, meeting_id: str, question: str) -> str:
    """The whole transcript when it fits, otherwise the excerpts most relevant
    to the question, kept in time order."""
    m = load_meeting_material(db, meeting_id)
    lines = transcript_lines(m["segments"], m["screen_notes"], m["notes"], m["names"])
    full = speaker_context(m["names"]) + "\n".join(line["text"] for line in lines)
    budget = OLLAMA_NUM_CTX - CHAT_RESERVED_TOKENS
    if estimate_tokens(full) <= budget:
        return full
    # Retrieval: a smaller context answers much faster on CPU.
    budget = min(budget, RETRIEVAL_TOKENS)

    if not db.query(models.TranscriptChunk).filter(models.TranscriptChunk.meeting_id == meeting_id).first():
        search_service.index_meeting(db, meeting_id)
    hits = search_service.search(db, question, limit=40, meeting_id=meeting_id, min_score=0)
    picked, used = [], 0
    for hit in hits:
        cost = estimate_tokens(hit["text"]) + 12
        if used + cost > budget:
            continue
        picked.append(hit)
        used += cost
    picked.sort(key=lambda h: h["start_time"])
    excerpts = "\n\n".join(
        f"[{fmt_time(h['start_time'])} - {fmt_time(h['end_time'])}] {h['text']}" for h in picked
    )
    # The minutes cover the whole meeting in little space, which answers broad
    # questions ("any risks?") that no single excerpt matches.
    mom = db.query(models.MOM).filter(models.MOM.meeting_id == meeting_id).first()
    if mom and mom.markdown_content.strip():
        minutes = mom.markdown_content[:MINUTES_CHARS]
        return f"Meeting minutes (summary of the whole meeting):\n{minutes}\n\nTranscript excerpts:\n{excerpts}"
    return excerpts


def chat_with_meeting(db: Session, meeting_id: str, messages: List[Dict[str, str]],
                      model: str) -> Iterator[str]:
    meeting = db.get(models.Meeting, meeting_id)
    history = [m for m in messages if m.get("role") in ("user", "assistant") and m.get("content")]
    history = history[-HISTORY_MESSAGES:]
    if not history or history[-1]["role"] != "user":
        raise ValueError("The last message must be the user's question.")
    context = _meeting_context(db, meeting_id, history[-1]["content"])
    system = (f"{CHAT_SYSTEM_PROMPT}\n\nMeeting: {meeting.title if meeting else ''} "
              f"({meeting.meeting_date if meeting else ''})\n\nTranscript:\n{context}")
    return llm.chat_stream(
        [{"role": "system", "content": system}] + [{"role": m["role"], "content": m["content"]} for m in history],
        model, num_predict=700, temperature=0.1,
    )


def ask_across_meetings(db: Session, question: str, model: str, limit: int = 8):
    """Returns (sources, token iterator). Sources are numbered from 1 in the
    order they are cited."""
    search_service.ensure_indexed(db)
    hits = search_service.search(db, question, limit=limit)
    if not hits:
        return [], iter(["I couldn't find anything about that in your meetings."])
    excerpts = "\n\n".join(
        f"[{i}] Meeting \"{h['meeting_title']}\" ({h['meeting_date']}) at {h['label']}:\n{h['text']}"
        for i, h in enumerate(hits, start=1)
    )
    tokens = llm.chat_stream([
        {"role": "system", "content": ASK_SYSTEM_PROMPT},
        {"role": "user", "content": f"Excerpts:\n{excerpts}\n\nQuestion: {question}"},
    ], model, num_predict=700, temperature=0.1)
    return hits, tokens


def compose_from_minutes(meeting: models.Meeting, markdown: str, kind: str, model: str,
                         language: str = "", recipients: str = "") -> Iterator[str]:
    if kind == "email":
        instructions = (
            "Write a follow-up email to the meeting participants based on these minutes. Include a "
            "subject line ('Subject: ...'), a short thank-you, a summary of key decisions, a list of "
            "action items with owners and due dates, and open questions. Use only facts from the "
            "minutes; leave out timestamps. Plain text, ready to paste into an email client."
        )
        if recipients.strip():
            instructions += f" Address it to: {recipients.strip()}."
        user = f"Meeting: {meeting.title} ({meeting.meeting_date})\n\nMinutes:\n{markdown}"
    elif kind == "translate":
        if not language.strip():
            raise ValueError("Choose a language to translate into.")
        instructions = (
            f"Translate these meeting minutes into {language.strip()}. Keep the Markdown structure, "
            "tables, names, numbers and ⏱️ timestamps exactly as they are. Translate everything else. "
            "Return only the translated Markdown."
        )
        user = markdown
    else:
        raise ValueError(f"Unknown compose type '{kind}'")

    return llm.chat_stream([
        {"role": "system", "content": instructions},
        {"role": "user", "content": user},
    ], model,
        # Non-Latin scripts take several tokens per word, so translations need room.
        num_predict=1200 if kind == "email" else OLLAMA_NUM_CTX - estimate_tokens(markdown) - 300,
        temperature=0.3 if kind == "email" else 0.1)
