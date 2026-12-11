import os
import re
import time
import shutil
import tempfile
import subprocess
import math
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor
from typing import List, Dict, Any, Tuple, Optional

from backend.services.glossary import whisper_prompt_terms
from backend.config import (
    STT_MODEL_SIZE,
    STT_FALLBACK_MODEL_SIZE,
    STT_BEAM_SIZE,
    STT_WORKERS,
    STT_THREADS_PER_WORKER,
    STT_CHUNK_SECONDS,
    STT_PARALLEL_MIN_SECONDS,
    STT_WORD_TIMESTAMPS,
    STT_COMPUTE_TYPE,
)

# Per-process model cache so repeated calls (and every chunk handled by the same
# pool worker) reuse one loaded model instead of paying the load cost each time.
_MODEL_CACHE: Dict[Tuple[str, int], Any] = {}

INITIAL_PROMPT = "Meeting discussion points, decisions, requirements, action items, tech terms."


def _initial_prompt(names: str = "") -> str:
    """The base prompt plus participant names and glossary terms, which steer
    Whisper to their spelling."""
    prompt = INITIAL_PROMPT
    if names.strip():
        prompt += f" Participants: {names.strip()[:200]}."
    terms = whisper_prompt_terms()
    return f"{prompt} Terms: {terms}." if terms else prompt


def _get_model(model_size: str, cpu_threads: int):
    key = (model_size, cpu_threads)
    if key not in _MODEL_CACHE:
        from faster_whisper import WhisperModel
        _MODEL_CACHE[key] = WhisperModel(
            model_size,
            device="cpu",
            compute_type=STT_COMPUTE_TYPE,
            cpu_threads=cpu_threads,
            num_workers=1,
        )
    return _MODEL_CACHE[key]


def _pool_context():
    """forkserver forks children from a clean, single-threaded template process:
    unlike spawn it never re-imports the caller's __main__, and unlike fork it
    doesn't inherit the web server's threads and locks."""
    for method in ("forkserver", "fork", "spawn"):
        try:
            return mp.get_context(method)
        except ValueError:
            continue
    return mp.get_context()


def _ffmpeg_bin() -> str:
    from backend.services.audio_service import get_ffmpeg_path
    return get_ffmpeg_path()


def _probe_duration(path: str) -> float:
    """Duration in seconds. Reads the WAV header directly when possible (instant),
    otherwise falls back to ffprobe/ffmpeg."""
    try:
        import wave
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        pass

    ffprobe = _ffmpeg_bin().replace("ffmpeg", "ffprobe")
    for cmd in (
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
    ):
        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if res.returncode == 0 and res.stdout.strip():
                return float(res.stdout.strip())
        except Exception:
            continue
    return 0.0


