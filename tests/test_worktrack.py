import json

from backend.services import worktrack as wt
from backend.services.jira_service import ReadOnlyJiraClient

TODAY = "2026-12-09"

JIRA_CSV = (
    "Summary,Issue key,Issue Type,Status,Created,Resolved,Assignee,Parent,Parent summary,Labels,Labels,"
    "Description,Comment,Comment\n"
    'AI assistant,AI-1,Epic,In Progress,01/Oct/26 9:00 AM,,Yash,,,ai,,The chat helper,,\n'
    'Guardrails API,AI-2,Story,Done,02/Oct/26 9:00 AM,10/Oct/26 5:00 PM,Puja,AI-1,AI assistant,ai,api,'
    '"Block unsafe prompts","05/Oct/26 11:00 AM;Kruti;Switched to the moderation endpoint",'
    '"08/Oct/26 2:00 PM;Puja;Rate limit added"\n'
    'Write tests,AI-3,Sub-task,In Review,11/Oct/26 9:00 AM,,Kush,AI-2,Guardrails API,,,,,\n'
    'Fix login,WP-9,Bug,To Do,03/Oct/26 9:00 AM,,,,,,,,,\n'
)


def payload_of(items):
    return {"items": items, "ancestors": [], "truncated": False, "source": {"kind": "file", "name": "t"}}


def test_jira_csv_export_is_understood():
    items = {i["id"]: i for i in wt.parse_file("export.csv", JIRA_CSV.encode())}
    g = items["AI-2"]
    assert (g["created"], g["resolved"], g["state"]) == ("2026-10-02", "2026-10-10", "done")
    assert g["labels"] == ["ai", "api"] and g["parent"] == "AI-1"
    assert g["description"] == "Block unsafe prompts"
    assert [(c["date"], c["author"]) for c in g["comments"]] == [("2026-10-05", "Kruti"), ("2026-10-08", "Puja")]
    assert items["AI-3"]["state"] == "doing" and items["WP-9"]["state"] == "todo"


def test_features_follow_the_parent_chain_and_keep_build_order():
    j = wt.journey(payload_of(wt.parse_file("e.csv", JIRA_CSV.encode())), today=TODAY)
    feature = next(g for g in j["groups"] if g["id"] == "AI-1")
    # The sub-task belongs to the epic through its story; the epic is the lane, not a step.
    assert [s["id"] for s in feature["steps"]] == ["AI-2", "AI-3"]
    assert (feature["done"], feature["doing"], feature["state"]) == (1, 1, "doing")
    assert feature["start"] == "2026-10-01" and feature["comments"] == 2
    loose = next(g for g in j["groups"] if g["ungrouped"])
    assert [s["id"] for s in loose["steps"]] == ["WP-9"]
    assert j["summary"]["items"] == 3  # the epic itself is not counted as work


def test_search_reaches_descriptions_and_comments():
    payload = payload_of(wt.parse_file("e.csv", JIRA_CSV.encode()))
    assert [g["id"] for g in wt.journey(payload, q="moderation endpoint", today=TODAY)["groups"]] == ["AI-1"]
    assert [g["title"] for g in wt.journey(payload, q="login", today=TODAY)["groups"]] == ["Not in a feature"]
    assert wt.journey(payload, q="nothing like this", today=TODAY)["groups"] == []


def test_other_groupings():
    payload = payload_of(wt.parse_file("e.csv", JIRA_CSV.encode()))
    labels = {g["title"]: g["total"] for g in wt.journey(payload, "label", today=TODAY)["groups"]}
    assert labels == {"api": 1, "ai": 1, "No label": 2}
    people = {g["title"] for g in wt.journey(payload, "assignee", today=TODAY)["groups"]}
    assert people == {"Puja", "Kush", "Unassigned"}


def test_feature_detail_has_one_timeline_and_a_story_prompt():
    payload = payload_of(wt.parse_file("e.csv", JIRA_CSV.encode()))
    d = wt.feature_detail(payload, "feature", "AI-1", today=TODAY)
    assert [(e["date"], e["kind"]) for e in d["events"]] == [
        ("2026-10-02", "opened"), ("2026-10-05", "comment"), ("2026-10-08", "comment"),
        ("2026-10-10", "done"), ("2026-10-11", "opened")]
    prompt = wt.story_messages(d)[1]["content"]
    assert "[AI-2] Guardrails API" in prompt and "moderation endpoint" in prompt


