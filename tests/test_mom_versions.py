from backend import models
from backend.routers import analysis
from tests.conftest import MINUTES


def test_regenerate_keeps_previous_version(client, db, make_meeting):
    m = make_meeting()
    analysis._save_mom(db, m.id, "first", "llama3.2")
    analysis._save_mom(db, m.id, "second", "llama3.2", "standup")
    assert client.get(f"/api/meetings/{m.id}/mom").json()["markdown_content"] == "second"
    versions = client.get(f"/api/meetings/{m.id}/mom/versions").json()
    assert [(v["reason"], v["length"]) for v in versions] == [("regenerated", 5)]
    body = client.get(f"/api/meetings/{m.id}/mom/versions/{versions[0]['id']}").json()
    assert body["markdown_content"] == "first"
    assert db.query(models.MOM).filter_by(meeting_id=m.id).count() == 1


def test_edit_marks_edited_and_snapshots(client, db, make_meeting):
    m = make_meeting()
    analysis._save_mom(db, m.id, MINUTES, "llama3.2")
    r = client.put(f"/api/meetings/{m.id}/mom", json={"markdown_content": MINUTES + "\nMore."})
    assert r.json()["edited"] is True
    # Saving unchanged text doesn't add a version.
    client.put(f"/api/meetings/{m.id}/mom", json={"markdown_content": MINUTES + "\nMore."})
    assert [v["reason"] for v in client.get(f"/api/meetings/{m.id}/mom/versions").json()] == ["edited"]


def test_restore_is_undoable(client, db, make_meeting):
    m = make_meeting()
    analysis._save_mom(db, m.id, "original", "llama3.2")
    client.put(f"/api/meetings/{m.id}/mom", json={"markdown_content": "changed"})
    version = client.get(f"/api/meetings/{m.id}/mom/versions").json()[0]
    r = client.post(f"/api/meetings/{m.id}/mom/versions/{version['id']}/restore")
    assert r.json()["markdown_content"] == "original" and r.json()["edited"] is False
    reasons = [v["reason"] for v in client.get(f"/api/meetings/{m.id}/mom/versions").json()]
    assert reasons == ["restored", "edited"]


def test_versions_are_capped(db, make_meeting, monkeypatch):
    monkeypatch.setattr(analysis, "MAX_VERSIONS", 3)
    m = make_meeting()
    for i in range(6):
        analysis._save_mom(db, m.id, f"v{i}", "llama3.2")
    db.commit()
    assert db.query(models.MOMVersion).filter_by(meeting_id=m.id).count() == 3


def test_version_of_other_meeting_is_404(client, db, make_meeting):
    a, b = make_meeting(), make_meeting()
    analysis._save_mom(db, a.id, "x", "m")
    analysis._save_mom(db, a.id, "y", "m")
    vid = client.get(f"/api/meetings/{a.id}/mom/versions").json()[0]["id"]
    assert client.get(f"/api/meetings/{b.id}/mom/versions/{vid}").status_code == 404
