import numpy as np

from backend import models
from backend.services import voice_service as vs

DIM = 16
rng = np.random.default_rng(7)
# Every voice heard through a call shares a strong common part, which made
# different people look 0.8+ alike before the shared part was removed.
SHARED = rng.normal(size=DIM) * 3


def person():
    """A distinct voice; all the same size, so a midpoint is truly in between."""
    v = rng.normal(size=DIM)
    return v / np.linalg.norm(v) * 4


def voice(person_vec, noise=0.15):
    return (SHARED + person_vec + rng.normal(size=DIM) * noise).astype(np.float32)


def blob(v):
    return vs._to_blob(vs._normalise(v))


def setup(db, make_meeting, people, speakers):
    """people: name -> base vector; speakers: list of (vector, seconds, channel)."""
    pids = {}
    for name, base in people.items():
        p = models.Person(name=name)
        db.add(p)
        db.flush()
        db.add(models.VoiceSample(person_id=p.id, embedding=blob(voice(base)), seconds=300))
        pids[name] = p.id
    m = make_meeting()
    rows = []
    for i, (vec, secs, ch) in enumerate(speakers, 1):
        r = models.MeetingSpeaker(meeting_id=m.id, label_index=i, centroid=blob(vec), seconds=secs, channel=ch)
        db.add(r)
        rows.append(r)
    # Other meetings' voices make up the cohort the shared part is learned from.
    other = make_meeting()
    for i in range(60):
        db.add(models.MeetingSpeaker(meeting_id=other.id, label_index=i + 1,
                                     centroid=blob(voice(person())), seconds=60))
    db.commit()
    vs.rematch_all(db)
    names = {pid: n for n, pid in pids.items()}
    return [(names.get(r.person_id), names.get(r.suggested_person_id)) for r in rows]


def test_clear_voices_are_named_and_unclear_ones_only_suggested(db, make_meeting):
    a, b, c = person(), person(), person()
    result = setup(db, make_meeting, {"Asha": a, "Ben": b, "Chen": c}, [
        (voice(a), 400, "right"),               # clearly Asha
        (voice((b + c) / 2, noise=0.01), 400, "right"),  # halfway between Ben and Chen
        (voice(c), 8, "right"),                 # Chen, but only 8 s of speech
    ])
    assert result[0] == ("Asha", None)
    assert result[1][0] is None and result[1][1] in ("Ben", "Chen")
    assert result[2] == (None, "Chen")


def test_a_taken_person_is_not_given_as_second_choice(db, make_meeting):
    a, b = person(), person()
    result = setup(db, make_meeting, {"Asha": a, "Ben": b}, [
        (voice(a), 400, "right"),
        (voice(a, noise=0.3), 300, "right"),    # also sounds like Asha, not Ben
    ])
    assert result[0][0] == "Asha"
    assert result[1][0] is None                 # never "Ben" just because Asha is taken


def test_participants_only_get_confirmed_names(db, make_meeting):
    from backend.services.people_service import sync_participants
    m = make_meeting(participants="Ravi")
    guess = models.Person(name="Guess")
    sure = models.Person(name="Sure")
    db.add_all([guess, sure])
    db.flush()
    db.add_all([
        models.MeetingSpeaker(meeting_id=m.id, label_index=1, centroid=blob(np.ones(DIM)), person_id=guess.id, confirmed=0),
        models.MeetingSpeaker(meeting_id=m.id, label_index=2, centroid=blob(np.ones(DIM)), person_id=sure.id, confirmed=1),
    ])
    db.flush()
    assert sync_participants(db, m.id) == "Ravi, Sure"
