import pytest

from backend.services.jira_service import (
    JiraReadOnlyError,
    ReadOnlyJiraClient,
    feature_board,
)


def _issue(key, summary, modules, category="indeterminate", status="Development", project="WP"):
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "status": {"name": status, "statusCategory": {"key": category}},
            "issuetype": {"name": "Story"},
            "priority": {"name": "Medium"},
            "assignee": {"displayName": "Kush"},
            "project": {"key": project, "name": "WolfPAC"},
            "updated": "2026-10-20T09:00:00.000+0000",
            "components": [],
            "customfield_10035": [{"value": name} for name in modules],
        },
    }


def _client(handler):
    return ReadOnlyJiraClient("https://wolfpac.atlassian.net", "a@b.c", "token", transport=handler)


def test_client_refuses_writes():
    def transport(method, url, params):
        raise AssertionError(f"network was used for {method}")

    client = _client(transport)
    for method in ("POST", "PUT", "PATCH", "DELETE", "post"):
        with pytest.raises(JiraReadOnlyError):
            client.request(method, "/rest/api/3/issue")
    with pytest.raises(JiraReadOnlyError):
        client.request("GET", "https://wolfpac.atlassian.net/rest/api/3/myself")


def test_client_get_is_allowed():
    seen = []

    def transport(method, url, params):
        seen.append((method, url))
        return {"ok": True}

    client = _client(transport)
    assert client.get_json("/rest/api/3/myself") == {"ok": True}
    assert seen == [("GET", "https://wolfpac.atlassian.net/rest/api/3/myself")]


def test_board_groups_by_module_and_only_gets():
    calls = []

    def transport(method, url, params):
        calls.append(method)
        if url.endswith("/myself"):
            return {"displayName": "Kush Prajapati"}
        if url.endswith("/field"):
            return [{"id": "customfield_10035", "name": "Modules"}]
        assert "search/jql" in url
        assert params["jql"].startswith("cf[10035] is not EMPTY AND statusCategory != Done")
        return {
            "isLast": True,
            "issues": [
                _issue("WP-1", "Add the login notice", ["TPRM"], "new", "To Do"),
                _issue("WP-2", "Export the register", ["TPRM", "DSP"]),
                _issue("WP-3", "Empty module is dropped", []),
            ],
        }

    board = feature_board(scope="open", client=_client(transport))
    assert calls and set(calls) == {"GET"}
    assert board["account"] == "Kush Prajapati"
    assert board["read_only"] is True
    assert board["summary"]["issues"] == 2
    by_name = {m["name"]: m for m in board["modules"]}
    assert list(by_name) == ["TPRM", "DSP"]
    assert by_name["TPRM"]["total"] == 2
    assert by_name["TPRM"]["todo"] == 1
    assert by_name["TPRM"]["in_progress"] == 1
    assert [i["key"] for i in by_name["DSP"]["issues"]] == ["WP-2"]
    assert by_name["DSP"]["issues"][0]["url"] == "https://wolfpac.atlassian.net/browse/WP-2"
    assert by_name["DSP"]["issues"][0]["updated"].endswith("+00:00")


def test_adf_keeps_the_writing():
    from backend.services.jira_service import adf_to_text
    text = adf_to_text({
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "Ask about the whole program."}]},
            {"type": "bulletList", "content": [
                {"type": "listItem", "content": [{"type": "paragraph", "content": [
                    {"type": "text", "text": "Use the API to fetch the data"}
                ]}]},
            ]},
        ],
    })
    assert "Ask about the whole program." in text
    assert "Use the API to fetch the data" in text