def test_github_style_json():
    rows = [{"number": 7, "title": "Add OAuth", "state": "closed", "created_at": "2026-09-01T10:00:00Z",
             "closed_at": "2026-09-20T10:00:00Z", "milestone": {"title": "Login v2"},
             "labels": [{"name": "auth"}], "assignee": {"login": "yash"}, "html_url": "https://x/7"}]
    item = wt.parse_file("issues.json", json.dumps(rows).encode())[0]
    assert (item["id"], item["state"], item["resolved"], item["assignee"]) == ("7", "done", "2026-09-20", "yash")
    j = wt.journey(payload_of([item]), today=TODAY)
    assert j["groups"][0]["title"] == "Login v2" and j["groups"][0]["progress"] == 1.0


def test_jira_source_fetches_history_comments_and_missing_parents():
    def issue(key, summary, kind, category, parent=None, **extra):
        f = {"summary": summary, "issuetype": {"name": kind},
             "status": {"name": {"done": "Done", "indeterminate": "In Progress"}.get(category, "To Do"),
                        "statusCategory": {"key": category}},
             "created": "2026-10-01T09:00:00.000+0000", "project": {"key": "AI", "name": "AI"},
             "labels": [], "components": [], **extra}
        if parent:
            f["parent"] = {"key": parent, "fields": {"summary": "", "issuetype": {"name": "Epic"}}}
        return {"key": key, "fields": f}

    calls = []

    def transport(method, url, params):
        assert method == "GET"
        calls.append(params)
        if url.endswith("/field"):
            return []
        if params["jql"].startswith("key in"):
            return {"issues": [issue("AI-1", "AI assistant", "Epic", "indeterminate")], "isLast": True}
        assert params["expand"] == "changelog"
        story = issue("AI-2", "Guardrails", "Story", "done", parent="AI-1",
                      resolutiondate="2026-10-10T09:00:00.000+0000",
                      description={"type": "doc", "content": [{"type": "paragraph",
                                                                "content": [{"type": "text", "text": "Block it"}]}]},
                      comment={"comments": [{"author": {"displayName": "Kruti"}, "created": "2026-10-05T09:00:00.000+0000",
                                             "body": {"type": "doc", "content": [{"type": "paragraph", "content": [
                                                 {"type": "text", "text": "Use moderation"}]}]}}]})
        story["changelog"] = {"histories": [{"created": "2026-10-03T09:00:00.000+0000", "author": {"displayName": "Puja"},
                                             "items": [{"field": "status", "fromString": "To Do",
                                                        "toString": "In Progress"}]}]}
        return {"issues": [story], "isLast": True}

    client = ReadOnlyJiraClient("https://x.atlassian.net", "a@b.c", "t", transport=transport)
    payload = wt.jira_items("project = AI", client=client)
    item = payload["items"][0]
    assert item["description"] == "Block it" and item["comments"][0]["body"] == "Use moderation"
    assert item["history"] == [{"date": "2026-10-03", "from": "To Do", "to": "In Progress", "by": "Puja"}]
    assert [a["id"] for a in payload["ancestors"]] == ["AI-1"]  # the epic, fetched because the query missed it
    d = wt.feature_detail(payload, "feature", "AI-1", today=TODAY)
    assert d["title"] == "AI assistant"
    assert [e["kind"] for e in d["events"]] == ["opened", "moved", "comment", "done"]


