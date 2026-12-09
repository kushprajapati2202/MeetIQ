"""
Voice recognition: who is speaking, by name.

1. Diarization finds where each voice speaks ("turns") using a local pyannote
   segmentation model plus WeSpeaker voiceprints, run with sherpa-onnx. With a
   dual-channel recording only the call side is diarized; the microphone side
   is one voice, yours.
2. Diarization tends to split one person into several speakers, so each found
   speaker gets a voiceprint from its longest turns and speakers that sound
   alike are merged. Tiny leftovers are folded into the nearest voice.
3. Each transcript line goes to the speaker with the most turn time inside it.
4. Each speaker is compared with the voice library. A close match is named
   automatically; a weaker one is only suggested.
5. When the user names a speaker, that meeting's voiceprint is added to the
   person's samples, so they are recognised from then on, and other meetings'
   unnamed speakers are checked against the updated library.

Voiceprints never leave this machine. Deleting a person deletes their samples.
"""
import subprocess
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from sqlalchemy.orm import Session

from backend import models
from backend.config import VOICE_MODEL_PATH, VOICE_SEGMENTATION_PATH, VOICE_THREADS, FULL_MODE
from backend.database import SessionLocal
from backend.services.audio_service import get_ffmpeg_path

SAMPLE_RATE = 16000
CLUSTER_THRESHOLD = 0.7    # diarization clustering; higher = fewer speakers
MIN_TURN_SECONDS = 1.5     # shorter turns carry too little voice for a voiceprint
MAX_CLIP_SECONDS = 10.0    # longer turns are embedded from their middle part
TURNS_PER_SPEAKER = 12     # voiceprint = weighted mean of this many longest turns
# Measured on a real call: pieces of the same person score 0.88-0.94, different
# people on the same call 0.5-0.7 (same line and codec make everyone sound alike).
MERGE_SIMILARITY = 0.80    # two found speakers this alike are the same person
MIN_SPEAKER_SECONDS = 8.0  # smaller speakers are folded into the nearest voice...
FOLD_SIMILARITY = 0.65     # ...if at least this alike
# Naming from the library. Voiceprints taken from call audio share the call's
# own sound, so different people scored 0.70-0.88 alike and the wrong person
# often won by 0.01. Comparing them after removing the average voice of all
# speakers found so far (the shared part) separates people far better: in
# testing, different people dropped to ~0 similarity while the same person kept
# 0.5-0.85. Until there are COHORT_MIN voices to average, raw scores are used.
COHORT_MIN = 8
CENTERED = {"match": 0.40, "margin": 0.12, "suggest": 0.25}
RAW = {"match": 0.80, "margin": 0.05, "suggest": 0.68}
MATCH_MIN_SECONDS = 20.0   # less speech than this: only ever a suggestion

_extractor = None
_extractor_lock = threading.Lock()
_diarizer = None
_diarizer_lock = threading.Lock()
_meeting_locks: Dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_jobs: Dict[str, Dict] = {}
# One meeting at a time: each run holds the whole meeting's audio in memory.
_pool = None


def _executor():
    global _pool
    if _pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voices")
    return _pool


def available() -> bool:
    return VOICE_MODEL_PATH.is_file() and VOICE_SEGMENTATION_PATH.is_file()


def _get_extractor():
    global _extractor
    with _extractor_lock:
        if _extractor is None:
            import sherpa_onnx
            config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(VOICE_MODEL_PATH), num_threads=min(4, VOICE_THREADS), provider="cpu")
            _extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
        return _extractor


def _meeting_lock(meeting_id: str) -> threading.Lock:
    with _locks_guard:
        return _meeting_locks.setdefault(meeting_id, threading.Lock())


def _normalise(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v) + 1e-9)


def _to_blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def _from_blob(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)


def embed(samples: np.ndarray) -> np.ndarray:
    """Voiceprint of 16 kHz mono float samples."""
    extractor = _get_extractor()
    with _extractor_lock:  # the extractor isn't documented as thread-safe
        stream = extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        stream.input_finished()
        return _normalise(np.asarray(extractor.compute(stream), dtype=np.float32))


# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------
def _decode(path: str, channels: int) -> Optional[np.ndarray]:
    """int16 samples, shape (N, channels)."""
    cmd = [get_ffmpeg_path(), "-v", "error", "-i", path, "-vn", "-ac", str(channels),
           "-ar", str(SAMPLE_RATE), "-f", "s16le", "-acodec", "pcm_s16le", "-"]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0 or not res.stdout:
        return None
    pcm = np.frombuffer(res.stdout, dtype=np.int16)
    return pcm[: len(pcm) // channels * channels].reshape(-1, channels)


class MeetingAudio:
    """The meeting's audio by channel: 'left' (microphone) and 'right' (call) for
    a dual-channel recording, otherwise the cleaned mono track as 'mix'."""

    def __init__(self, rec: models.Recording):
        self.dual = rec.channel_layout == "dual" and Path(rec.file_path).is_file()
        self.pcm = None
        if self.dual:
            self.pcm = _decode(rec.file_path, 2)
            if self.pcm is None:
                self.dual = False
        if not self.dual:
            source = rec.audio_path if rec.audio_path and Path(rec.audio_path).is_file() else rec.file_path
            self.pcm = _decode(source, 1)
        if self.pcm is None:
            raise RuntimeError("Could not read the meeting's audio")

    def channel(self, channel: str) -> np.ndarray:
        return self.clip(0, len(self.pcm) / SAMPLE_RATE, channel)

    def clip(self, start: float, end: float, channel: str) -> np.ndarray:
        a, b = int(max(0, start) * SAMPLE_RATE), int(end * SAMPLE_RATE)
        part = self.pcm[a:b].astype(np.float32) / 32768.0
        if not self.dual:
            return part[:, 0]
        if channel == "left":
            return part[:, 0]
        if channel == "right":
            return part[:, 1]
        return part.mean(axis=1)


def channel_of(seg: models.TranscriptSegment, dual: bool) -> str:
    if dual and seg.speaker == "me":
        return "left"
    if dual and seg.speaker == "them":
        return "right"
    return "mix"


# ---------------------------------------------------------------------------
# Finding the speakers
# ---------------------------------------------------------------------------
def _get_diarizer():
    global _diarizer
    if _diarizer is None:
        import sherpa_onnx
        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(VOICE_SEGMENTATION_PATH)),
                num_threads=VOICE_THREADS),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(VOICE_MODEL_PATH), num_threads=VOICE_THREADS),
            clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=CLUSTER_THRESHOLD),
            min_duration_on=0.3, min_duration_off=0.5)
        _diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
    return _diarizer


def _diarize_worker(samples: np.ndarray, conn) -> None:
    """Runs in a child process: sends ("progress", done, total) messages, then
    ("result", turns) or ("error", message)."""
    def report(done, total):
        conn.send(("progress", int(done), int(total)))
        return 0

    try:
        result = _get_diarizer().process(samples, callback=report).sort_by_start_time()
        conn.send(("result", [(r.start, r.end, r.speaker) for r in result]))
    except Exception as e:
        conn.send(("error", repr(e)))
    finally:
        conn.close()


def diarize(samples: np.ndarray, progress: Optional[Callable[[int, int], None]] = None
            ) -> List[Tuple[float, float, int]]:
    """(start, end, speaker) turns of 16 kHz mono float samples.

    sherpa-onnx holds the GIL for the whole of process(), which for a long
    meeting froze every request to the server for minutes. So it runs in a
    child process, and this thread only waits on a pipe."""
    import multiprocessing as mp
    ctx = mp.get_context("spawn")  # no fork: the server has threads and open DB handles
    with _diarizer_lock:  # one run at a time; each is CPU-bound anyway
        recv, send = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=_diarize_worker, args=(samples, send), daemon=True, name="diarize")
        proc.start()
        send.close()
        try:
            while True:
                try:
                    msg = recv.recv()
                except EOFError:
                    proc.join(5)
                    raise RuntimeError(f"Speaker diarization stopped unexpectedly (exit code {proc.exitcode})")
                if msg[0] == "progress":
                    if progress:
                        progress(msg[1], msg[2])
                elif msg[0] == "result":
                    return msg[1]
                else:
                    raise RuntimeError(f"Speaker diarization failed: {msg[1]}")
        finally:
            recv.close()
            proc.join(5)
            if proc.is_alive():
                proc.kill()