def test_ai_document_collects_assistant_api_and_unlinked_cases():
    from backend.services.jira_service import assemble_ai_document

    def norm(key, summary, kind, parent="", epic_link="", project="AI"):
        return {
            "key": key, "url": f"https://wolfpac.atlassian.net/browse/{key}", "summary": summary,
            "description": "", "type": kind, "status": "Development", "status_category": "indeterminate",
            "project": project, "project_name": "WolfPAC AI", "assignee": "Kush",
            "updated": "2026-10-20T00:00:00+00:00", "parent": parent, "epic_link": epic_link,
            "outside": project != "AI",
        }

    doc = assemble_ai_document([
        norm("AI-408", "AI Assistant - Client Data Integration", "Epic"),
        norm("AI-535", "API Integration for TPRM Contracts", "Story", parent="AI-408", epic_link="AI-408"),
        norm("AI-556", "List monitoring tasks in the AI Assistant", "Sub-task", parent="AI-535"),
        norm("AI-544", "AI Assistant and Guardrails Issues", "Bug"),
        norm("AI-1", "AI Contract Analysis", "Epic"),
        norm("WP-5790", "Implement Token-Based Authentication for AI Assistant API Access", "Improvement", project="WP"),
    ], "https://wolfpac.atlassian.net", "Kush")
    sections = {section["id"]: section for section in doc["sections"]}
    epic = sections["assistant"]["epics"][0]
    assert epic["key"] == "AI-408"
    assert "api" in epic["tags"] and "integration" in epic["tags"]
    assert epic["children"][0]["key"] == "AI-535"
    assert epic["children"][0]["children"][0]["key"] == "AI-556"
    assert [issue["key"] for issue in sections["assistant"]["loose"]] == ["AI-544", "WP-5790"]
    assert sections["product"]["epics"][0]["key"] == "AI-1"
    assert any(issue["key"] == "WP-5790" and issue["outside"] for section in doc["sections"] for issue in section["loose"])
    assert doc["summary"]["no_epic"] == 1
    assert doc["read_only"] is True


def test_comments_and_attachments_stay_on_the_case():
    from backend.services.jira_service import _normalise_ai, assemble_ai_document
    row = _normalise_ai({
        "key": "AI-544",
        "fields": {
            "summary": "AI Assistant and Guardrails Issues",
            "status": {"name": "WolfPAC Test", "statusCategory": {"key": "indeterminate"}},
            "issuetype": {"name": "Bug"},
            "assignee": {"displayName": "Kush"},
            "project": {"key": "AI", "name": "WolfPAC AI"},
            "updated": "2026-10-01T00:00:00.000+0000",
            "comment": {
                "total": 2,
                "comments": [{
                    "id": "9",
                    "author": {"displayName": "Ava"},
                    "created": "2026-05-05T10:00:00.000-0400",
                    "body": {"type": "doc", "content": [{"type": "paragraph", "content": [
                        {"type": "text", "text": "The guardrail blocked it."}
                    ]}]},
                }],
            },
            "attachment": [{
                "id": "75537",
                "filename": "screen.png",
                "mimeType": "image/png",
                "size": 100,
                "author": {"displayName": "Ava"},
                "created": "2026-10-01T14:00:00.000-0400",
                "content": "https://wolfpac.atlassian.net/rest/api/3/attachment/content/75537",
            }],
        },
    }, "https://wolfpac.atlassian.net")
    assert row["comments"][0]["author"] == "Ava"
    assert row["comments"][0]["body"] == "The guardrail blocked it."
    assert row["comment_total"] == 2
    assert row["attachments"][0]["filename"] == "screen.png"
    assert "content" not in row["attachments"][0]
    doc = assemble_ai_document([row])
    loose = next(issue for section in doc["sections"] for issue in section["loose"] if issue["key"] == "AI-544")
    assert loose["comments"][0]["body"] == "The guardrail blocked it."
    assert loose["attachments"][0]["id"] == "75537"


