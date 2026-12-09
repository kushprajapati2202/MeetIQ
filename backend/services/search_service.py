"""
Semantic search across all meetings.

Transcripts are cut into ~1 minute windows, embedded with a local Ollama
embedding model and stored as float32 blobs. Search ranks every chunk by cosine
similarity in numpy, which stays fast for tens of thousands of chunks. When the
embedding model is unavailable it falls back to keyword matching.
"""
import re
import threading
from typing import Any, Dict, List, Optional

import numpy as np
from sqlalchemy.orm import Session

from backend import models
from backend.config import OLLAMA_EMBED_MODEL, FULL_MODE
from backend.database import SessionLocal
from backend.services import llm
from backend.services.llm import LLMError, fmt_time

CHUNK_MAX_CHARS = 900
CHUNK_MAX_SECONDS = 75

_index_lock = threading.Lock()


def _prefixes(model: str):
    # nomic-embed-text is trained with task prefixes and ranks much better with them.
    if model.startswith("nomic-embed-text"):
        return "search_document: ", "search_query: "
    return "", ""


def build_chunks(segments: List[models.TranscriptSegment]) -> List[Dict[str, Any]]:
    """Consecutive windows of segments. Each window repeats the previous one's
    last segment, so a sentence cut at a boundary is still found whole."""
    chunks: List[Dict[str, Any]] = []
    window: List[models.TranscriptSegment] = []

    def flush():
        if window:
            chunks.append({
                "start_time": window[0].start_time,
                "end_time": window[-1].end_time,
                "text": " ".join(s.text.strip() for s in window),
            })

    for seg in segments:
        if not seg.text.strip():
            continue
        window.append(seg)
        chars = sum(len(s.text) for s in window)
        if chars >= CHUNK_MAX_CHARS or window[-1].end_time - window[0].start_time >= CHUNK_MAX_SECONDS:
            flush()
            window = window[-1:]
    if len(window) > 1 or not chunks:
        flush()
    return chunks


def index_meeting(db: Session, meeting_id: str) -> int:
    """(Re)build the search chunks of one meeting. Returns the chunk count."""
    segments = db.query(models.TranscriptSegment)\
                 .filter(models.TranscriptSegment.meeting_id == meeting_id)\
                 .order_by(models.TranscriptSegment.segment_index).all()
    chunks = build_chunks(segments)

    vectors: List[Optional[bytes]] = [None] * len(chunks)
    model = ""
    if chunks:
        doc_prefix, _ = _prefixes(OLLAMA_EMBED_MODEL)
        try:
            embedded = llm.embed([doc_prefix + c["text"] for c in chunks])
            vectors = [np.asarray(v, dtype=np.float32).tobytes() for v in embedded]
            model = OLLAMA_EMBED_MODEL
        except (LLMError, ValueError) as e:
            print(f"⚠️ Embedding skipped for {meeting_id} (keyword search only): {e}")

    db.query(models.TranscriptChunk).filter(models.TranscriptChunk.meeting_id == meeting_id).delete()
    for chunk, vector in zip(chunks, vectors):
        db.add(models.TranscriptChunk(meeting_id=meeting_id, embedding=vector, embed_model=model, **chunk))
    db.commit()
    return len(chunks)


def index_meeting_in_background(meeting_id: str) -> None:
    if not FULL_MODE:  # transcript-only edition: no Ollama, no search index
        return
    def run():
        with _index_lock:
            db = SessionLocal()
            try:
                count = index_meeting(db, meeting_id)
                print(f"🔎 Indexed {count} transcript chunks for search ({meeting_id})")
            except Exception as e:
                print(f"⚠️ Search indexing failed for {meeting_id}: {e}")
            finally:
                db.close()
    threading.Thread(target=run, daemon=True, name=f"index-{meeting_id[:8]}").start()


def ensure_indexed(db: Session) -> int:
    """Index meetings that have a transcript but no chunks, or chunks that were
    stored without embeddings (e.g. Ollama was down at the time)."""
    with _index_lock:
        with_segments = {m for (m,) in db.query(models.TranscriptSegment.meeting_id).distinct()}
        indexed = {m for (m,) in db.query(models.TranscriptChunk.meeting_id)
                   .filter(models.TranscriptChunk.embed_model == OLLAMA_EMBED_MODEL).distinct()}
        todo = sorted(with_segments - indexed)
        for meeting_id in todo:
            index_meeting(db, meeting_id)
        return len(todo)


def _keyword_scores(query: str, texts: List[str]) -> np.ndarray:
    terms = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 2]
    if not terms:
        return np.zeros(len(texts), dtype=np.float32)
    scores = []
    for text in texts:
        lower = text.lower()
        hits = sum(1 for t in terms if t in lower)
        scores.append(hits / len(terms) + (0.5 if query.lower() in lower else 0))
    return np.asarray(scores, dtype=np.float32)


def search(db: Session, query: str, limit: int = 12,
           meeting_id: Optional[str] = None, min_score: float = 0.35) -> List[Dict[str, Any]]:
    q = db.query(models.TranscriptChunk, models.Meeting)\
          .join(models.Meeting, models.Meeting.id == models.TranscriptChunk.meeting_id)\
          .filter(models.Meeting.deleted_at.is_(None))
    if meeting_id:
        q = q.filter(models.TranscriptChunk.meeting_id == meeting_id)
    rows = q.all()
    if not rows or not query.strip():
        return []

    texts = [chunk.text for chunk, _ in rows]
    keyword = _keyword_scores(query, texts)
    semantic = None
    embedded_rows = [i for i, (chunk, _) in enumerate(rows)
                     if chunk.embedding and chunk.embed_model == OLLAMA_EMBED_MODEL]
    if embedded_rows:
        try:
            _, query_prefix = _prefixes(OLLAMA_EMBED_MODEL)
            qv = np.asarray(llm.embed([query_prefix + query])[0], dtype=np.float32)
            matrix = np.stack([np.frombuffer(rows[i][0].embedding, dtype=np.float32) for i in embedded_rows])
            sims = matrix @ qv / (np.linalg.norm(matrix, axis=1) * np.linalg.norm(qv) + 1e-8)
            semantic = np.zeros(len(rows), dtype=np.float32)
            semantic[embedded_rows] = sims
        except (LLMError, ValueError) as e:
            print(f"⚠️ Semantic search unavailable, using keywords: {e}")

    if semantic is not None:
        # Cosine similarity carries the ranking; exact word matches get a nudge.
        scores = semantic + 0.08 * np.minimum(keyword, 1.5)
        mode = "semantic"
    else:
        scores = keyword
        mode = "keyword"
        min_score = 0.5

    order = np.argsort(-scores)
    hits = []
    for i in order:
        if scores[i] < min_score or len(hits) >= limit:
            break
        chunk, meeting = rows[i]
        hits.append({
            "meeting_id": meeting.id,
            "meeting_title": meeting.title,
            "meeting_date": meeting.meeting_date,
            "start_time": chunk.start_time,
            "end_time": chunk.end_time,
            "label": fmt_time(chunk.start_time),
            "text": chunk.text,
            "score": round(float(scores[i]), 3),
            "mode": mode,
        })
    return hits