class _Voice:
    """One speaker of the meeting: their turns and voiceprint."""

    def __init__(self, side: str):
        self.side = side
        self.turns: List[Tuple[float, float]] = []
        self.total: Optional[np.ndarray] = None

    @property
    def centroid(self) -> np.ndarray:
        return _normalise(self.total)

    @property
    def seconds(self) -> float:
        """Speaking time; overlapping turns are counted once."""
        total, reach = 0.0, 0.0
        for s, e in sorted(self.turns):
            if e > reach:
                total += e - max(s, reach)
                reach = e
        return total

    @property
    def first(self) -> float:
        return min(s for s, _ in self.turns)

    def longest_turn(self) -> Tuple[float, float]:
        return max(self.turns, key=lambda t: t[1] - t[0])

    def fingerprint(self, audio: "MeetingAudio") -> None:
        """Voiceprint from the longest turns, weighted by length."""
        total = None
        longest = sorted(self.turns, key=lambda t: t[0] - t[1])[:TURNS_PER_SPEAKER]
        for start, end in longest:
            if end - start < MIN_TURN_SECONDS:
                break
            if end - start > MAX_CLIP_SECONDS:  # the middle is least likely to overlap a neighbour
                mid = (start + end) / 2
                start, end = mid - MAX_CLIP_SECONDS / 2, mid + MAX_CLIP_SECONDS / 2
            samples = audio.clip(start, end, self.side)
            if len(samples) < SAMPLE_RATE:
                continue
            vec = embed(samples) * (end - start)
            total = vec if total is None else total + vec
        self.total = total

    def absorb(self, other: "_Voice") -> None:
        self.turns += other.turns
        if other.total is not None:
            self.total = other.total if self.total is None else self.total + other.total


def _merge_voices(voices: List[_Voice]) -> List[_Voice]:
    """Merge speakers that sound alike, then fold small ones into the nearest voice."""
    known = [v for v in voices if v.total is not None]
    merged = True
    while merged and len(known) > 1:
        merged = False
        best, pair = -1.0, None
        for i in range(len(known)):
            for j in range(i + 1, len(known)):
                s = float(known[i].centroid @ known[j].centroid)
                if s > best:
                    best, pair = s, (i, j)
        if pair and best >= MERGE_SIMILARITY:
            known[pair[0]].absorb(known.pop(pair[1]))
            merged = True

    big = [v for v in known if v.seconds >= MIN_SPEAKER_SECONDS] or known
    for v in voices:
        if v in big:
            continue
        if v.total is not None and big:
            sims = [float(b.centroid @ v.centroid) for b in big]
            if max(sims) >= FOLD_SIMILARITY:
                big[int(np.argmax(sims))].absorb(v)
                continue
            if v.seconds >= MIN_TURN_SECONDS * 2:
                big.append(v)  # a short but distinct voice: keep it
        # Otherwise too little to go on: its lines take a neighbour's speaker.
    return big


def _find_voices(audio: "MeetingAudio", segments: List[models.TranscriptSegment],
                 progress: Optional[Callable[[int, int], None]]) -> List[_Voice]:
    voices: List[_Voice] = []
    if audio.dual:
        # Microphone: you. Call: everyone else, diarized.
        mine = _Voice("left")
        mine.turns = [(s.start_time, s.end_time) for s in segments if s.speaker == "me"]
        if mine.turns:
            mine.fingerprint(audio)
            voices.append(mine)
        side = "right"
    else:
        side = "mix"
    found: Dict[int, _Voice] = {}
    for start, end, k in diarize(audio.channel(side), progress):
        found.setdefault(k, _Voice(side)).turns.append((start, end))
    for v in found.values():
        v.fingerprint(audio)
    return voices + _merge_voices(list(found.values()))