def test_comment_and_file_routes_are_get_only(client, monkeypatch):
    from backend.services.jira_service import JiraReadOnlyError, issue_comments

    assert client.post("/api/jira/issues/AI-408/comments").status_code == 405
    assert client.put("/api/jira/attachments/75537").status_code == 405
    assert client.delete("/api/jira/attachments/75537").status_code == 405
    assert client.get("/api/jira/issues/not a key/comments").status_code == 404
    assert client.get("/api/jira/attachments/nope").status_code == 404

    def refuse(method, url, params):
        raise AssertionError(method)

    try:
        issue_comments("../etc/passwd", client=type("C", (), {"get_json": lambda *a, **k: refuse(*a)})())
    except JiraReadOnlyError:
        pass
    else:
        raise AssertionError("bad key was accepted")

    monkeypatch.setattr("backend.routers.jira.issue_comments", lambda key: {
        "key": key, "comments": [{"id": "1", "author": "Ava", "created": "", "body": "Hello"}], "total": 1,
    })
    assert client.get("/api/jira/issues/AI-408/comments").json()["comments"][0]["body"] == "Hello"

    class Remote:
        def __init__(self):
            self.pending = b"png-bytes"
        def read(self, _n):
            chunk, self.pending = self.pending, b""
            return chunk
        def close(self):
            return None

    monkeypatch.setattr("backend.routers.jira.attachment_meta", lambda attachment_id: {
        "filename": "screen.png", "mime": "image/png", "client": type("C", (), {"open_get": lambda self, path: Remote()})(),
    })
    downloaded = client.get("/api/jira/attachments/75537")
    assert downloaded.status_code == 200
    assert downloaded.content == b"png-bytes"
    assert downloaded.headers["content-type"].startswith("image/png")


def test_reading_route_is_get_only(client, monkeypatch):
    assert client.post("/api/jira/attachments/12/reading").status_code == 405
    monkeypatch.setattr("backend.routers.jira.read_attachment", lambda attachment_id, refresh=False: {
        "id": attachment_id, "filename": "notes.txt", "kind": "text", "text": "guardrail 0.8",
    })
    body = client.get("/api/jira/attachments/12/reading").json()
    assert body["text"] == "guardrail 0.8"


def test_reads_text_docx_sheet_and_image_without_the_model(tmp_path, monkeypatch):
    import io
    from docx import Document
    from PIL import Image

    from backend.services import jira_readings as readings

    monkeypatch.setattr(readings, "READ_DIR", tmp_path)

    class Remote:
        def __init__(self, payload):
            self.pending = payload
        def read(self, n):
            chunk, self.pending = self.pending[:n], self.pending[n:]
            return chunk
        def close(self):
            return None

    def serve(filename, mime, payload):
        monkeypatch.setattr(readings, "attachment_meta", lambda attachment_id: {
            "filename": filename,
            "mime": mime,
            "size": len(payload),
            "client": type("C", (), {"open_get": lambda self, path: Remote(payload)})(),
        })

    serve("notes.txt", "text/plain", b"The guardrail threshold is 0.8\n")
    text = readings.read_attachment("12")
    assert "0.8" in text["text"]
    assert readings.cached_reading("12") == text["text"]
    again = readings.read_attachment("12")
    assert again["kind"] == "cached"

    document = Document()
    document.add_paragraph("Assistant rollout notes")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Owner"
    table.rows[0].cells[1].text = "Ava"
    buf = io.BytesIO()
    document.save(buf)
    serve("plan.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", buf.getvalue())
    doc = readings.read_attachment("13")
    assert "Assistant rollout notes" in doc["text"]
    assert "Owner | Ava" in doc["text"]

    sheet = io.BytesIO()
    shared = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1">'
        '<si><t>Threshold</t></si></sst>'
    )
    rows = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row><c t="s"><v>0</v></c><c><v>0.8</v></c></row>'
        '</sheetData></worksheet>'
    )
    import zipfile
    with zipfile.ZipFile(sheet, "w") as book:
        book.writestr("xl/sharedStrings.xml", shared)
        book.writestr("xl/worksheets/sheet1.xml", rows)
    serve("limits.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", sheet.getvalue())
    table_text = readings.read_attachment("14")
    assert "Threshold | 0.8" in table_text["text"]

    image = io.BytesIO()
    Image.new("RGB", (12, 12), "white").save(image, "PNG")
    serve("screen.png", "image/png", image.getvalue())
    seen = []
    picture = readings.read_attachment("15", describer=lambda path: seen.append(path.suffix) or "Login screen")
    assert picture["text"] == "Login screen"
    assert seen == [".jpg"]
    assert readings.cached_reading("../etc/passwd") == ""


