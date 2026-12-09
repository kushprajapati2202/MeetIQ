import numpy as np

from backend.services import ollama_service, speaker_service
from backend.services.llm import estimate_tokens


def _lines(n):
    return [{"t": float(i), "text": f"[{i}] line number {i} with a few words"} for i in range(n)]


def test_split_by_budget_keeps_order_and_budget():
    lines = _lines(200)
    parts = ollama_service.split_by_budget(lines, 120)
    assert [l for p in parts for l in p] == lines
    for part in parts:
        assert sum(estimate_tokens(l["text"]) + 1 for l in part) <= 120 or len(part) == 1


def test_compact_lines_merge_same_speaker():
    segs = [
        {"start_time": 0, "end_time": 2, "text": "Hello", "speaker": "me"},
        {"start_time": 2.5, "end_time": 4, "text": "there", "speaker": "me"},
        {"start_time": 5, "end_time": 6, "text": "Hi", "speaker": "them"},
    ]
    names = {"me_short": "Kush", "me": "Kush", "them": "others"}
    lines = ollama_service.transcript_lines(segs, names=names, compact=True)
    assert [l["text"] for l in lines] == ["[00:00] Kush: Hello there", "[00:05] Others: Hi"]


def test_general_template_is_the_original_prompt():
    system, structure = ollama_service._prompts_for("general", "T")
    assert system == ollama_service.SYSTEM_PROMPT
    assert structure == ollama_service.MOM_TEMPLATE.format(title="T")


def test_templates_keep_points_and_action_table():
    for key in ollama_service.MOM_TEMPLATES:
        system, structure = ollama_service._prompts_for(key, "T")
        assert "## Key Points" in structure and "## Action Items" in structure
        assert structure.index("## Action Items") > structure.index("## Key Points")
    assert ollama_service.template_key("nope") == "general"


def test_label_segment_by_channel_loudness():
    rate = speaker_service.SAMPLE_RATE
    loud, quiet = np.full(rate, 3000.0), np.full(rate, 100.0)
    pcm = np.concatenate([np.stack([loud, quiet], 1), np.stack([quiet, loud], 1),
                          np.stack([loud, loud], 1), np.zeros((rate, 2))])
    assert speaker_service.label_segment(pcm, 0, 1) == "me"
    assert speaker_service.label_segment(pcm, 1, 2) == "them"
    assert speaker_service.label_segment(pcm, 2, 3) is None  # cross-talk
    assert speaker_service.label_segment(pcm, 3, 4) is None  # silence