def _line_owners(segments: List[models.TranscriptSegment], voices: List[_Voice], dual: bool) -> Dict[int, int]:
    """Transcript line index -> voice index, by the most turn time inside the line."""
    turns = [(s, e, n) for n, v in enumerate(voices) for s, e in v.turns]
    if not turns:
        return {}
    starts = np.array([t[0] for t in turns])
    ends = np.array([t[1] for t in turns])
    owner_of = np.array([t[2] for t in turns])
    sides = [v.side for v in voices]
    owners: Dict[int, int] = {}
    for i, seg in enumerate(segments):
        side = channel_of(seg, dual)
        if side == "left":
            mic = [n for n, s in enumerate(sides) if s == "left"]
            if mic:
                owners[i] = mic[0]
            continue
        overlap = np.clip(np.minimum(ends, seg.end_time) - np.maximum(starts, seg.start_time), 0, None)
        if side == "right":
            overlap = overlap * np.array([sides[n] == "right" for n in owner_of])
        if overlap.max() <= 0:
            continue
        per_voice = np.bincount(owner_of, weights=overlap, minlength=len(voices))
        owners[i] = int(np.argmax(per_voice))
    return owners


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------
def person_centroids(db: Session) -> Dict[str, np.ndarray]:
    sums: Dict[str, np.ndarray] = {}
    for sample in db.query(models.VoiceSample).all():
        w = max(sample.seconds, 1.0) ** 0.5  # long samples count more, but not overwhelmingly
        vec = _from_blob(sample.embedding) * w
        sums[sample.person_id] = vec if sample.person_id not in sums else sums[sample.person_id] + vec
    return {pid: _normalise(v) for pid, v in sums.items()}


def cohort_mean(db: Session) -> Optional[np.ndarray]:
    """Average voiceprint of every speaker found so far: what all voices (and the
    call audio they travel through) have in common."""
    vecs = [_from_blob(c) for (c,) in db.query(models.MeetingSpeaker.centroid).all()]
    return np.mean(vecs, axis=0) if len(vecs) >= COHORT_MIN else None


def _match_meeting(db: Session, speakers: List[models.MeetingSpeaker],
                   library: Optional[Dict[str, np.ndarray]] = None,
                   mean: Optional[np.ndarray] = None, use_mean: bool = False) -> None:
    """Name the meeting's unconfirmed speakers from the library.

    A speaker is named automatically only when the match is clear: their best
    person scores at least "match", leads the next person by "margin", isn't
    already someone else in this meeting, and there is enough speech to trust the
    voiceprint. Anything less is shown as a suggestion ("Is it X?") instead of a
    name, since a wrong name is worse than "Speaker 2"."""
    library = person_centroids(db) if library is None else library
    if not use_mean:
        mean = cohort_mean(db)
    limits = RAW if mean is None else CENTERED
    view = (lambda v: v) if mean is None else (lambda v: _normalise(v - mean))
    library = {pid: view(v) for pid, v in library.items()}
    taken = {s.person_id for s in speakers if s.confirmed and s.person_id}
    open_speakers = [s for s in speakers if not s.confirmed]
    for s in open_speakers:
        s.person_id, s.match_score, s.suggested_person_id, s.suggested_score = None, None, None, None
    if not library or not open_speakers:
        return
    ranked = {}
    for s in open_speakers:
        c = view(_from_blob(s.centroid))
        ranked[s.id] = sorted(((float(c @ pc), pid) for pid, pc in library.items()
                               if pid != s.rejected_person_id), reverse=True)
    # Clearest matches claim their person first.
    def lead(s):
        r = ranked[s.id]
        return (r[0][0] - (r[1][0] if len(r) > 1 else 0.0)) if r else -1.0
    for s in sorted(open_speakers, key=lead, reverse=True):
        r = ranked[s.id]
        if not r or r[0][0] < limits["suggest"]:
            continue
        best, pid = r[0]
        clear = (best >= limits["match"] and lead(s) >= limits["margin"]
                 and (s.seconds or 0) >= MATCH_MIN_SECONDS and pid not in taken)
        if clear:
            s.person_id, s.match_score = pid, round(best, 3)
            taken.add(pid)
        else:
            s.suggested_person_id, s.suggested_score = pid, round(best, 3)


def learn(db: Session, speaker: models.MeetingSpeaker, person: models.Person) -> None:
    """Add (or refresh) this meeting's voiceprint to the person's samples."""
    db.query(models.VoiceSample).filter(models.VoiceSample.person_id == person.id,
                                        models.VoiceSample.meeting_id == speaker.meeting_id).delete()
    others = db.query(models.MeetingSpeaker).filter(
        models.MeetingSpeaker.meeting_id == speaker.meeting_id,
        models.MeetingSpeaker.person_id == person.id,
        models.MeetingSpeaker.id != speaker.id).all()
    vectors = [(_from_blob(speaker.centroid), speaker.seconds)] + \
              [(_from_blob(o.centroid), o.seconds) for o in others if o.confirmed]
    mean = _normalise(sum(v * max(w, 1.0) for v, w in vectors))
    db.add(models.VoiceSample(person_id=person.id, meeting_id=speaker.meeting_id,
                              embedding=_to_blob(mean), seconds=sum(w for _, w in vectors)))