def test_sheet_keeps_each_writeup_and_links_a_mention():
    from io import BytesIO

    from openpyxl import load_workbook

    from backend.services.jira_service import assemble_ai_document
    from backend.services.jira_sheet import sheet_rows, workbook_bytes

    def norm(key, summary, kind, description="", parent="", epic_link="", project="AI"):
        return {
            "key": key, "url": f"https://wolfpac.atlassian.net/browse/{key}", "summary": summary,
            "description": description, "type": kind, "status": "Development",
            "status_category": "indeterminate", "project": project, "project_name": "WolfPAC AI",
            "assignee": "Kush", "updated": "2026-10-20T00:00:00+00:00", "parent": parent,
            "epic_link": epic_link, "outside": project != "AI",
            "comments": [{"body": "See AI-413 for the follow-up."}] if key == "AI-264" else [],
        }

    doc = assemble_ai_document([
        norm("AI-408", "AI Assistant - Client Data Integration", "Epic",
             "The goal is to expand the AI Assistant to allow clients to ask questions."),
        norm("AI-535", "API Integration for TPRM Contracts", "Story",
             "As a user, when I need to review third-party risk.", parent="AI-408", epic_link="AI-408"),
        norm("AI-264", "Guardrail review", "Story", "Blocked answers.", parent="AI-408", epic_link="AI-408"),
        norm("AI-413", "Follow-up on the guardrail", "Story", "Named from AI-264."),
    ])
    rows = {row["case"]: row for row in sheet_rows(doc)}
    assert rows["AI-408"]["documentation"].startswith("The goal is to expand the AI Assistant")
    assert rows["AI-535"]["epic"] == "AI-408"
    assert rows["AI-535"]["documentation"] == "As a user, when I need to review third-party risk."
    assert "AI-535" not in rows["AI-408"]["mentioned"]
    assert "AI-413" in rows["AI-264"]["mentioned"]
    assert "AI-264" in rows["AI-413"]["mentioned"]

    book = load_workbook(BytesIO(workbook_bytes(doc)))
    sheet = book["AI work"]
    assert sheet["B2"].value.startswith("=COUNTA(")
    assert sheet["D2"].value.startswith("=COUNTIF(")
    assert sheet["I6"].value.startswith("The goal is to expand the AI Assistant")
    assert sheet["A6"].value == "AI Assistant"


def test_sheet_route_is_get_only(client, monkeypatch):
    monkeypatch.setattr(
        "backend.routers.jira.ai_document",
        lambda **kwargs: {"sections": [], "summary": {"issues": 0, "epics": 0}},
    )
    page = client.get("/api/jira/sheet")
    assert page.status_code == 200
    assert page.json()["rows"] == []
    book = client.get("/api/jira/sheet.xlsx")
    assert book.status_code == 200
    assert book.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert book.content[:2] == b"PK"
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/jira/sheet").status_code == 405
        assert getattr(client, method)("/api/jira/sheet.xlsx").status_code == 405


def test_features_route_allows_get_only(client, monkeypatch):
    monkeypatch.setattr(
        "backend.routers.jira.feature_board",
        lambda **kwargs: {"modules": [], "summary": {"issues": 0, "modules": 0, "todo": 0, "in_progress": 0, "done": 0}},
    )
    assert client.get("/api/jira/features").status_code == 200
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/jira/features").status_code == 405
        assert getattr(client, method)("/api/jira/ai").status_code == 405
