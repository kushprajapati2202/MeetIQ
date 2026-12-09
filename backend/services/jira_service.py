"""Read-only Jira client and the AI work document.

Every call leaves this process as HTTP GET. POST, PUT, PATCH and DELETE are
refused before a socket is opened. There is no request body.
"""
import base64
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, defaultdict

from backend.config import JIRA_API_TOKEN, JIRA_BASE_URL, JIRA_EMAIL, JIRA_MODULE_FIELD

ALLOWED_METHODS = frozenset({"GET"})
PAGE_SIZE = 100
OPEN_LIMIT = 1000
DONE_LIMIT = 400
CACHE_SECONDS = 180

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}


class JiraReadOnlyError(Exception):
    """A write, or anything other than a Jira REST read, was refused."""


class JiraConfigError(Exception):
    """JIRA_BASE_URL, JIRA_EMAIL or JIRA_API_TOKEN is missing."""


class JiraError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class ReadOnlyJiraClient:
    def __init__(self, base_url: str, email: str, token: str, transport=None):
        self.base_url = base_url.rstrip("/")
        self.email = email
        self.token = token
        # Tests pass a callable(method, url, params) -> dict. Production uses GET.
        self.transport = transport
        self._module_field = None

    @classmethod
    def from_env(cls) -> "ReadOnlyJiraClient":
        if not JIRA_BASE_URL or not JIRA_EMAIL or not JIRA_API_TOKEN:
            raise JiraConfigError(
                "Jira is not configured. Set JIRA_BASE_URL, JIRA_EMAIL and JIRA_API_TOKEN."
            )
        if not JIRA_BASE_URL.startswith("https://"):
            raise JiraConfigError("JIRA_BASE_URL must start with https://.")
        return cls(JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN)

    def get_json(self, path: str, params: dict | None = None) -> dict | list:
        return self.request("GET", path, params)

    def open_get(self, path: str):
        """Open a GET response so a file can be streamed. The caller closes it."""
        return self.request("GET", path, raw=True)

    def request(self, method: str, path: str, params: dict | None = None, *, raw: bool = False):
        method = (method or "").upper()
        if method not in ALLOWED_METHODS:
            raise JiraReadOnlyError(f"Jira access is read-only. Refused {method} {path}")
        if not path.startswith("/rest/api/"):
            raise JiraReadOnlyError(f"Only Jira REST read endpoints are allowed. Refused {path}")
        url = self.base_url + path
        if self.transport is not None:
            return self.transport(method, url, params)
        if raw:
            return _http_open(url, params, self.email, self.token)
        return _http_get(url, params, self.email, self.token)

    def module_field_id(self) -> str | None:
        if JIRA_MODULE_FIELD:
            return JIRA_MODULE_FIELD
        if self._module_field is not None:
            return self._module_field or None
        fields = self.get_json("/rest/api/3/field")
        found = ""
        if isinstance(fields, list):
            for field in fields:
                if (field.get("name") or "").strip().lower() == "modules" and field.get("id"):
                    found = field["id"]
                    break
        self._module_field = found
        return found or None


def _auth_request(url: str, params: dict | None, email: str, token: str, accept: str):
    if params:
        url = url + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    raw = base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
    return urllib.request.Request(
        url,
        method="GET",
        headers={
            "Authorization": f"Basic {raw}",
            "Accept": accept,
            "User-Agent": "smartmom-feature-tracker",
        },
    )


def _http_open(url: str, params: dict | None, email: str, token: str):
    req = _auth_request(url, params, email, token, "*/*")
    try:
        return urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as exc:
        _raise_http(exc)
    except urllib.error.URLError as exc:
        raise JiraError(f"Could not reach Jira: {exc.reason}", 502) from exc


def _http_get(url: str, params: dict | None, email: str, token: str):
    req = _auth_request(url, params, email, token, "application/json")
    try:
        with urllib.request.urlopen(req, timeout=45) as res:
            import json
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        _raise_http(exc)
    except urllib.error.URLError as exc:
        raise JiraError(f"Could not reach Jira: {exc.reason}", 502) from exc


