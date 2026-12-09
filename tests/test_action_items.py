from datetime import datetime, timedelta

from backend import models
from backend.services import insights_service
from tests.conftest import MINUTES


def test_parse_action_table():
    items = insights_service.parse_action_table(MINUTES)
    assert [i["description"] for i in items] == ["Replace the API keys", "Send the report"]
    assert items[0]["owner"] == "Manny" and items[0]["priority"] == "High"
    assert items[0]["timestamp_seconds"] == 10
    assert items[1]["owner"] == "" and items[1]["due_date"] == ""


def test_parse_action_table_missing():
    assert insights_service.parse_action_table("# Minutes\n\nNo table") is None


def test_sync_resolves_due_dates(db, make_meeting):
    m = make_meeting(meeting_date="2026-09-29")
    items = insights_service.sync_action_items(db, m.id, MINUTES)
    assert items[0].due_on == "2026-10-02"  # Friday after the meeting
    assert items[1].due_on is None


def test_done_state_survives_refresh(db, make_meeting):
    m = make_meeting()
    items = insights_service.sync_action_items(db, m.id, MINUTES)
    items[0].status = "done"
    db.commit()
    items = insights_service.sync_action_items(db, m.id, MINUTES)
    assert items[0].status == "done"


def test_edited_item_is_kept_in_place_and_not_duplicated(client, db, make_meeting):
    m = make_meeting()
    items = insights_service.sync_action_items(db, m.id, MINUTES)
    first = items[0].id
    r = client.patch(f"/api/action-items/{first}", json={"owner": "Priya", "description": "Rotate all API keys"})
    assert r.status_code == 200 and r.json()["source"] == "edited"

    items = insights_service.sync_action_items(db, m.id, MINUTES)  # e.g. minutes re-saved
    db.expire_all()
    rows = db.query(models.ActionItem).filter_by(meeting_id=m.id).order_by(models.ActionItem.position).all()
    assert [r.description for r in rows] == ["Rotate all API keys", "Send the report"]
    assert rows[0].owner == "Priya" and rows[0].id == first


def test_status_toggle_does_not_mark_edited(client, db, make_meeting):
    m = make_meeting()
    item = insights_service.sync_action_items(db, m.id, MINUTES)[0]
    r = client.patch(f"/api/action-items/{item.id}", json={"status": "done"})
    assert r.json()["source"] == "ai"


def test_manual_item_survives_refresh(client, db, make_meeting):
    m = make_meeting()
    insights_service.sync_action_items(db, m.id, MINUTES)
    r = client.post(f"/api/meetings/{m.id}/action-items", json={"description": "Book a room", "due_date": "tomorrow"})
    assert r.json()["due_on"] == "2026-09-30"
    insights_service.sync_action_items(db, m.id, MINUTES)
    descriptions = [i["description"] for i in client.get(f"/api/meetings/{m.id}/action-items").json()]
    assert "Book a room" in descriptions and len(descriptions) == 3


def test_picked_date_and_due_filters(client, db, make_meeting):
    m = make_meeting()
    items = insights_service.sync_action_items(db, m.id, MINUTES)
    yesterday = (datetime.now().date() - timedelta(days=1)).isoformat()
    r = client.patch(f"/api/action-items/{items[1].id}", json={"due_on": yesterday})
    assert r.json()["due_date"] == yesterday and r.json()["due_on"] == yesterday
    overdue = client.get("/api/action-items?due=overdue").json()
    assert [i["id"] for i in overdue] == [items[1].id]
    assert client.patch(f"/api/action-items/{items[1].id}", json={"due_on": "soon"}).status_code == 400


def test_owner_filter_matches_first_name(client, db, make_meeting):
    m = make_meeting()
    insights_service.sync_action_items(db, m.id, MINUTES.replace("| Manny |", "| Manny Singh |"))
    assert len(client.get("/api/action-items?owner=manny").json()) == 1


def test_carried_items_from_earlier_meetings_with_same_people(client, db, make_meeting):
    earlier = make_meeting(title="Earlier", participants="Manny, Priya", created_at=datetime(2026, 9, 1))
    unrelated = make_meeting(title="Unrelated", participants="Zoe", created_at=datetime(2026, 9, 2))
    insights_service.sync_action_items(db, earlier.id, MINUTES)
    insights_service.sync_action_items(db, unrelated.id, MINUTES.replace("Manny", "Zoe"))
    today = make_meeting(title="Today", participants="Priya", created_at=datetime(2026, 9, 29))
    carried = client.get(f"/api/meetings/{today.id}/action-items/carried").json()
    assert {i["meeting_title"] for i in carried} == {"Earlier"}
    assert len(carried) == 2
