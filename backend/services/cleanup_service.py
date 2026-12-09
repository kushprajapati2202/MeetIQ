"""
AI clean-up of Whisper transcripts, guided by a project glossary.

The model may only fix recognition errors (misheard words, glossary spellings,
punctuation). Every corrected line is checked against the original and rejected
if it was rewritten rather than corrected. Word timestamps are carried over to
the corrected words so click-to-seek keeps working, and the original text is
kept so the clean-up can be reverted.
"""
import difflib
import json
from typing import Any, Dict, Iterator, List

from sqlalchemy.orm import Session

from backend import models
from backend.services import llm
from backend.services.glossary import load_glossary

BATCH_SEGMENTS = 20
# A corrected line must stay this similar to the original, otherwise it is
# treated as a rewrite/hallucination and discarded.
MIN_SIMILARITY = 0.72

CLEANUP_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["id", "text"],
            },
        }
    },
    "required": ["lines"],
}


# ---------------------------------------------------------------------------
# Word-timing transfer
# ---------------------------------------------------------------------------
def realign_words(old_words: List[Dict[str, Any]], new_text: str) -> List[Dict[str, Any]]:
    """Give the corrected words the timings of the words they replace."""
    new_tokens = new_text.split()
    if not old_words:
        return []
    old_tokens = [w["word"] for w in old_words]
    norm = lambda t: "".join(ch for ch in t.lower() if ch.isalnum())
    matcher = difflib.SequenceMatcher(a=[norm(t) for t in old_tokens], b=[norm(t) for t in new_tokens],
                                      autojunk=False)
    out: List[Dict[str, Any]] = []
    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op == "equal" or (op == "replace" and a2 - a1 == b2 - b1):
            for k in range(b2 - b1):
                w = old_words[a1 + k]
                out.append({"word": new_tokens[b1 + k], "start": w["start"], "end": w["end"]})
        elif op in ("replace", "insert"):
            if a2 > a1:
                start, end = old_words[a1]["start"], old_words[a2 - 1]["end"]
            else:  # pure insertion: squeeze in at the neighbouring word's time
                ref = old_words[min(a1, len(old_words) - 1)]
                start = end = ref["start"] if a1 < len(old_words) else ref["end"]
            n = b2 - b1
            step = (end - start) / n if n else 0
            for k in range(n):
                out.append({"word": new_tokens[b1 + k],
                            "start": round(start + k * step, 2),
                            "end": round(start + (k + 1) * step, 2) if step else end})
        # "delete": the words are gone, their time is simply not covered
    return out


# ---------------------------------------------------------------------------
# Clean-up
# ---------------------------------------------------------------------------
def _accept(original: str, corrected: str) -> bool:
    corrected = corrected.strip()
    if not corrected or corrected == original:
        return False
    if not 0.7 <= len(corrected) / max(1, len(original)) <= 1.35:
        return False
    return difflib.SequenceMatcher(a=original.lower(), b=corrected.lower()).ratio() >= MIN_SIMILARITY


def cleanup_transcript(db: Session, meeting_id: str, model: str) -> Iterator[Dict[str, Any]]:
    """Yields {"type": "progress", ...} per batch and finally {"type": "done", "changed": n}."""
    llm.check_model(model)
    segments = db.query(models.TranscriptSegment)\
                 .filter(models.TranscriptSegment.meeting_id == meeting_id)\
                 .order_by(models.TranscriptSegment.segment_index).all()
    glossary = load_glossary()
    rules = (
        "You correct speech-recognition errors in meeting transcript lines. Fix only: misheard words "
        "(especially names and technical terms), wrong spellings of glossary terms, punctuation and "
        "capitalisation. Do NOT rephrase, summarise, translate, merge or drop lines, or add content. "
        "Keep filler words. Return every line with its original id; return a line unchanged if it "
        "has no errors."
    )
    if glossary:
        rules += "\n\nGlossary (correct spellings):\n" + "\n".join(f"- {t}" for t in glossary[:200])

    batches = [segments[i:i + BATCH_SEGMENTS] for i in range(0, len(segments), BATCH_SEGMENTS)]
    changed = 0
    for n, batch in enumerate(batches, start=1):
        yield {"type": "progress", "stage": f"Cleaning lines {batch[0].segment_index}–{batch[-1].segment_index}",
               "step": n, "total": len(batches)}
        payload = "\n".join(f"{i}: {s.text}" for i, s in enumerate(batch))
        data = llm.chat_json([
            {"role": "system", "content": rules},
            {"role": "user", "content": payload},
        ], model, CLEANUP_SCHEMA, num_predict=llm.estimate_tokens(payload) * 2 + 200)

        for line in data.get("lines", []):
            i = line.get("id")
            if not isinstance(i, int) or not 0 <= i < len(batch):
                continue
            seg = batch[i]
            corrected = " ".join(str(line.get("text", "")).split())
            if not _accept(seg.text, corrected):
                continue
            if seg.original_text is None:
                seg.original_text = seg.text
                seg.original_words_json = seg.words_json
            try:
                old_words = json.loads(seg.words_json or "[]")
            except ValueError:
                old_words = []
            seg.text = corrected
            seg.words_json = json.dumps(realign_words(old_words, corrected))
            changed += 1
        db.commit()

    yield {"type": "done", "changed": changed, "total_lines": len(segments)}


def revert_cleanup(db: Session, meeting_id: str) -> int:
    segments = db.query(models.TranscriptSegment)\
                 .filter(models.TranscriptSegment.meeting_id == meeting_id,
                         models.TranscriptSegment.original_text.isnot(None)).all()
    for seg in segments:
        seg.text = seg.original_text
        seg.words_json = seg.original_words_json or "[]"
        seg.original_text = None
        seg.original_words_json = None
    db.commit()
    return len(segments)
