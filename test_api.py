import requests
import json
import time

BASE = "http://localhost:3200/api"

def run_tests():
    print("--- 1. Testing Instant Meeting Creation ---")
    payload = {
        "title": "On-Demand Transcription Test Session",
        "meeting_date": "2026-08-12",
        "description": "On-demand Whisper STT and Ollama MOM workflow test"
    }
    res = requests.post(f"{BASE}/meetings", json=payload)
    assert res.status_code == 201
    meeting = res.json()
    m_id = meeting["id"]
    print(f"✅ Created meeting ID: {m_id}")

    print("\n--- 2. Testing Recording Upload & Fast Save to archive_meetings ---")
    import io
    dummy_file = ("test_rec.webm", io.BytesIO(b"RIFF dummy audio webm header content for testing"), "audio/webm")
    rec_res = requests.post(
        f"{BASE}/meetings/{m_id}/recording",
        files={"file": dummy_file},
        data={"duration_seconds": 105}
    )
    assert rec_res.status_code == 200
    print("✅ Recording saved to archive_meetings (no auto STT):", rec_res.json())

    print("\n--- 3. Testing On-Demand Transcript Generation ---")
    stt_res = requests.post(f"{BASE}/meetings/{m_id}/transcript/generate")
    assert stt_res.status_code == 200
    print("✅ On-demand STT transcript generated:", stt_res.json())

    print("\n--- 4. Testing On-Demand Ollama Native Markdown MOM Generation ---")
    ai_payload = {"model_name": "llama3.2:1b"}
    mom_res = requests.post(f"{BASE}/meetings/{m_id}/mom/analyze", json=ai_payload)
    assert mom_res.status_code == 200
    mom = mom_res.json()
    assert "markdown_content" in mom
    print("✅ Generated native Markdown (.md) MOM content on demand.")

    print("\n--- 5. Testing Updating Markdown Content ---")
    new_md = mom["markdown_content"] + "\n\n## Additional Action Item\n- [ ] Finalize production deployment *(⏱️ 01:20)*"
    put_res = requests.put(f"{BASE}/meetings/{m_id}/mom", json={"markdown_content": new_md})
    assert put_res.status_code == 200
    print("✅ Markdown content updated successfully!")

    print("\n--- 6. Testing File Exports ---")
    md_res = requests.get(f"{BASE}/meetings/{m_id}/export/markdown")
    assert md_res.status_code == 200
    print("✅ Downloaded valid .md file.")

    print("\n🎉 ALL ON-DEMAND TRANSCRIPTION & MARKDOWN MOM TESTS PASSED 100% PERFECTLY!")

if __name__ == "__main__":
    run_tests()