def _raise_http(exc: urllib.error.HTTPError):
    if exc.code == 401:
        raise JiraError("Jira rejected the API token. Check JIRA_EMAIL and JIRA_API_TOKEN.", 401) from exc
    if exc.code == 403:
        raise JiraError("Jira refused this read.", 403) from exc
    if exc.code == 404:
        raise JiraError("Jira could not find that item.", 404) from exc
    if exc.code == 429:
        raise JiraError("Jira is rate-limiting reads. Wait a moment and refresh.", 429) from exc
    raise JiraError(f"Jira returned {exc.code}.", exc.code if 400 <= exc.code < 600 else 502) from exc


def feature_board(scope: str = "open", refresh: bool = False, client: ReadOnlyJiraClient | None = None) -> dict:
    scope = scope if scope in ("open", "done") else "open"
    own_client = client is None
    if own_client and not refresh:
        with _lock:
            hit = _cache.get(scope)
            if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
                return hit[1]
    client = client or ReadOnlyJiraClient.from_env()
    payload = _build_board(client, scope)
    if own_client:
        with _lock:
            _cache[scope] = (time.monotonic(), payload)
    return payload


def _build_board(client: ReadOnlyJiraClient, scope: str) -> dict:
    me = client.get_json("/rest/api/3/myself")
    account = me.get("displayName") or me.get("emailAddress") or "" if isinstance(me, dict) else ""
    field_id = client.module_field_id()
    jql, limit = _jql(field_id, scope)
    fields = ["summary", "status", "issuetype", "priority", "assignee", "project", "updated", "components"]
    if field_id:
        fields.append(field_id)
    issues, truncated = _search(client, jql, fields, limit)
    normalised = []
    for issue in issues:
        row = _normalise(issue, field_id, client.base_url)
        if row and row["modules"]:
            normalised.append(row)
    modules = _group(normalised)
    projects = _projects(normalised)
    summary = {
        "issues": len(normalised),
        "modules": len(modules),
        "todo": sum(1 for i in normalised if i["status_category"] == "new"),
        "in_progress": sum(1 for i in normalised if i["status_category"] == "indeterminate"),
        "done": sum(1 for i in normalised if i["status_category"] == "done"),
    }
    return {
        "site": client.base_url,
        "account": account,
        "scope": scope,
        "truncated": truncated,
        "read_only": True,
        "summary": summary,
        "projects": projects,
        "modules": modules,
    }


def _jql(field_id: str | None, scope: str) -> tuple[str, int]:
    if field_id and field_id.startswith("customfield_"):
        clause = f"cf[{field_id.split('_', 1)[1]}] is not EMPTY"
    elif field_id:
        clause = f'"{field_id}" is not EMPTY'
    else:
        clause = "component is not EMPTY"
    status = "statusCategory = Done" if scope == "done" else "statusCategory != Done"
    limit = DONE_LIMIT if scope == "done" else OPEN_LIMIT
    return f"{clause} AND {status} ORDER BY updated DESC", limit


def _search(client: ReadOnlyJiraClient, jql: str, fields: list[str], limit: int) -> tuple[list, bool]:
    collected = []
    page_token = None
    truncated = False
    while len(collected) < limit:
        params = {
            "jql": jql,
            "maxResults": min(PAGE_SIZE, limit - len(collected)),
            "fields": ",".join(fields),
        }
        if page_token:
            params["nextPageToken"] = page_token
        data = client.get_json("/rest/api/3/search/jql", params)
        if not isinstance(data, dict):
            break
        batch = data.get("issues") or []
        collected.extend(batch)
        page_token = data.get("nextPageToken")
        if data.get("isLast") or not page_token or not batch:
            break
    else:
        truncated = True
    if len(collected) > limit:
        collected = collected[:limit]
        truncated = True
    return collected, truncated


def _normalise(issue: dict, field_id: str | None, base_url: str) -> dict | None:
    fields = issue.get("fields") or {}
    key = issue.get("key") or ""
    if not key:
        return None
    status = fields.get("status") or {}
    category = (status.get("statusCategory") or {}).get("key") or "new"
    if category not in ("new", "indeterminate", "done"):
        category = "new"
    project = fields.get("project") or {}
    assignee = fields.get("assignee") or {}
    priority = fields.get("priority") or {}
    issue_type = fields.get("issuetype") or {}
    return {
        "key": key,
        "url": f"{base_url}/browse/{key}",
        "summary": fields.get("summary") or "",
        "type": issue_type.get("name") or "",
        "status": status.get("name") or "",
        "status_category": category,
        "project": project.get("key") or "",
        "project_name": project.get("name") or "",
        "assignee": assignee.get("displayName") or "",
        "priority": priority.get("name") or "",
        "updated": _iso(fields.get("updated") or ""),
        "modules": _module_names(fields, field_id),
    }


