from datetime import datetime, timedelta

from backend import models
from backend.routers import meetings as meetings_router


def test_create_normalises_date_and_participants(client):
    r = client.post("/api/meetings", json={"title": "A", "meeting_date": "Aug 14, 2026",
                                           "participants": "Priya and Manny, priya; Ravi"})
    data = r.json()
    assert data["meeting_date"] == "2026-08-14"
    assert data["participants"] == "Priya, Manny, Ravi"


def test_list_filters_and_pagination(client, db, make_meeting):
    make_meeting(title="Alpha", status="analyzed", meeting_date="2026-09-01", participants="Priya Shah")
    make_meeting(title="Beta", status="completed", meeting_date="2026-09-15")
    make_meeting(title="Gamma", status="recorded", meeting_date="2026-09-20")
    db.add(models.MeetingInsight(meeting_id=db.query(models.Meeting).filter_by(title="Beta").one().id,
                                 tags_json='["billing api"]'))
    db.commit()

    def titles(query):
        r = client.get(f"/api/meetings?{query}")
        return sorted(m["title"] for m in r.json()), int(r.headers["X-Total-Count"])

    assert titles("status=minutes,approved") == (["Alpha", "Beta"], 2)
    assert titles("status=audio") == (["Gamma"], 1)
    assert titles("tag=billing%20api") == (["Beta"], 1)
    assert titles("participant=priya") == (["Alpha"], 1)
    assert titles("date_from=2026-09-10&date_to=2026-09-16") == (["Beta"], 1)
    assert titles("q=gam") == (["Gamma"], 1)
    r = client.get("/api/meetings?limit=2&offset=2&sort=date")
    assert r.headers["X-Total-Count"] == "3" and [m["title"] for m in r.json()] == ["Alpha"]


def test_facets(client, db, make_meeting):
    m = make_meeting(participants="Priya")
    db.add(models.MeetingInsight(meeting_id=m.id, tags_json='["q3 roadmap"]'))
    db.commit()
    facets = client.get("/api/meetings/facets").json()
    assert facets["tags"] == ["q3 roadmap"] and "Priya" in facets["people"] and facets["total"] == 1


def test_trash_restore_and_purge(client, db, make_meeting):
    m = make_meeting(title="Doomed")
    assert client.delete(f"/api/meetings/{m.id}").status_code == 204
    assert client.get(f"/api/meetings/{m.id}").status_code == 404
    assert client.get("/api/meetings").json() == []
    assert [t["title"] for t in client.get("/api/trash").json()] == ["Doomed"]

    assert client.post(f"/api/meetings/{m.id}/restore").status_code == 200
    assert [x["title"] for x in client.get("/api/meetings").json()] == ["Doomed"]

    client.post("/api/meetings/bulk-delete", json={"meeting_ids": [m.id]})
    db.expire_all()
    db.get(models.Meeting, m.id).deleted_at = datetime.utcnow() - timedelta(days=31)
    db.commit()
    assert meetings_router.purge_expired(db) == 1
    assert db.get(models.Meeting, m.id) is None


def test_trashed_meetings_hidden_from_action_items(client, db, make_meeting):
    from backend.services import insights_service
    from tests.conftest import MINUTES
    m = make_meeting()
    insights_service.sync_action_items(db, m.id, MINUTES)
    assert len(client.get("/api/action-items").json()) == 2
    client.delete(f"/api/meetings/{m.id}")
    assert client.get("/api/action-items").json() == []


def test_delete_forever_only_from_trash(client, make_meeting):
    m = make_meeting()
    assert client.delete(f"/api/trash/{m.id}").status_code == 404
    client.delete(f"/api/meetings/{m.id}")
    assert client.delete(f"/api/trash/{m.id}").status_code == 204
    assert client.get("/api/trash").json() == []