def _detect_silences(path: str, noise_db: int = -32, min_dur: float = 0.4) -> List[Tuple[float, float]]:
    """One streaming ffmpeg pass to locate silent stretches, used to place chunk
    boundaries where nobody is talking so no word gets cut in half."""
    cmd = [
        _ffmpeg_bin(), "-nostdin", "-hide_banner", "-i", path,
        "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}",
        "-f", "null", "-",
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    except Exception as e:
        print(f"⚠️ silencedetect unavailable ({e}); using fixed-length chunk boundaries.")
        return []

    silences: List[Tuple[float, float]] = []
    pending: Optional[float] = None
    for line in res.stderr.splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        if m:
            pending = float(m.group(1))
            continue
        m = re.search(r"silence_end:\s*(-?[\d.]+)", line)
        if m and pending is not None:
            end = float(m.group(1))
            if end > pending:
                silences.append((pending, end))
            pending = None
    return silences


def _plan_chunks(path: str, duration: float, chunk_seconds: int, workers: int) -> List[Tuple[float, float]]:
    """Split [0, duration) into ~chunk_seconds pieces, snapping each cut into the
    nearest silence so segments never straddle a boundary."""
    MIN_CHUNK = 120.0

    n_chunks = max(1, math.ceil(duration / float(chunk_seconds)))
    # If the file is long enough to parallelise but ceil() gave fewer chunks than
    # we have workers, split finer so no worker sits idle.
    if n_chunks < workers:
        n_chunks = max(n_chunks, min(workers, int(duration // MIN_CHUNK)))
    if n_chunks <= 1:
        return [(0.0, duration)]

    step = duration / n_chunks
    targets = [step * i for i in range(1, n_chunks)]

    silences = _detect_silences(path)
    window = min(90.0, step / 2.0)  # how far a cut may drift to find quiet

    cuts: List[float] = []
    for t in targets:
        best, best_dist = t, window
        for s_start, s_end in silences:
            mid = (s_start + s_end) / 2.0
            dist = abs(mid - t)
            if dist < best_dist:
                best, best_dist = mid, dist
        # keep cuts strictly increasing and never degenerate
        if cuts and best <= cuts[-1] + 1.0:
            best = t
        cuts.append(best)

    bounds = [0.0] + cuts + [duration]
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1) if bounds[i + 1] - bounds[i] > 0.05]


def _slice_audio(src: str, start: float, end: float, dst: str) -> bool:
    cmd = [
        _ffmpeg_bin(), "-nostdin", "-hide_banner", "-y",
        "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", src,
        "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", dst,
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    return res.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 44


def _run_whisper(audio_path: str, model_size: str, cpu_threads: int,
                 beam_size: int, word_timestamps: bool, use_vad: bool,
                 names: str = "", prompt: Optional[str] = None) -> List[Dict[str, Any]]:
    """Transcribe one file and return raw (un-offset) segment dicts. `prompt`
    replaces the meeting prompt (Rio's spoken questions use their own)."""
    model = _get_model(model_size, cpu_threads)

    kwargs: Dict[str, Any] = dict(
        beam_size=beam_size,
        word_timestamps=word_timestamps,
        # Chunks are transcribed independently, and disabling the text carry-over
        # also stops Whisper's repetition loops, which are a major source of
        # runaway decode time on long recordings.
        condition_on_previous_text=False,
        initial_prompt=prompt if prompt is not None else _initial_prompt(names),
    )
    if use_vad:
        kwargs["vad_filter"] = True
        kwargs["vad_parameters"] = dict(min_silence_duration_ms=400)

    segments, _info = model.transcribe(audio_path, **kwargs)

    out: List[Dict[str, Any]] = []
    for segment in segments:
        text_str = segment.text.strip()
        if not text_str:
            continue
        words_list = []
        if word_timestamps and getattr(segment, "words", None):
            for w in segment.words:
                w_str = w.word.strip()
                if w_str:
                    words_list.append({
                        "word": w_str,
                        "start": round(w.start, 2),
                        "end": round(w.end, 2),
                    })
        out.append({
            "start_time": round(segment.start, 2),
            "end_time": round(segment.end, 2),
            "text": text_str,
            "confidence": round(float(segment.avg_logprob or 0.95), 2),
            "words": words_list,
        })
    return out


def _shift(segments: List[Dict[str, Any]], offset: float) -> List[Dict[str, Any]]:
    if not offset:
        return segments
    for s in segments:
        s["start_time"] = round(s["start_time"] + offset, 2)
        s["end_time"] = round(s["end_time"] + offset, 2)
        for w in s["words"]:
            w["start"] = round(w["start"] + offset, 2)
            w["end"] = round(w["end"] + offset, 2)
    return segments


def _chunk_worker(job: Tuple[int, str, float, float, str, int, int, bool, str]) -> Tuple[int, List[Dict[str, Any]]]:
    """Runs inside a pool process: slice the chunk out, transcribe it, shift timestamps."""
    idx, src, start, end, model_size, cpu_threads, beam_size, word_timestamps, names = job
    tmp_dir = tempfile.mkdtemp(prefix=f"stt_chunk_{idx}_")
    tmp_wav = os.path.join(tmp_dir, "chunk.wav")
    try:
        if not _slice_audio(src, start, end, tmp_wav):
            print(f"⚠️ Chunk {idx} could not be sliced; skipping.")
            return idx, []
        t0 = time.time()
        segs = _run_whisper(tmp_wav, model_size, cpu_threads, beam_size, word_timestamps, use_vad=True,
                            names=names)
        print(f"   ✅ chunk {idx} [{start:7.1f}s → {end:7.1f}s] "
              f"{len(segs):4d} segments in {time.time() - t0:6.1f}s")
        return idx, _shift(segs, start)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _finalize(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    segments.sort(key=lambda s: (s["start_time"], s["end_time"]))
    for i, s in enumerate(segments):
        s["segment_index"] = i + 1
    return segments


def transcribe_audio(audio_path: str, meeting_title: str = "Meeting",
                     model_size: str = None, names: str = "",
                     on_progress=None) -> List[Dict[str, Any]]:
    """
    Transcribe audio with word-level timestamps. on_progress(done, total) is
    called as parts of a long recording finish.

    Long recordings are cut at silence boundaries and transcribed by a pool of
    worker processes in parallel, which is what makes multi-hour meetings finish
    in minutes instead of hours on CPU.
    """
    model_size = model_size or STT_MODEL_SIZE
    beam_size = STT_BEAM_SIZE
    word_timestamps = STT_WORD_TIMESTAMPS
    started = time.time()

    duration = _probe_duration(audio_path)
    workers = max(1, STT_WORKERS)
    threads = max(1, STT_THREADS_PER_WORKER)

    try:
        if duration >= STT_PARALLEL_MIN_SECONDS and workers > 1:
            chunks = _plan_chunks(audio_path, duration, STT_CHUNK_SECONDS, workers)
            print(f"🎙️ Whisper ({model_size}, beam={beam_size}) on {duration/60:.1f} min of audio: "
                  f"{len(chunks)} chunks × {workers} workers × {threads} threads")

            jobs = [
                (i, audio_path, start, end, model_size, threads, beam_size, word_timestamps, names)
                for i, (start, end) in enumerate(chunks)
            ]
            collected: List[Dict[str, Any]] = []
            with ProcessPoolExecutor(max_workers=min(workers, len(jobs)),
                                     mp_context=_pool_context()) as pool:
                for done, (_idx, segs) in enumerate(pool.map(_chunk_worker, jobs), start=1):
                    collected.extend(segs)
                    if on_progress:
                        on_progress(done, len(jobs))

            results = _finalize(collected)
            if results:
                elapsed = time.time() - started
                print(f"✅ STT extracted {len(results)} segments in {elapsed:.1f}s "
                      f"({duration / max(elapsed, 0.001):.1f}× realtime)")
                return results
            print("⚠️ Parallel pass produced nothing; falling back to single-pass.")
        else:
            print(f"🎙️ Whisper ({model_size}, beam={beam_size}) single-pass on "
                  f"{duration/60:.1f} min of audio ({threads * workers} threads)")

        # Single-pass path (short files, or parallel pass came back empty)
        results = _run_whisper(audio_path, model_size, threads * workers,
                               beam_size, word_timestamps, use_vad=True, names=names)
        if not results:
            print("⚠️ Retrying fallback without VAD filter...")
            results = _run_whisper(audio_path, model_size, threads * workers,
                                   beam_size, word_timestamps, use_vad=False, names=names)
        if results:
            elapsed = time.time() - started
            print(f"✅ STT extracted {len(results)} segments in {elapsed:.1f}s")
            return _finalize(results)

    except Exception as e:
        print(f"faster-whisper note ({model_size}): {e}")
        try:
            results = _run_whisper(audio_path, STT_FALLBACK_MODEL_SIZE, threads * workers,
                                   beam_size, word_timestamps, use_vad=False, names=names)
            if results:
                return _finalize(results)
        except Exception as ex:
            print(f"Whisper {STT_FALLBACK_MODEL_SIZE} note: {ex}")
            # Whisper itself is broken (e.g. a package version it can't use). Say so,
            # rather than saving a transcript that claims the meeting was silent.
            raise RuntimeError(f"Whisper could not run: {ex}") from ex

    return [
        {
            "segment_index": 1,
            "start_time": 0.0,
            "end_time": 5.0,
            "text": "[Audio recorded. No spoken speech detected in audio file.]",
            "confidence": 0.9,
            "words": []
        }
    ]


def transcribe_utterance(audio_path: str, model_size: str, cpu_threads: int, beam_size: int,
                         prompt: str) -> Dict[str, Any]:
    """One short spoken sentence (already cut by the browser's voice detection).
    Returns {"text", "confidence" 0..1, "unclear"}: unclear when Whisper was
    guessing, so the assistant can ask again instead of answering nonsense."""
    model = _get_model(model_size, cpu_threads)
    segments, _info = model.transcribe(
        audio_path,
        language="en",
        beam_size=beam_size,
        initial_prompt=prompt,
        condition_on_previous_text=False,
        without_timestamps=True,
        # No VAD: the clip is already one utterance, and VAD trims soft first words.
        vad_filter=False,
    )
    texts, logprobs = [], []
    for s in segments:
        # Whisper's own "this was silence" rule.
        if s.no_speech_prob > 0.6 and s.avg_logprob < -1.0:
            continue
        if s.text.strip():
            texts.append(s.text.strip())
            logprobs.append(s.avg_logprob)
            if s.compression_ratio > 2.4:  # repetition loop
                logprobs[-1] = min(logprobs[-1], -1.5)
    if not texts:
        return {"text": "", "confidence": 0.0, "unclear": False}
    confidence = math.exp(sum(logprobs) / len(logprobs))
    return {"text": " ".join(texts), "confidence": round(confidence, 3), "unclear": confidence < 0.45}