def rematch_all(db: Session) -> int:
    """Re-check every meeting's unconfirmed speakers against the library.
    Returns how many speakers are now named."""
    library = person_centroids(db)
    mean = cohort_mean(db)
    by_meeting: Dict[str, List[models.MeetingSpeaker]] = {}
    for s in db.query(models.MeetingSpeaker).all():
        by_meeting.setdefault(s.meeting_id, []).append(s)
    for speakers in by_meeting.values():
        _match_meeting(db, speakers, library, mean, use_mean=True)
    db.commit()
    return sum(1 for ss in by_meeting.values() for s in ss if s.person_id and not s.confirmed)


def get_or_create_person(db: Session, name: str) -> models.Person:
    name = " ".join(name.split())[:80]
    if not name:
        raise ValueError("A name is required")
    person = db.query(models.Person).filter(models.Person.name.ilike(name)).first()
    if not person:
        person = models.Person(name=name)
        db.add(person)
        db.flush()
    return person


def assign(db: Session, speaker: models.MeetingSpeaker, person: models.Person) -> None:
    # Another voice in this meeting was auto-named as this person: that was a guess.
    for other in db.query(models.MeetingSpeaker).filter(
            models.MeetingSpeaker.meeting_id == speaker.meeting_id,
            models.MeetingSpeaker.person_id == person.id,
            models.MeetingSpeaker.id != speaker.id,
            models.MeetingSpeaker.confirmed == 0).all():
        other.person_id, other.match_score = None, None
    speaker.person_id = person.id
    speaker.confirmed = 1
    speaker.match_score = None
    speaker.suggested_person_id = speaker.suggested_score = None
    speaker.rejected_person_id = None
    db.flush()
    learn(db, speaker, person)
    db.flush()
    rematch_all(db)


def unassign(db: Session, speaker: models.MeetingSpeaker) -> None:
    """'This isn't them': forget this meeting's sample and don't match them again here."""
    if speaker.person_id:
        if speaker.confirmed:
            db.query(models.VoiceSample).filter(
                models.VoiceSample.person_id == speaker.person_id,
                models.VoiceSample.meeting_id == speaker.meeting_id).delete()
        speaker.rejected_person_id = speaker.person_id
    speaker.person_id = None
    speaker.confirmed = 0
    speaker.match_score = None
    db.flush()
    rematch_all(db)


def delete_person(db: Session, person: models.Person) -> None:
    for s in db.query(models.MeetingSpeaker).filter(models.MeetingSpeaker.person_id == person.id).all():
        s.person_id, s.confirmed, s.match_score = None, 0, None
    for s in db.query(models.MeetingSpeaker).filter(models.MeetingSpeaker.suggested_person_id == person.id).all():
        s.suggested_person_id = s.suggested_score = None
    db.delete(person)
    db.flush()
    rematch_all(db)


