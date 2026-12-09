"""
Project glossary: names and technical terms that speech recognition tends to get
wrong. Used to bias Whisper and to guide the AI transcript clean-up. Kept free of
database imports because Whisper worker processes load it too.
"""
import json
from typing import List

from backend.config import STORAGE_DIR

GLOSSARY_FILE = STORAGE_DIR / "glossary.json"


def load_glossary() -> List[str]:
    try:
        data = json.loads(GLOSSARY_FILE.read_text(encoding="utf-8"))
        return [t for t in data.get("terms", []) if isinstance(t, str) and t.strip()]
    except (OSError, ValueError):
        return []


def save_glossary(terms: List[str]) -> List[str]:
    cleaned: List[str] = []
    for term in terms:
        term = " ".join(str(term).split())
        if term and term not in cleaned:
            cleaned.append(term[:80])
    GLOSSARY_FILE.write_text(json.dumps({"terms": cleaned[:500]}, indent=2), encoding="utf-8")
    return cleaned


def whisper_prompt_terms(max_chars: int = 400) -> str:
    """Glossary terms for Whisper's initial prompt, which biases it towards these
    spellings. Whisper only reads ~224 tokens of prompt, so the list is capped."""
    out = ""
    for term in load_glossary():
        if len(out) + len(term) + 2 > max_chars:
            break
        out += (", " if out else "") + term
    return out