def _module_names(fields: dict, field_id: str | None) -> list[str]:
    names = []
    raw = fields.get(field_id) if field_id else None
    if isinstance(raw, dict):
        raw = [raw]
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                name = (item.get("value") or item.get("name") or "").strip()
            else:
                name = str(item).strip() if item else ""
            if name and name not in names:
                names.append(name)
    if names:
        return names
    for component in fields.get("components") or []:
        name = (component.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _group(issues: list[dict]) -> list[dict]:
    buckets: OrderedDict[str, list] = OrderedDict()
    for issue in issues:
        for name in issue["modules"]:
            buckets.setdefault(name, []).append(issue)
    modules = []
    for name, rows in buckets.items():
        modules.append({
            "name": name,
            "total": len(rows),
            "todo": sum(1 for i in rows if i["status_category"] == "new"),
            "in_progress": sum(1 for i in rows if i["status_category"] == "indeterminate"),
            "done": sum(1 for i in rows if i["status_category"] == "done"),
            "issues": rows,
        })
    modules.sort(key=lambda m: (-m["total"], m["name"].lower()))
    return modules


def _projects(issues: list[dict]) -> list[dict]:
    counts: OrderedDict[str, dict] = OrderedDict()
    for issue in issues:
        key = issue["project"] or "?"
        row = counts.get(key)
        if row is None:
            counts[key] = {"key": key, "name": issue["project_name"] or key, "count": 1}
        else:
            row["count"] += 1
    return sorted(counts.values(), key=lambda p: (-p["count"], p["key"]))


def _iso(value: str) -> str:
    if len(value) >= 5 and value[-5] in "+-" and value[-3] != ":":
        return value[:-2] + ":" + value[-2:]
    return value


# ---------------------------------------------------------------------------
# AI work, collected into one document
# ---------------------------------------------------------------------------
# The AI project has epics, but a lot of assistant, API and integration work
# was filed as its own case and never linked. This read pulls those cases
# back under the epic they belong to, and keeps the unlinked ones visible.

AI_LIMIT = 800
OUTSIDE_LIMIT = 80
EPIC_LINK_FIELD = "customfield_10008"
_STATUS_RANK = {"indeterminate": 0, "new": 1, "done": 2}
_SECTION_ORDER = ("assistant", "api", "integration", "product")
_SECTIONS = {
    "assistant": ("AI Assistant", "The assistant, its guardrails, and the cases written about how it behaves."),
    "api": ("APIs", "The APIs the assistant and the other AI features call."),
    "integration": ("Integrations", "How AI is wired into WolfPAC modules and the systems around them."),
    "product": ("AI in the product", "Contract scan, scorecards, control mapping, summaries, and every other place AI is used."),
}
_TAG_PATTERNS = (
    ("assistant", re.compile(r"\b(ai assistant|assistants?|guardrails?|chatbots?)\b", re.I)),
    # "AI API" is the model service. A real API case says API on its own:
    # "API Integration", "the API", "API access".
    ("api", re.compile(r"(?<!ai )\b(apis?|endpoints?|webhooks?)\b", re.I)),
    ("integration", re.compile(r"\bintegrations?\b", re.I)),
)
_OUTSIDE_JQL = (
    'project != AI AND issuetype in (Epic, Story, Feature, "New Feature", Improvement, Task, Bug) '
    'AND (summary ~ "\\"AI Assistant\\"" OR summary ~ "\\"AI-powered\\"" OR summary ~ "\\"AI Contract\\"" '
    'OR summary ~ "OpenAI" OR summary ~ "guardrail" OR summary ~ "\\"LLM\\"") '
    "ORDER BY updated DESC"
)


def classify_text(text: str) -> list[str]:
    """Tags a piece of writing as assistant, API, integration, or general product AI."""
    found = [name for name, pattern in _TAG_PATTERNS if pattern.search(text or "")]
    return found or ["product"]


def primary_section(tags: list[str]) -> str:
    for name in _SECTION_ORDER:
        if name in tags:
            return name
    return "product"


def adf_to_text(node, limit: int = 900) -> str:
    """Flatten Atlassian document JSON into plain text."""
    parts: list[str] = []

    def walk(n, ordered=False, index=1):
        if isinstance(n, list):
            for child in n:
                walk(child)
            return
        if not isinstance(n, dict):
            return
        kind = n.get("type")
        if kind == "text":
            parts.append(n.get("text") or "")
            return
        if kind == "hardBreak":
            parts.append("\n")
            return
        if kind == "mention":
            parts.append((n.get("attrs") or {}).get("text") or "")
            return
        if kind in ("media", "mediaInline", "mediaGroup"):
            alt = (n.get("attrs") or {}).get("alt") or ""
            parts.append(f"[{alt or 'image'}]")
            for child in n.get("content") or []:
                walk(child)
            return
        if kind == "listItem":
            parts.append("\n- ")
            for child in n.get("content") or []:
                walk(child)
            return
        if kind == "orderedList":
            for i, child in enumerate(n.get("content") or [], 1):
                parts.append(f"\n{i}. ")
                for grandchild in child.get("content") or []:
                    walk(grandchild)
            return
        if kind in ("paragraph", "heading"):
            for child in n.get("content") or []:
                walk(child)
            parts.append("\n")
            return
        for child in n.get("content") or []:
            walk(child)

    walk(node)
    text = re.sub(r"[ \t]+\n", "\n", "".join(parts))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return _clip(text, limit)


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    clipped = text[:limit].rsplit(" ", 1)[0]
    return (clipped or text[:limit]).rstrip() + "…"


def ai_document(refresh: bool = False, client: ReadOnlyJiraClient | None = None) -> dict:
    own_client = client is None
    if own_client and not refresh:
        with _lock:
            hit = _cache.get("ai-doc")
            if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
                return hit[1]
    client = client or ReadOnlyJiraClient.from_env()
    me = client.get_json("/rest/api/3/myself")
    account = me.get("displayName") or "" if isinstance(me, dict) else ""
    fields = "summary,description,status,issuetype,assignee,project,updated,parent,comment,attachment," + EPIC_LINK_FIELD
    field_list = [part.strip() for part in fields.split(",") if part.strip()]
    project_issues, truncated = _search(client, "project = AI ORDER BY updated DESC", field_list, AI_LIMIT)
    try:
        outside, outside_truncated = _search(client, _OUTSIDE_JQL, field_list, OUTSIDE_LIMIT)
    except JiraError:
        outside, outside_truncated = [], False
    normalised = []
    for raw, is_outside in [(issue, False) for issue in project_issues] + [(issue, True) for issue in outside]:
        row = _normalise_ai(raw, client.base_url)
        if row:
            row["outside"] = is_outside
            normalised.append(row)
    payload = assemble_ai_document(normalised, client.base_url, account)
    payload["truncated"] = truncated or outside_truncated
    if own_client:
        with _lock:
            _cache["ai-doc"] = (time.monotonic(), payload)
    return payload


def _normalise_ai(issue: dict, base_url: str) -> dict | None:
    fields = issue.get("fields") or {}
    key = issue.get("key") or ""
    if not key:
        return None
    status = fields.get("status") or {}
    category = (status.get("statusCategory") or {}).get("key") or "new"
    if category not in _STATUS_RANK:
        category = "new"
    project = fields.get("project") or {}
    assignee = fields.get("assignee") or {}
    issue_type = fields.get("issuetype") or {}
    parent = fields.get("parent") or {}
    epic_link = fields.get(EPIC_LINK_FIELD) or ""
    if isinstance(epic_link, dict):
        epic_link = epic_link.get("key") or epic_link.get("value") or ""
    limit = 1200 if (issue_type.get("name") or "") == "Epic" else 500
    comments, comment_total = _comments(fields.get("comment"))
    return {
        "key": key,
        "url": f"{base_url}/browse/{key}",
        "summary": fields.get("summary") or "",
        "description": _description(fields.get("description"), limit),
        "type": issue_type.get("name") or "",
        "status": status.get("name") or "",
        "status_category": category,
        "project": project.get("key") or "",
        "project_name": project.get("name") or "",
        "assignee": assignee.get("displayName") or "",
        "updated": _iso(fields.get("updated") or ""),
        "parent": parent.get("key") or "" if isinstance(parent, dict) else "",
        "epic_link": str(epic_link or ""),
        "comments": comments,
        "comment_total": comment_total,
        "attachments": _attachments(fields.get("attachment")),
        "outside": False,
    }


def _comments(field, limit_each: int = 800, max_comments: int = 40) -> tuple[list[dict], int]:
    if not isinstance(field, dict):
        return [], 0
    rows = []
    for item in (field.get("comments") or [])[:max_comments]:
        if not isinstance(item, dict):
            continue
        rows.append({
            "id": str(item.get("id") or ""),
            "author": (item.get("author") or {}).get("displayName") or "",
            "created": _iso(item.get("created") or ""),
            "body": _description(item.get("body"), limit_each),
        })
    total = field.get("total")
    try:
        total = int(total)
    except (TypeError, ValueError):
        total = len(rows)
    return rows, max(total, len(rows))


def _attachments(field) -> list[dict]:
    rows = []
    for item in field or []:
        if not isinstance(item, dict):
            continue
        attachment_id = str(item.get("id") or "")
        if not ATTACHMENT_ID.fullmatch(attachment_id):
            continue
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        rows.append({
            "id": attachment_id,
            "filename": item.get("filename") or "file",
            "mime": item.get("mimeType") or "",
            "size": size,
            "author": (item.get("author") or {}).get("displayName") or "",
            "created": _iso(item.get("created") or ""),
            "reading": _cached_attachment_reading(attachment_id),
        })
    return rows


def _cached_attachment_reading(attachment_id: str) -> str:
    from backend.services.jira_readings import cached_reading
    return cached_reading(attachment_id)


_ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9]+-\d+")
ATTACHMENT_ID = re.compile(r"\d{1,20}")
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024