def test_upload_and_journey_endpoints(client, tmp_path, monkeypatch):
    monkeypatch.setattr(wt, "FILES_DIR", tmp_path)
    r = client.post("/api/worktrack/files", files={"file": ("e.csv", JIRA_CSV.encode(), "text/csv")})
    assert r.status_code == 200, r.text
    source = r.json()["id"]
    assert source in [s["id"] for s in client.get("/api/worktrack/sources").json()["sources"]]
    j = client.get("/api/worktrack/journey", params={"source": source, "q": "guardrails"}).json()
    assert [g["id"] for g in j["groups"]] == ["AI-1"]
    d = client.get("/api/worktrack/feature", params={"source": source, "id": "AI-1"}).json()
    assert d["steps"][0]["comments"][0]["author"] == "Kruti"
    assert client.post("/api/worktrack/files", files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")}).status_code == 400
    assert client.delete(f"/api/worktrack/files/{source.split(':')[1]}").status_code == 200


def _t(id_, status, created="2026-03-01", resolved="", parent="EP-1", history=(), comments=(), **kw):
    return wt.make_item(id=id_, title=f"Ticket {id_}", type=kw.pop("type", "Story"), status=status,
                        created=created, resolved=resolved, parent=parent, parent_title="Search",
                        history=[{"date": d, "from": a, "to": b, "by": "Yash"} for d, a, b in history],
                        comments=[{"date": d, "author": who, "body": body} for d, who, body in comments], **kw)


def left_payload():
    return payload_of([
        wt.make_item(id="EP-1", title="Search", type="Epic", status="In Progress", created="2026-02-01"),
        _t("S-1", "Done", resolved="2026-04-01", history=[("2026-03-05", "To Do", "In Progress"),
                                                          ("2026-04-01", "In Progress", "Done")]),
        # Started, moved back when something more urgent came.
        _t("S-2", "To Do", history=[("2026-04-02", "To Do", "In Progress"), ("2026-04-20", "In Progress", "To Do")],
           comments=[("2026-04-20", "Puja", "Parking this, the audit work has higher priority now.")]),
        # Built, PR open, never reviewed.
        _t("S-3", "Code Review", history=[("2026-04-10", "In Progress", "Code Review")],
           comments=[("2026-04-10", "Kush", "PR #42 is up")]),
        # Shipped but never closed: not left behind.
        _t("S-4", "Deployed", state="doing", history=[("2026-04-12", "QA", "Deployed")]),
        # Plain backlog nobody touched: not left behind either.
        _t("S-5", "To Do"),
        # Still moving: recent activity.
        _t("S-6", "In Progress", history=[("2026-12-01", "To Do", "In Progress")]),
        # Says it is not deprioritised; a bot says "paused".
        _t("S-7", "To Do", parent="", comments=[("2026-03-02", "Ana", "This cannot be deprioritised"),
                                                ("2026-03-03", "Automation for Jira", "Sync is on hold")]),
    ])


def test_left_behind_finds_started_then_abandoned_work_with_evidence():
    r = wt.left_behind(left_payload(), idle_days=30, today=TODAY)
    f = next(f for f in r["features"] if f["id"] == "EP-1")
    tickets = {t["id"]: t for t in f["tickets"]}
    assert set(tickets) == {"S-2", "S-3"}
    kinds = {s["kind"] for s in tickets["S-2"]["signals"]}
    assert {"moved_back", "said_parked", "feature_half_done"} <= kinds
    said = next(s for s in tickets["S-2"]["signals"] if s["kind"] == "said_parked")
    assert "higher priority" in said["text"] and said["by"] == "Puja"
    assert {"built_not_shipped", "code_written"} <= {s["kind"] for s in tickets["S-3"]["signals"]}
    assert tickets["S-2"]["idle_days"] == (wt.date.fromisoformat(TODAY) - wt.date(2026, 4, 20)).days
    assert f["tickets"][0]["id"] == "S-2"  # strongest evidence first
    assert (f["done"], f["never_started"]) == (1, 1)
    assert r["summary"]["tickets"] == 2
    assert not any(t["id"] == "S-7" for g in r["features"] for t in g["tickets"])


def test_left_behind_respects_the_idle_window():
    assert wt.left_behind(left_payload(), idle_days=400, today=TODAY)["summary"]["tickets"] == 0


def test_resume_prompt_is_used_for_hand_overs():
    payload = left_payload()
    detail = wt.feature_detail(payload, "feature", "EP-1", today=TODAY)
    assert "hand-over" in wt.story_messages(detail, kind="resume")[0]["content"]
    assert "hand-over" not in wt.story_messages(detail)[0]["content"]
