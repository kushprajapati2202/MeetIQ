"""NDJSON streaming for long-running AI operations: one JSON event per line, so
the UI can show progress and text as it is generated."""
import json
from typing import Any, Dict, Iterable, Iterator

from fastapi.responses import StreamingResponse

from backend.services.llm import LLMError


def ndjson_response(events: Iterable[Dict[str, Any]]) -> StreamingResponse:
    def body() -> Iterator[str]:
        try:
            for event in events:
                yield json.dumps(event, default=str) + "\n"
        except (LLMError, ValueError) as e:
            yield json.dumps({"type": "error", "detail": str(e)}) + "\n"
        except Exception as e:  # never leave the client waiting on a dead stream
            print(f"⚠️ Stream failed: {e!r}")
            yield json.dumps({"type": "error", "detail": f"Unexpected error: {e}"}) + "\n"

    # X-Accel-Buffering stops reverse proxies from holding back the stream.
    return StreamingResponse(body(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def tokens_as_events(tokens: Iterable[str]) -> Iterator[Dict[str, Any]]:
    for piece in tokens:
        yield {"type": "token", "text": piece}