def issue_comments(issue_key: str, client: ReadOnlyJiraClient | None = None) -> dict:
    """Every comment on one case. Search only returns a page when a case has many."""
    if not _ISSUE_KEY.fullmatch(issue_key or ""):
        raise JiraReadOnlyError("Refused issue key")
    client = client or ReadOnlyJiraClient.from_env()
    collected = []
    start = 0
    total = None
    while total is None or start < total:
        page = client.get_json(f"/rest/api/3/issue/{issue_key}/comment", {"startAt": start, "maxResults": 100})
        if not isinstance(page, dict):
            break
        batch, page_total = _comments(page, max_comments=100)
        collected.extend(batch)
        total = page_total
        start += len(batch) or 100
        if not batch or len(collected) >= 200:
            break
    return {"key": issue_key, "comments": collected[:200], "total": total or len(collected)}


def attachment_meta(attachment_id: str, client: ReadOnlyJiraClient | None = None) -> dict:
    if not ATTACHMENT_ID.fullmatch(attachment_id or ""):
        raise JiraReadOnlyError("Refused attachment id")
    client = client or ReadOnlyJiraClient.from_env()
    meta = client.get_json(f"/rest/api/3/attachment/{attachment_id}")
    if not isinstance(meta, dict):
        raise JiraError("Jira could not find that item.", 404)
    try:
        size = int(meta.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size > MAX_ATTACHMENT_BYTES:
        raise JiraError("This file is over 50 MB. Open the Jira case to download it.", 413)
    return {
        "id": attachment_id,
        "filename": meta.get("filename") or "attachment",
        "mime": meta.get("mimeType") or "application/octet-stream",
        "size": size,
        "client": client,
    }


def _description(value, limit: int) -> str:
    if isinstance(value, dict):
        return adf_to_text(value, limit)
    if isinstance(value, str):
        return _clip(value, limit)
    return ""


def assemble_ai_document(issues: list[dict], site: str = "", account: str = "") -> dict:
    """Group normalised issues into assistant, API, integration and product chapters."""
    epics = [dict(issue) for issue in issues if issue.get("type") == "Epic"]
    rest = [dict(issue) for issue in issues if issue.get("type") != "Epic"]
    epic_keys = {epic["key"] for epic in epics}
    by_key = {issue["key"]: issue for issue in rest}

    def epic_of(key: str, seen: set[str]) -> str:
        if key in epic_keys:
            return key
        issue = by_key.get(key)
        if not issue or key in seen:
            return ""
        parent = issue.get("parent") or ""
        if parent:
            found = epic_of(parent, seen | {key})
            if found:
                return found
        link = issue.get("epic_link") or ""
        return link if link in epic_keys else ""

    for issue in rest:
        parent = issue.get("parent") or ""
        if parent in epic_keys:
            issue["epic_key"] = parent
        else:
            issue["epic_key"] = epic_of(issue["key"], set())

    def root_child(issue: dict, seen: set[str]) -> str:
        parent = by_key.get(issue.get("parent") or "")
        if parent and parent.get("epic_key") and issue["key"] not in seen:
            return root_child(parent, seen | {issue["key"]})
        return issue["key"]

    children_of: dict[str, list] = defaultdict(list)
    loose_by_section: dict[str, list] = defaultdict(list)
    for issue in rest:
        if not issue.get("epic_key"):
            tags = classify_text(f"{issue.get('summary', '')}\n{issue.get('description', '')}")
            loose_by_section[primary_section(tags)].append(_public_issue(issue, tags))
            continue
        top = root_child(issue, set())
        if top == issue["key"]:
            children_of[issue["epic_key"]].append(issue)
        else:
            children_of[top].append(_public_issue(issue))

    epic_cards = []
    for epic in epics:
        direct = children_of.get(epic["key"], [])
        child_cards = []
        blob = [epic.get("summary") or "", epic.get("description") or ""]
        for child in direct:
            nested = _sort_issues(children_of.get(child["key"], []))
            blob.append(child.get("summary") or "")
            blob.extend(item.get("summary") or "" for item in nested)
            child_cards.append(_public_issue(child, nested=nested))
        tags = classify_text("\n".join(blob))
        card = _public_issue(epic, tags)
        card["children"] = _sort_issues(child_cards)
        card["section"] = primary_section(tags)
        epic_cards.append(card)

    sections = []
    for section_id in _SECTION_ORDER:
        name, blurb = _SECTIONS[section_id]
        section_epics = _sort_issues([card for card in epic_cards if card["section"] == section_id])
        loose = _sort_issues(loose_by_section.get(section_id, []))
        sections.append({
            "id": section_id,
            "name": name,
            "blurb": blurb,
            "epics": section_epics,
            "loose": loose,
        })

    no_epic = sum(1 for section in sections for issue in section["loose"] if not issue.get("outside") and issue.get("type") != "Sub-task")
    all_cases = [issue for issue in issues if issue.get("type") != "Sub-task"]
    return {
        "site": site,
        "account": account,
        "read_only": True,
        "truncated": False,
        "summary": {
            "issues": len(all_cases),
            "epics": len(epics),
            "open": sum(1 for issue in all_cases if issue.get("status_category") != "done"),
            "in_progress": sum(1 for issue in all_cases if issue.get("status_category") == "indeterminate"),
            "no_epic": no_epic,
            "outside": sum(1 for issue in issues if issue.get("outside")),
        },
        "sections": sections,
    }


def _public_issue(issue: dict, tags: list[str] | None = None, nested: list | None = None) -> dict:
    row = {
        "key": issue.get("key") or "",
        "url": issue.get("url") or "",
        "summary": issue.get("summary") or "",
        "description": issue.get("description") or "",
        "type": issue.get("type") or "",
        "status": issue.get("status") or "",
        "status_category": issue.get("status_category") or "new",
        "project": issue.get("project") or "",
        "project_name": issue.get("project_name") or "",
        "assignee": issue.get("assignee") or "",
        "updated": issue.get("updated") or "",
        "outside": bool(issue.get("outside")),
        "comments": issue.get("comments") or [],
        "comment_total": issue.get("comment_total") or len(issue.get("comments") or []),
        "attachments": issue.get("attachments") or [],
        "tags": tags if tags is not None else classify_text(f"{issue.get('summary', '')}\n{issue.get('description', '')}"),
    }
    if nested is not None:
        row["children"] = nested
    return row


def _sort_issues(issues: list[dict]) -> list[dict]:
    return sorted(issues, key=lambda issue: (
        _STATUS_RANK.get(issue.get("status_category") or "new", 1),
        (issue.get("summary") or "").lower(),
    ))