# ---------------------------------------------------------------------------
# Identification
# ---------------------------------------------------------------------------
def identify(db: Session, meeting_id: str, progress: Optional[Callable[[int, int], None]] = None) -> int:
    """Find and name the meeting's speakers. Returns the number of speakers.
    Replaces an earlier identification of the same meeting; names the user
    gave are kept in the library, so the same voices are named again."""
    if not available():
        raise RuntimeError(f"Voice model not found at {VOICE_MODEL_PATH}")
    meeting = db.get(models.Meeting, meeting_id)
    rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
    segments = db.query(models.TranscriptSegment)\
                 .filter(models.TranscriptSegment.meeting_id == meeting_id)\
                 .order_by(models.TranscriptSegment.start_time).all()
    if not meeting or not rec or not segments:
        return 0

    audio = MeetingAudio(rec)
    voices = [v for v in _find_voices(audio, segments, progress) if v.turns and v.total is not None]
    owners = _line_owners(segments, voices, audio.dual)
    channels = {seg.id: channel_of(seg, audio.dual) for seg in segments}
    # Order speakers by first appearance, so "Speaker 1" talks first.
    order = sorted(range(len(voices)), key=lambda n: voices[n].first)

    with _meeting_lock(meeting_id):
        db.query(models.MeetingSpeaker).filter(models.MeetingSpeaker.meeting_id == meeting_id).delete()
        for seg in segments:
            seg.voice_speaker_id = None
        db.flush()

        rows: Dict[int, models.MeetingSpeaker] = {}
        for label, n in enumerate(order, start=1):
            v = voices[n]
            s0, s1 = v.longest_turn()
            rows[n] = models.MeetingSpeaker(
                meeting_id=meeting_id, label_index=label, centroid=_to_blob(v.centroid),
                seconds=round(v.seconds, 1), line_count=0,
                sample_start=s0, sample_end=min(s1, s0 + 12.0), channel=v.side,
            )
            db.add(rows[n])
        db.flush()
        owner: Dict[int, models.MeetingSpeaker] = {i: rows[n] for i, n in owners.items()}
        for row in owner.values():
            row.line_count += 1
        rows = list(rows.values())

        # Short lines: take the speaker of the nearest line on the same side.
        for i, seg in enumerate(segments):
            if i in owner:
                continue
            side = channels[seg.id]
            nearest = None
            for dist in range(1, 6):
                for j in (i - dist, i + dist):
                    if 0 <= j < len(segments) and j in owner and (side == "mix" or channels[segments[j].id] == side):
                        nearest = owner[j]
                        break
                if nearest:
                    break
            if nearest:
                owner[i] = nearest
                nearest.line_count += 1
        for i, row in owner.items():
            segments[i].voice_speaker_id = row.id

        _match_meeting(db, rows)

        # Your own microphone: when you gave your name and your voice isn't in
        # the library yet, it is learned from this recording.
        if audio.dual and meeting.host_name:
            mic = [r for r in rows if r.channel == "left"]
            if len(mic) == 1 and not mic[0].person_id:
                person = get_or_create_person(db, meeting.host_name)
                mic[0].person_id, mic[0].confirmed = person.id, 1
                db.flush()
                learn(db, mic[0], person)
        db.flush()
        from backend.services.people_service import sync_participants
        sync_participants(db, meeting_id)
        db.commit()
    print(f"🗣️ Identified {len(rows)} speakers in {meeting_id} "
          f"({sum(1 for r in rows if r.person_id)} named)")
    return len(rows)


def job_status(meeting_id: str) -> Optional[Dict]:
    job = _jobs.get(meeting_id)
    return dict(job) if job else None


def identify_in_background(meeting_id: str) -> None:
    if not FULL_MODE or not available():
        return
    if (_jobs.get(meeting_id) or {}).get("stage") in ("queued", "running"):
        return
    _jobs[meeting_id] = {"stage": "queued", "done": 0, "total": 0, "error": None}

    def run():
        _jobs[meeting_id].update(stage="running")
        db = SessionLocal()
        try:
            identify(db, meeting_id, lambda d, t: _jobs[meeting_id].update(done=d, total=t))
            _jobs[meeting_id].update(stage="done")
        except Exception as e:
            print(f"⚠️ Voice identification failed for {meeting_id}: {e}")
            _jobs[meeting_id].update(stage="error", error=str(e))
        finally:
            db.close()

    _executor().submit(run)


def ensure_identified(db: Session, meeting_id: str) -> None:
    """Before writing minutes: if voices are being found right now, wait for it so
    the minutes can use names. Never starts a run itself: for a long meeting that
    would hold the minutes up for many minutes."""
    import time
    while (_jobs.get(meeting_id) or {}).get("stage") in ("queued", "running"):
        time.sleep(1)


def speaker_names(db: Session, meeting_id: str) -> Dict[str, str]:
    """MeetingSpeaker id -> display name ("Priya" or "Speaker 2")."""
    out = {}
    for s in db.query(models.MeetingSpeaker).filter(models.MeetingSpeaker.meeting_id == meeting_id).all():
        out[s.id] = s.person.name if s.person else f"Speaker {s.label_index}"
    return out


def is_busy(meeting_id: str) -> bool:
    return (_jobs.get(meeting_id) or {}).get("stage") in ("queued", "running")
