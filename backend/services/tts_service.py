"""
Rio's voice: Piper neural text-to-speech (sherpa-onnx), streamed.

The answer is cut into phrases while the model is still writing it; each phrase
is synthesised on a worker thread and sent to the browser as an "audio" event
right away, so Rio starts talking about as soon as the first words exist
("Sure," is ready in ~0.1 s; later sentences synthesise ~6x faster than they
play). The browser plays the audio and shows each phrase's text as it is spoken.
"""
import base64
import queue
import re
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import numpy as np

from backend.config import RIO_TTS_MODEL_DIR, RIO_TTS_THREADS

WEB_SEARCH_FILLER = "Let me look that up."

_tts = None
_lock = threading.Lock()


def available() -> bool:
    d = Path(RIO_TTS_MODEL_DIR)
    return d.is_dir() and any(d.glob("*.onnx"))


def _get_tts():
    global _tts
    if _tts is None:
        import sherpa_onnx
        d = Path(RIO_TTS_MODEL_DIR)
        model = next(p for p in d.glob("*.onnx"))
        _tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(model), tokens=str(d / "tokens.txt"), data_dir=str(d / "espeak-ng-data")),
                num_threads=RIO_TTS_THREADS,
            ),
        ))
    return _tts


def speakable(text: str) -> str:
    text = re.sub(r"```[\s\S]*?```", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "the link", text)
    text = re.sub(r"[*_#`>|~]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def synth(text: str, speed: float = 1.0) -> Tuple[bytes, int]:
    """16-bit mono PCM and its sample rate."""
    with _lock:
        audio = _get_tts().generate(text, sid=0, speed=max(0.5, min(2.0, speed)))
    samples = np.clip(np.asarray(audio.samples, dtype=np.float32), -1, 1)
    return (samples * 32767).astype(np.int16).tobytes(), audio.sample_rate


def wav_bytes(text: str, speed: float = 1.0) -> bytes:
    import io
    import wave
    pcm, rate = synth(speakable(text), speed)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", text))


class PhraseSplitter:
    """Cuts streamed text into speakable phrases: the first at its first phrase
    break (so "Sure," is said at once) or after 8 words; then whole sentences,
    with overlong ones broken at a comma."""

    def __init__(self):
        self.buffer = ""
        self.started = False

    def push(self, text: str) -> List[str]:
        self.buffer += text
        out: List[str] = []
        if not self.started:
            cut = self._first_cut()
            if cut < 0:
                return out
            out.append(self.buffer[:cut])
            self.buffer = self.buffer[cut:]
            self.started = True
        while True:
            m = re.match(r"([\s\S]*?[.!?][\"')\]]*)(?=\s)|([\s\S]*?\n)", self.buffer)
            if not m or len(m.group(0).strip()) <= 1:
                break
            out.append(m.group(0))
            self.buffer = self.buffer[m.end():]
        if _words(self.buffer) > 24:
            comma = self.buffer.rfind(", ")
            if comma > 0:
                out.append(self.buffer[:comma + 1])
                self.buffer = self.buffer[comma + 1:]
        return [p for p in out if p.strip()]

    def _first_cut(self) -> int:
        for m in re.finditer(r"[,;:.!?][\"')\]]*(?=\s)", self.buffer):
            if _words(self.buffer[:m.end()]) >= 1:
                return m.end()
        complete = len(self.buffer) if self.buffer[-1:].isspace() else self.buffer.rfind(" ")
        return complete if complete > 0 and _words(self.buffer[:complete]) >= 8 else -1

    def flush(self) -> str:
        rest, self.buffer = self.buffer, ""
        return rest


_END = object()


def with_speech(events: Iterable[Dict[str, Any]], speed: float = 1.0) -> Iterator[Dict[str, Any]]:
    """Pass the chat events through, adding {"type": "audio", "text", "pcm",
    "rate"} for every phrase as soon as it is synthesised. The answer runs on its
    own thread so audio also goes out while the model is busy (a web search)."""
    incoming: "queue.Queue[Any]" = queue.Queue()
    stop = threading.Event()

    def produce():
        source = iter(events)
        try:
            for event in source:
                if stop.is_set():
                    break
                incoming.put(event)
        except Exception as e:  # handed to the response, which reports it
            incoming.put(e)
        finally:
            close = getattr(source, "close", None)
            if close:
                close()  # runs the answer's cleanup (saves a partial reply)
            incoming.put(_END)

    threading.Thread(target=produce, daemon=True).start()
    # One synthesis at a time keeps the phrases in order.
    worker = ThreadPoolExecutor(max_workers=1)
    pending: deque = deque()
    splitter = PhraseSplitter()

    def submit(text: str, filler: bool = False):
        clean = speakable(text)
        if clean:
            pending.append((worker.submit(synth, clean, speed), clean, filler))

    def finished(block: bool = False) -> Iterator[Dict[str, Any]]:
        while pending and (block or pending[0][0].done()):
            future, text, filler = pending.popleft()
            try:
                pcm, rate = future.result()
            except Exception as e:
                print(f"⚠️ Rio speech failed: {e!r}")
                yield {"type": "audio_error", "text": text}
                continue
            yield {"type": "audio", "text": text, "filler": filler, "rate": rate,
                   "pcm": base64.b64encode(pcm).decode("ascii")}

    try:
        while True:
            try:
                event = incoming.get(timeout=0.04)
            except queue.Empty:
                yield from finished()
                continue
            if event is _END:
                submit(splitter.flush())
                yield from finished(block=True)
                break
            if isinstance(event, Exception):
                raise event
            if event.get("type") == "token":
                yield event
                for phrase in splitter.push(event["text"]):
                    submit(phrase)
            elif event.get("type") == "tool" and event.get("name") == "web_search":
                yield event
                submit(WEB_SEARCH_FILLER, filler=True)
            elif event.get("type") == "done":
                submit(splitter.flush())
                yield from finished(block=True)
                yield event
                continue
            else:
                yield event
            yield from finished()
    finally:
        stop.set()
        worker.shutdown(wait=False, cancel_futures=True)
