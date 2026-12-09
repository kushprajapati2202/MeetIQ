"""
Thin client for the local Ollama server, shared by every AI feature.

All calls send the same num_ctx (see OLLAMA_NUM_CTX) so Ollama never reloads a
model just because two features asked for different context sizes.
"""
import base64
import json
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import requests

from backend.config import (
    OLLAMA_HOST,
    OLLAMA_NUM_CTX,
    OLLAMA_TIMEOUT,
    OLLAMA_EMBED_MODEL,
    is_model_allowed,
)


class LLMError(RuntimeError):
    """Ollama is unreachable, the model is missing, or the reply was unusable."""


def estimate_tokens(text: str) -> int:
    # ~3 characters per token for transcript text with timestamps; errs on the
    # side of overestimating so prompts stay inside the context window.
    return len(text) // 3 + 1


def check_model(model: str) -> str:
    if not is_model_allowed(model):
        raise ValueError(
            f"Model '{model}' is not permitted by the model policy "
            "(non-Chinese models only; see ALLOWED_MODEL_FAMILIES in backend/config.py)."
        )
    return model


def list_models() -> List[Dict[str, Any]]:
    """Installed models as reported by /api/tags ([] when Ollama is down)."""
    try:
        res = requests.get(f"{OLLAMA_HOST}/api/tags", timeout=5)
        res.raise_for_status()
        return res.json().get("models", [])
    except Exception as e:
        print(f"Ollama list tags note: {e}")
        return []


def is_installed(model: str) -> bool:
    names = {m.get("name", "") for m in list_models()}
    return model in names or f"{model}:latest" in names


def _options(num_predict: Optional[int], temperature: float) -> Dict[str, Any]:
    options: Dict[str, Any] = {"num_ctx": OLLAMA_NUM_CTX, "temperature": temperature}
    if num_predict:
        options["num_predict"] = num_predict
    return options


def _post(path: str, payload: Dict[str, Any], stream: bool = False, timeout: int = OLLAMA_TIMEOUT):
    try:
        res = requests.post(f"{OLLAMA_HOST}{path}", json=payload, stream=stream, timeout=timeout)
    except requests.RequestException as e:
        raise LLMError(f"Ollama is not reachable at {OLLAMA_HOST} ({e.__class__.__name__}). Is `ollama serve` running?")
    if res.status_code != 200:
        try:
            detail = res.json().get("error", res.text)
        except Exception:
            detail = res.text
        if res.status_code == 404:
            detail = f"{detail}. Pull it with: ollama pull {payload.get('model')}"
        raise LLMError(f"Ollama error ({res.status_code}): {detail}")
    return res


def chat(messages: List[Dict[str, Any]], model: str, *, fmt: Any = None,
         num_predict: Optional[int] = None, temperature: float = 0.2) -> str:
    """One complete reply."""
    payload: Dict[str, Any] = {
        "model": check_model(model),
        "messages": messages,
        "stream": False,
        "options": _options(num_predict, temperature),
    }
    if fmt is not None:
        payload["format"] = fmt
    data = _post("/api/chat", payload).json()
    return data.get("message", {}).get("content", "")


def chat_stream(messages: List[Dict[str, Any]], model: str, *,
                num_predict: Optional[int] = None, temperature: float = 0.2,
                keep_alive: Optional[str] = None) -> Iterator[str]:
    """Yield the reply piece by piece as Ollama produces it."""
    payload: Dict[str, Any] = {
        "model": check_model(model),
        "messages": messages,
        "stream": True,
        "options": _options(num_predict, temperature),
    }
    if keep_alive:
        payload["keep_alive"] = keep_alive
    res = _post("/api/chat", payload, stream=True)
    try:
        for line in res.iter_lines():
            if not line:
                continue
            data = json.loads(line)
            if data.get("error"):
                raise LLMError(f"Ollama error: {data['error']}")
            piece = data.get("message", {}).get("content", "")
            if piece:
                yield piece
            if data.get("done"):
                break
    except requests.RequestException as e:
        raise LLMError(f"Lost the connection to Ollama mid-reply ({e.__class__.__name__}).")
    finally:
        res.close()


def chat_json(messages: List[Dict[str, Any]], model: str, schema: Dict[str, Any], *,
              num_predict: Optional[int] = None) -> Dict[str, Any]:
    """A reply constrained to the JSON schema (Ollama structured outputs)."""
    last_error = None
    for _attempt in range(2):
        raw = chat(messages, model, fmt=schema, num_predict=num_predict, temperature=0)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            # Usually a reply cut off by num_predict; one retry is enough.
            last_error = e
    raise LLMError(f"Model '{model}' returned invalid JSON: {last_error}")


def describe_image(image_path: Path, prompt: str, model: str, num_predict: int = 350) -> str:
    image_b64 = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
    return chat(
        [{"role": "user", "content": prompt, "images": [image_b64]}],
        model, num_predict=num_predict, temperature=0,
    )


def embed(texts: List[str], model: str = OLLAMA_EMBED_MODEL, batch_size: int = 32) -> List[List[float]]:
    vectors: List[List[float]] = []
    for i in range(0, len(texts), batch_size):
        data = _post("/api/embed", {
            "model": check_model(model),
            "input": texts[i:i + batch_size],
            "options": {"num_ctx": 2048},
        }, timeout=300).json()
        vectors.extend(data.get("embeddings", []))
    if len(vectors) != len(texts):
        raise LLMError(f"Embedding model '{model}' returned {len(vectors)} vectors for {len(texts)} texts")
    return vectors


def strip_code_fence(text: str) -> str:
    """Small models sometimes wrap Markdown answers in ``` fences."""
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        text = text[first_newline + 1:] if first_newline != -1 else text[3:]
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()


def fmt_time(seconds: float) -> str:
    seconds = int(max(0, seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def parse_time(value: str) -> Optional[float]:
    """'MM:SS' or 'H:MM:SS' (optionally wrapped in other text) -> seconds."""
    import re
    match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", value or "")
    if not match:
        return None
    a, b, c = match.groups()
    if c is not None:
        return int(a) * 3600 + int(b) * 60 + int(c)
    return int(a) * 60 + int(b)
