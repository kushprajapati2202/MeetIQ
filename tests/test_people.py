from backend import models
from backend.services import people_service


def test_same_person():
    assert people_service.same_person("Priya", "priya shah")
    assert people_service.same_person("Priya Shah", "PRIYA  SHAH")
    assert not people_service.same_person("Priya Shah", "Priya Nair")
    assert not people_service.same_person("", "Priya")


def test_split_names_dedupes():
    assert people_service.split_names("Priya, Manny and Ravi; priya shah") == ["Priya", "Manny", "Ravi"]


def test_recognised_voices_become_participants(db, make_meeting):
    m = make_meeting(host_name="Kush", participants="Priya")
    for name in ("Priya Shah", "Manny", "Kush"):
        person = models.Person(name=name)
        db.add(person)
        db.flush()
        db.add(models.MeetingSpeaker(meeting_id=m.id, label_index=1, person_id=person.id, centroid=b"", confirmed=1))
    db.commit()
    assert people_service.sync_participants(db, m.id) == "Priya, Manny"
    assert people_service.sync_participants(db, m.id) is None  # nothing new the second time


def test_people_names_endpoint(client, db, make_meeting):
    db.add(models.Person(name="Zed"))
    db.commit()
    make_meeting(host_name="Kush", participants="Zed, Anu")
    assert client.get("/api/people/names").json() == ["Zed", "Kush", "Anu"]
