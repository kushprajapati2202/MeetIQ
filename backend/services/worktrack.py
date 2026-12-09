"""
Feature journey: how features were built, ticket by ticket, from any tracker.

Every source is turned into the same plain work items, so the journey and the
page never know where the tickets came from:

    {id, title, type, status, state, created, resolved, assignee, url,
     parent, parent_title, labels, components, project, project_name,
     description, comments: [{author, date, body}], history: [{date, from, to, by}]}

`state` is todo / doing / done. Dates are ISO strings (YYYY-MM-DD...).

Sources:
  - Jira: any site and any query (read-only, through jira_service's client).
  - Files: a CSV or JSON export from any tool (Jira, GitHub, Linear, Azure
    DevOps, a spreadsheet). Columns are recognised by their usual names.
"""
import csv
import io
import json
import re
import statistics
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from backend.config import STORAGE_DIR

FILES_DIR = STORAGE_DIR / "worktrack"
MAX_ITEMS = 2000
DESCRIPTION_CHARS = 2500
COMMENT_CHARS = 1200
MAX_COMMENTS = 60
GROUPINGS = ("feature", "label", "component", "project", "type", "assignee")
NO_GROUP = {"feature": "Not in a feature", "label": "No label", "component": "No component",
            "project": "No project", "type": "No type", "assignee": "Unassigned"}
# Types that are a feature in their own right when they have no parent.
FEATURE_TYPES = {"epic", "feature", "new feature", "initiative", "milestone", "theme"}


# ---------------------------------------------------------------------------
# Normalising
# ---------------------------------------------------------------------------
_DONE = re.compile(r"\b(done|closed|resolved|complete[d]?|released|merged|fixed|shipped|deployed|cancel+ed|won'?t ?(do|fix)|rejected|"
                   r"verified|certified|accepted|live|in production|signed ?off)\b", re.I)
_DOING = re.compile(r"\b(progress|review|testing|test|qa|uat|dev(elopment)?|doing|active|started|blocked|implement\w*|staging|verify\w*|verification|ready for|processing)\b", re.I)


def state_of(status: str, resolved: str = "") -> str:
    """todo / doing / done from a status name (any tracker's wording)."""
    if resolved or _DONE.search(status or ""):
        return "done"
    if _DOING.search(status or ""):
        return "doing"
    return "todo"


_DATE_FORMATS = (
    "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
    "%d/%b/%y %I:%M %p", "%d/%b/%Y %I:%M %p", "%d/%b/%y", "%d %b %Y", "%b %d, %Y",
    "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M", "%m/%d/%Y", "%d-%m-%Y", "%d.%m.%Y",
)


def iso_date(value) -> str:
    """YYYY-MM-DD from the date formats trackers export, or ''."""
    if not value:
        return ""
    if isinstance(value, (int, float)):  # epoch seconds or milliseconds
        secs = value / 1000 if value > 10**11 else value
        return datetime.utcfromtimestamp(secs).date().isoformat()
    text = str(value).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    text = re.sub(r"([+-]\d{2}):?(\d{2})$", r"\1\2", text.replace("Z", "+0000"))
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _clip(text, limit: int) -> str:
    text = re.sub(r"\n{3,}", "\n\n", str(text or "")).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def make_item(**fields) -> Dict:
    comments = [{"author": str(c.get("author") or "").strip(), "date": iso_date(c.get("date")),
                 "body": _clip(c.get("body"), COMMENT_CHARS)}
                for c in (fields.get("comments") or []) if str(c.get("body") or "").strip()]
    history = [{"date": iso_date(h.get("date")), "from": str(h.get("from") or ""), "to": str(h.get("to") or ""),
                "by": str(h.get("by") or "")} for h in (fields.get("history") or []) if h.get("to")]
    item = {
        "id": str(fields.get("id") or "").strip(),
        "title": str(fields.get("title") or "").strip(),
        "type": str(fields.get("type") or "").strip(),
        "status": str(fields.get("status") or "").strip(),
        "created": iso_date(fields.get("created")),
        "resolved": iso_date(fields.get("resolved")),
        "assignee": str(fields.get("assignee") or "").strip(),
        "url": str(fields.get("url") or "").strip(),
        "parent": str(fields.get("parent") or "").strip(),
        "parent_title": str(fields.get("parent_title") or "").strip(),
        "parent_type": str(fields.get("parent_type") or "").strip(),
        "labels": [str(x).strip() for x in fields.get("labels") or [] if str(x).strip()],
        "components": [str(x).strip() for x in fields.get("components") or [] if str(x).strip()],
        "project": str(fields.get("project") or "").strip(),
        "project_name": str(fields.get("project_name") or "").strip(),
        "description": _clip(fields.get("description"), DESCRIPTION_CHARS),
        "comments": sorted(comments, key=lambda c: c["date"])[-MAX_COMMENTS:],
        "history": sorted(history, key=lambda h: h["date"]),
    }
    item["state"] = fields.get("state") or state_of(item["status"], item["resolved"])
    if item["state"] != "done":
        item["resolved"] = ""
    return item


# ---------------------------------------------------------------------------
# Jira source
# ---------------------------------------------------------------------------
JIRA_FIELDS = ["summary", "issuetype", "status", "created", "resolutiondate", "assignee",
               "parent", "labels", "components", "project", "description", "comment", "updated"]
_jira_cache: Dict[str, tuple] = {}
_jira_lock = threading.Lock()
JIRA_CACHE_SECONDS = 180


def jira_available() -> bool:
    from backend.config import JIRA_API_TOKEN, JIRA_BASE_URL, JIRA_EMAIL
    return bool(JIRA_BASE_URL and JIRA_EMAIL and JIRA_API_TOKEN)


def _jira_epic_link(client) -> Optional[str]:
    """The classic 'Epic Link' custom field of this site, if it has one."""
    if getattr(client, "_epic_link_field", None) is None:
        found = ""
        fields = client.get_json("/rest/api/3/field")
        for f in fields if isinstance(fields, list) else []:
            if (f.get("name") or "").strip().lower() == "epic link" and f.get("id"):
                found = f["id"]
                break
        client._epic_link_field = found
    return client._epic_link_field or None


def _jira_text(value) -> str:
    from backend.services.jira_service import adf_to_text
    if isinstance(value, (dict, list)):
        return adf_to_text(value, limit=DESCRIPTION_CHARS * 2)
    return str(value or "")


def _jira_history(raw: Dict) -> List[Dict]:
    """Status changes, from the issue's changelog: how the ticket moved."""
    out = []
    for h in ((raw.get("changelog") or {}).get("histories") or []):
        for change in h.get("items") or []:
            if (change.get("field") or "").lower() == "status":
                out.append({"date": h.get("created"), "from": change.get("fromString"),
                            "to": change.get("toString"), "by": (h.get("author") or {}).get("displayName")})
    return out


def _jira_item(raw: Dict, base_url: str, epic_field: Optional[str]) -> Optional[Dict]:
    f = raw.get("fields") or {}
    key = raw.get("key")
    if not key:
        return None
    status = f.get("status") or {}
    category = (status.get("statusCategory") or {}).get("key")
    state = {"done": "done", "indeterminate": "doing", "new": "todo"}.get(category)
    parent = f.get("parent") or {}
    pf = parent.get("fields") or {}
    epic = f.get(epic_field) if epic_field else None
    if isinstance(epic, dict):
        epic = epic.get("key") or epic.get("value")
    project = f.get("project") or {}
    return make_item(
        id=key, title=f.get("summary"), type=(f.get("issuetype") or {}).get("name"),
        status=status.get("name"), state=state,
        created=f.get("created"), resolved=f.get("resolutiondate") or (f.get("updated") if state == "done" else ""),
        assignee=(f.get("assignee") or {}).get("displayName"), url=f"{base_url}/browse/{key}",
        parent=parent.get("key") or epic or "", parent_title=pf.get("summary") or "",
        parent_type=(pf.get("issuetype") or {}).get("name") or ("Epic" if epic and not parent else ""),
        labels=f.get("labels"), components=[c.get("name") for c in f.get("components") or []],
        project=project.get("key"), project_name=project.get("name"),
        description=_jira_text(f.get("description")),
        comments=[{"author": (c.get("author") or {}).get("displayName"), "date": c.get("created"),
                   "body": _jira_text(c.get("body"))}
                  for c in ((f.get("comment") or {}).get("comments") or [])],
        history=_jira_history(raw),
    )


def _jira_search(client, jql: str, fields: List[str], limit: int) -> tuple:
    """Search with each issue's changelog, so status changes come along."""
    collected, token, truncated = [], None, False
    while len(collected) < limit:
        params = {"jql": jql, "maxResults": min(100, limit - len(collected)),
                  "fields": ",".join(fields), "expand": "changelog"}
        if token:
            params["nextPageToken"] = token
        data = client.get_json("/rest/api/3/search/jql", params)
        if not isinstance(data, dict):
            break
        batch = data.get("issues") or []
        collected.extend(batch)
        token = data.get("nextPageToken")
        if data.get("isLast") or not token or not batch:
            break
    else:
        truncated = True
    return collected[:limit], truncated


def jira_items(query: str, refresh: bool = False, client=None) -> Dict:
    """Work items for a JQL query, plus the parents they point at (fetched
    separately when the query didn't include them), so features can be found
    however deep the tickets nest."""
    from backend.services.jira_service import ReadOnlyJiraClient
    query = (query or "").strip() or default_jira_query()
    own = client is None
    if own and not refresh:
        with _jira_lock:
            hit = _jira_cache.get(query)
            if hit and time.monotonic() - hit[0] < JIRA_CACHE_SECONDS:
                return hit[1]
    client = client or ReadOnlyJiraClient.from_env()
    epic_field = _jira_epic_link(client)
    fields = JIRA_FIELDS + ([epic_field] if epic_field else [])
    raws, truncated = _jira_search(client, query, fields, MAX_ITEMS)
    items = [i for i in (_jira_item(r, client.base_url, epic_field) for r in raws) if i]

    # Parents outside the query (e.g. the epic of a story): up to three levels.
    known = {i["id"] for i in items}
    ancestors: List[Dict] = []
    for _ in range(3):
        missing = sorted({i["parent"] for i in items + ancestors if i["parent"] and i["parent"] not in known})
        if not missing:
            break
        for start in range(0, len(missing), 100):
            batch = missing[start:start + 100]
            found, _t = _jira_search(client, f"key in ({','.join(batch)})", fields, len(batch))
            for r in found:
                a = _jira_item(r, client.base_url, epic_field)
                if a:
                    a["context_only"] = True  # shown as the feature, not counted as work
                    ancestors.append(a)
        known.update(missing)
    payload = {"items": items, "ancestors": ancestors, "truncated": truncated,
               "source": {"kind": "jira", "name": client.base_url.split("//")[-1], "query": query}}
    if own:
        with _jira_lock:
            _jira_cache[query] = (time.monotonic(), payload)
    return payload


def default_jira_query() -> str:
    import os
    return os.getenv("WORKTRACK_JIRA_QUERY", "").strip() or "created >= -365d ORDER BY created DESC"


# ---------------------------------------------------------------------------
# File source (CSV / JSON export from any tool)
# ---------------------------------------------------------------------------
# Column name (lower case, letters and digits only) -> field. First match wins.
COLUMN_NAMES = {
    "id": ["issuekey", "key", "id", "number", "issueid", "workitemid", "ticket", "ticketid", "identifier"],
    "title": ["summary", "title", "name", "subject", "task", "issue"],
    "type": ["issuetype", "type", "workitemtype", "kind", "category"],
    "status": ["status", "state", "stage", "column"],
    "created": ["created", "createdat", "createddate", "opened", "openedat", "start", "startdate", "datecreated"],
    "resolved": ["resolved", "resolveddate", "resolutiondate", "closed", "closedat", "closeddate", "completed",
                 "completedat", "completeddate", "done", "donedate", "finished", "enddate", "end", "mergedat"],
    "assignee": ["assignee", "assignees", "assignedto", "owner", "responsible"],
    "url": ["url", "link", "htmlurl", "weburl"],
    "parent": ["epiclink", "epic", "feature", "parent", "parentid", "parentissue", "parentkey", "milestone",
               "initiative", "customfieldepiclink"],
    "parent_title": ["parentsummary", "epicname", "epictitle", "parenttitle", "featurename"],
    "description": ["description", "body", "details", "notes", "acceptancecriteria"],
    "comments": ["comment", "comments", "discussion", "history"],
    "labels": ["labels", "label", "tags", "tag"],
    "components": ["components", "component", "areapath", "area", "module", "modules"],
    "project": ["project", "projectkey", "repository", "repo", "team", "board"],
}


def _norm_col(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _split_list(value) -> List[str]:
    if isinstance(value, list):
        return [v.get("name") if isinstance(v, dict) else str(v) for v in value]
    return [p for p in re.split(r"[;,|]\s*", str(value or "")) if p.strip()]


_JIRA_CSV_COMMENT = re.compile(r"^(\d{1,2}/\w{3}/\d{2,4} \d{1,2}:\d{2} [AP]M);([^;]*);(.*)$", re.S)


def _comments_from(value) -> List[Dict]:
    """Comment cells: Jira CSV ("date;author;body", one column per comment),
    JSON lists of {author, created, body}, or plain text."""
    out = []
    for v in value if isinstance(value, list) else [value]:
        if isinstance(v, dict):
            author = v.get("author")
            out.append({"author": author.get("displayName") or author.get("login") if isinstance(author, dict) else author,
                        "date": v.get("created") or v.get("created_at") or v.get("date"),
                        "body": _jira_text(v.get("body") or v.get("text"))})
            continue
        text = str(v or "").strip()
        if not text:
            continue
        m = _JIRA_CSV_COMMENT.match(text)
        out.append({"author": m.group(2), "date": m.group(1), "body": m.group(3)} if m
                   else {"author": "", "date": "", "body": text})
    return out


def items_from_rows(rows: List[Dict]) -> List[Dict]:
    """Rows (dicts of column -> value, repeated columns as lists) to work items."""
    if not rows:
        return []
    columns = {}
    for col in rows[0].keys():
        columns.setdefault(_norm_col(col), col)
    pick = {}
    for field, names in COLUMN_NAMES.items():
        for n in names:
            if n in columns:
                pick[field] = columns[n]
                break
    if "title" not in pick:
        raise ValueError("No title column found (looked for Summary, Title or Name).")
    items = []
    for n, row in enumerate(rows, 1):
        get = lambda f: row.get(pick[f]) if f in pick else None  # noqa: E731
        value = lambda f: (lambda v: v[0] if isinstance(v, list) and v else v)(get(f))  # noqa: E731
        parent = value("parent")
        if isinstance(parent, dict):  # e.g. a GitHub milestone object
            parent = parent.get("title") or parent.get("name") or parent.get("number")
        assignee = value("assignee")
        if isinstance(assignee, dict):
            assignee = assignee.get("login") or assignee.get("name")
        item = make_item(
            id=value("id") or f"#{n}", title=value("title"), type=value("type"), status=value("status"),
            created=value("created"), resolved=value("resolved"), assignee=assignee, url=value("url"),
            parent=parent, parent_title=value("parent_title"),
            labels=_split_list(get("labels")), components=_split_list(get("components")),
            project=value("project"),
            description=_jira_text(value("description")) if isinstance(value("description"), (dict, list))
            else value("description"),
            comments=_comments_from(get("comments")),
        )
        if item["title"]:
            items.append(item)
    # A parent given by name (a milestone, an epic name) rather than an id is a
    # feature of its own: give it a title so the journey can show it.
    ids = {i["id"] for i in items}
    for i in items:
        if i["parent"] and i["parent"] not in ids and not i["parent_title"]:
            i["parent_title"] = i["parent"]
    return items[:MAX_ITEMS]


def parse_file(name: str, data: bytes) -> List[Dict]:
    text = data.decode("utf-8-sig", errors="replace")
    if name.lower().endswith(".json") or text.lstrip()[:1] in "[{":
        doc = json.loads(text)
        if isinstance(doc, dict):  # {"issues": [...]} / {"items": [...]} / {"data": [...]}
            doc = next((v for v in doc.values() if isinstance(v, list)), [])
        rows = []
        for r in doc:
            if isinstance(r, dict) and isinstance(r.get("fields"), dict):  # Jira REST JSON
                f = r["fields"]
                r = {"key": r.get("key"), **{k: (v.get("name") if isinstance(v, dict) and "name" in v else v)
                                             for k, v in f.items()},
                     "parent": (f.get("parent") or {}).get("key"),
                     "parent summary": ((f.get("parent") or {}).get("fields") or {}).get("summary"),
                     "assignee": (f.get("assignee") or {}).get("displayName"),
                     "resolutiondate": f.get("resolutiondate"),
                     "comments": ((f.get("comment") or {}).get("comments")
                                  if isinstance(f.get("comment"), dict) else f.get("comment"))}
            if isinstance(r, dict):
                rows.append(r)
        return items_from_rows(rows)
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header:
        raise ValueError("The file is empty.")
    rows = []
    for values in reader:
        row: Dict = {}
        for col, v in zip(header, values):
            if col in row:  # repeated columns (Jira exports one "Labels" column per label)
                row[col] = (row[col] if isinstance(row[col], list) else [row[col]]) + [v]
            else:
                row[col] = v
        for col, v in row.items():
            if isinstance(v, list):
                row[col] = [x for x in v if x]
        rows.append(row)
    return items_from_rows(rows)


def save_file(name: str, data: bytes) -> Dict:
    items = parse_file(name, data)
    if not items:
        raise ValueError("No work items found in the file.")
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    fid = uuid.uuid4().hex[:12]
    meta = {"id": f"file:{fid}", "kind": "file", "name": Path(name).name[:120] or "Upload",
            "added": datetime.utcnow().isoformat(timespec="seconds"), "count": len(items)}
    (FILES_DIR / f"{fid}.json").write_text(json.dumps({**meta, "items": items}))
    return meta


def _file_path(source_id: str) -> Path:
    fid = source_id.split(":", 1)[-1]
    if not re.fullmatch(r"[0-9a-f]{12}", fid):
        raise FileNotFoundError(source_id)
    return FILES_DIR / f"{fid}.json"


def file_items(source_id: str) -> Dict:
    doc = json.loads(_file_path(source_id).read_text())
    return {"items": doc["items"], "ancestors": [], "truncated": False,
            "source": {"kind": "file", "name": doc["name"]}}


def delete_file(source_id: str) -> None:
    _file_path(source_id).unlink()


def list_files() -> List[Dict]:
    out = []
    for p in sorted(FILES_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            doc = json.loads(p.read_text())
            out.append({k: doc[k] for k in ("id", "kind", "name", "added", "count")})
        except Exception:
            continue
    return out


# ---------------------------------------------------------------------------
# The journey
# ---------------------------------------------------------------------------
def _feature_of(item: Dict, by_id: Dict[str, Dict]) -> tuple:
    """(id, title, url, type) of the top-most ancestor: sub-task -> story -> epic."""
    current, seen = item, set()
    while current.get("parent") and current["parent"] not in seen:
        seen.add(current["parent"])
        nxt = by_id.get(current["parent"])
        if nxt is None:  # parent known only by reference
            return (current["parent"], current.get("parent_title") or current["parent"], "",
                    current.get("parent_type") or "")
        current = nxt
    if current is item and not (item["type"].lower() in FEATURE_TYPES):
        return None
    return (current["id"], current["title"], current.get("url", ""), current.get("type", ""))


def _groups_of(item: Dict, group_by: str, by_id: Dict[str, Dict]) -> List[tuple]:
    """(key, title, url) of every group the item belongs to."""
    if group_by == "feature":
        f = _feature_of(item, by_id)
        return [f[:3]] if f else []
    if group_by == "label":
        return [(v, v, "") for v in item["labels"]]
    if group_by == "component":
        return [(v, v, "") for v in item["components"]]
    if group_by == "project":
        p = item["project"]
        return [(p, item["project_name"] or p, "")] if p else []
    if group_by == "type":
        return [(item["type"], item["type"], "")] if item["type"] else []
    if group_by == "assignee":
        return [(item["assignee"], item["assignee"], "")] if item["assignee"] else []
    raise ValueError(f"Group by one of: {', '.join(GROUPINGS)}")


def _week(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def _burnup(items: List[Dict], today: str) -> List[Dict]:
    """Cumulative items added and done, per week (Mondays)."""
    dated = [i for i in items if i["created"]]
    if not dated:
        return []
    start = date.fromisoformat(_week(min(i["created"] for i in dated)))
    end = date.fromisoformat(_week(today))
    added, done = {}, {}
    for i in dated:
        added[_week(i["created"])] = added.get(_week(i["created"]), 0) + 1
        if i["resolved"]:
            done[_week(i["resolved"])] = done.get(_week(i["resolved"]), 0) + 1
    out, a, d, wk = [], 0, 0, start
    while wk <= end and len(out) < 520:
        k = wk.isoformat()
        a += added.get(k, 0)
        d += done.get(k, 0)
        out.append({"week": k, "added": a, "done": d})
        wk += timedelta(days=7)
    return out


def _days(a: str, b: str) -> Optional[int]:
    if not a or not b:
        return None
    return max(0, (date.fromisoformat(b) - date.fromisoformat(a)).days)


def matches(item: Dict, q: str) -> bool:
    """Every word of q appears somewhere in the ticket: key, title, description,
    comments, labels, people, status."""
    words = [w for w in re.split(r"\s+", (q or "").lower()) if w]
    if not words:
        return True
    text = " ".join([item["id"], item["title"], item["type"], item["status"], item["assignee"],
                     item.get("parent_title", ""), item.get("description", ""), *item["labels"],
                     *item["components"], *(c["body"] + " " + c["author"] for c in item.get("comments", []))]).lower()
    return all(w in text for w in words)


def _grouped(payload: Dict, group_by: str, q: str = "") -> List[Dict]:
    if group_by not in GROUPINGS:
        raise ValueError(f"Group by one of: {', '.join(GROUPINGS)}")
    by_id = {i["id"]: i for i in payload.get("ancestors", []) + payload["items"]}
    # An epic (or other feature-type ticket) with tickets under it is a
    # container, never a step of work, whatever the grouping.
    containers = {i["parent"] for i in payload["items"] if i["parent"]}
    items = [i for i in payload["items"] if not i.get("context_only")
             and not (i["id"] in containers and i["type"].lower() in FEATURE_TYPES)]
    groups: Dict[str, Dict] = {}
    for item in items:
        keys = _groups_of(item, group_by, by_id) or [("", NO_GROUP[group_by], "")]
        for key, title, url in keys:
            g = groups.setdefault(key or "\0none", {"id": key, "title": title, "url": url, "items": [],
                                                     "self": by_id.get(key) if key else None})
            if item["id"] != key:  # the epic itself is the lane, not a step in it
                g["items"].append(item)
    out = []
    for g in groups.values():
        own = g["self"]
        steps = g["items"] or ([own] if own else [])
        # Search: keep a feature when it, or any of its tickets, mentions the words.
        if q and not (any(matches(i, q) for i in steps) or (own and matches(own, q))
                      or matches({"id": g["id"], "title": g["title"], "type": "", "status": "", "assignee": "",
                                  "labels": [], "components": []}, q)):
            continue
        if steps:
            g["steps"] = sorted(steps, key=lambda i: (i["created"] or "9999", i["id"]))
            out.append(g)
    return out


def _summarise(g: Dict, today: str) -> Dict:
    steps, own = g["steps"], g["self"]
    counts = {s: sum(1 for i in steps if i["state"] == s) for s in ("todo", "doing", "done")}
    created = [i["created"] for i in steps if i["created"]] + ([own["created"]] if own and own["created"] else [])
    resolved = [i["resolved"] for i in steps if i["resolved"]]
    lead = [d for d in (_days(i["created"], i["resolved"]) for i in steps) if d is not None]
    all_done = counts["done"] == len(steps)
    start = min(created) if created else ""
    end = max(resolved) if all_done and resolved else ""
    activity = [start] + resolved + [c["date"] for i in steps for c in i["comments"] if c["date"]] \
        + [h["date"] for i in steps for h in i["history"] if h["date"]]
    return {
        "id": g["id"], "title": g["title"], "url": g["url"] or (own or {}).get("url", ""),
        "ungrouped": not g["id"], "status": (own or {}).get("status", ""),
        "description": (own or {}).get("description", ""),
        "state": "done" if all_done else ("doing" if counts["doing"] or counts["done"] else "todo"),
        "total": len(steps), **counts,
        "progress": round(counts["done"] / len(steps), 3),
        "start": start, "end": end,
        "last_activity": max(a for a in activity if a) if start else "",
        "days": _days(start, end or today) if start else None,
        "median_days_to_done": statistics.median(lead) if lead else None,
        "comments": sum(len(i["comments"]) for i in steps),
        "people": sorted({i["assignee"] for i in steps if i["assignee"]}),
        "steps": [{k: i[k] for k in ("id", "title", "type", "status", "state", "created", "resolved",
                                     "assignee", "url")}
                  | {"days": _days(i["created"], i["resolved"] or today), "comments": len(i["comments"]),
                     "moves": len(i["history"])}
                  for i in steps],
        "burnup": _burnup(steps, today),
    }


def journey(payload: Dict, group_by: str = "feature", q: str = "", today: Optional[str] = None) -> Dict:
    """Group work items into features (or labels, projects, ...) and lay each
    one out as the ordered steps it was built in."""
    today = today or date.today().isoformat()
    grouped = _grouped(payload, group_by, q)
    out = [_summarise(g, today) for g in grouped]
    out.sort(key=lambda g: (g["ungrouped"], -(date.fromisoformat(g["last_activity"]).toordinal()
                                             if g["last_activity"] else 0)))
    seen, items = set(), []
    for g in grouped:  # a ticket under two labels is counted once
        for i in g["steps"]:
            if i["id"] not in seen:
                seen.add(i["id"])
                items.append(i)
    dated = [i["created"] for i in items if i["created"]]
    lead_all = [d for d in (_days(i["created"], i["resolved"]) for i in items) if d is not None]
    return {
        "source": payload.get("source", {}),
        "truncated": payload.get("truncated", False),
        "group_by": group_by,
        "q": q,
        "today": today,
        # The timeline starts where the work does: a few very old tickets
        # (2% of them) would otherwise squeeze everything into the right edge.
        "range": {"start": sorted(dated)[int(len(dated) * 0.02)] if dated else today, "end": today},
        "summary": {
            "groups": sum(1 for g in out if not g["ungrouped"]),
            "items": len(items),
            "todo": sum(1 for i in items if i["state"] == "todo"),
            "doing": sum(1 for i in items if i["state"] == "doing"),
            "done": sum(1 for i in items if i["state"] == "done"),
            "median_days_to_done": statistics.median(lead_all) if lead_all else None,
        },
        "burnup": _burnup(items, today),
        "groups": out,
    }


def feature_detail(payload: Dict, group_by: str, group_id: str, today: Optional[str] = None) -> Dict:
    """One feature with everything written on its tickets, and one timeline of
    what happened: tickets opened, status moves, comments, tickets finished."""
    today = today or date.today().isoformat()
    g = next((g for g in _grouped(payload, group_by) if (g["id"] or "") == (group_id or "")), None)
    if g is None:
        raise FileNotFoundError(group_id)
    summary = _summarise(g, today)
    full = {i["id"]: i for i in g["steps"]}
    for step in summary["steps"]:
        i = full[step["id"]]
        step.update(description=i["description"], comments=i["comments"], history=i["history"],
                    labels=i["labels"])
    events = []
    for i in g["steps"]:
        if i["created"]:
            events.append({"date": i["created"], "kind": "opened", "id": i["id"], "title": i["title"],
                           "text": i["type"] or "Ticket", "by": ""})
        for h in i["history"]:
            if h["date"]:
                events.append({"date": h["date"], "kind": "moved", "id": i["id"], "title": i["title"],
                               "text": f"{h['from'] or '…'} → {h['to']}", "by": h["by"]})
        for c in i["comments"]:
            if c["date"]:
                events.append({"date": c["date"], "kind": "comment", "id": i["id"], "title": i["title"],
                               "text": c["body"], "by": c["author"]})
        if i["resolved"] and not any(h["date"] == i["resolved"] for h in i["history"]):
            events.append({"date": i["resolved"], "kind": "done", "id": i["id"], "title": i["title"],
                           "text": i["status"] or "Done", "by": i["assignee"]})
    order = {"opened": 0, "moved": 1, "comment": 2, "done": 3}
    summary["events"] = sorted(events, key=lambda e: (e["date"], order[e["kind"]]))
    return summary


# ---------------------------------------------------------------------------
# Left behind: work that was started, then stopped and never picked up again
# ---------------------------------------------------------------------------
LEFT_IDLE_DAYS = 30
# Statuses that mean "not now" in most trackers' wording.
_PARKED_STATUS = re.compile(r"\b(on[ -]?hold|hold|parked|paused?|deferred|postponed|icebox|ice ?box|later|"
                            r"someday|blocked|waiting|pending|suspended|frozen|deprioriti[sz]ed)\b", re.I)
# What people write when work is set aside for something more urgent.
_PARKED_TEXT = re.compile(
    r"(de-?prioriti[sz]\w*|lower(ed)? priorit\w*|(other|higher|urgent|more important|top|new) priorit\w*|"
    r"priorit(y|ies) (task|work|item|shift|change)\w*|(due to|because of|until) (the )?priorit\w*|"
    r"\bon[ -]hold\b|\bparked\b|\bpark (it|this|that)\b|postpon\w*|\bdefer(red|ring)?\b|(work|development|dev|it|this) (is |was |has been )?paused\b|"
    r"(pick|take) (it|this|that) up (later|again|next)|\bnext sprint\b|\bfuture sprint\b|\blater sprint\b|"
    r"\bmoved? (it |this )?(back )?to (the )?backlog\b|\bback to backlog\b|\bdescop\w*|\bout of scope\b|"
    r"\brevisit\b|\bnot (a )?priority\b|\bnot now\b|\bstopped working\b|"
    r"\bno (bandwidth|capacity)\b|\b(testing |dev |team )?bandwidth\b|\bcode freeze\b|\blimited time\b|\b(next|future|later|upcoming) release\b|\bmove[ds]? (it |this )?to (the )?next\b|\bpushed (it |this )?to\b|\bwon'?t make it\b|\bnot (in|part of) (this|the current) (release|sprint)\b|\bonce .{0,30} (is )?(done|complete|finished)\b)", re.I)
# Signs that code was actually written for the ticket.
_CODE_TEXT = re.compile(
    r"(pull request|merge request|\bPR ?#?\d+|\bMR ?!?\d+|\bmerged\b|\bcommitted\b|\bpushed\b|"
    r"deployed (to|on) (dev|qa|test|staging|uat)\w*|\bimplemented\b|implementation (is )?(done|ready|complete)|"
    r"\bPOC\b|proof of concept|\bprototype\b|\bcode review\b|\bdemo(ed)?\b|code (is )?(ready|done|complete)|"
    r"github\.com/\S+/(pull|commit)|gitlab\S*/(merge_requests|commit)|bitbucket\S*/(pull-requests|commits))", re.I)
# Statuses after development and before release: the code exists but never shipped.
_BUILT_STATUS = re.compile(r"(dev(elopment)? ?(done|complete\w*)|code complete|review|\bqa\b|\buat\b|test|"
                           r"ready for (release|deploy\w*|merge|qa|test\w*|review)|staging|awaiting (release|deploy\w*))",
                           re.I)
_NEGATED = re.compile(r"\b(not|cannot|can'?t|won'?t|don'?t|no|never|isn'?t|wasn'?t)\b[^.!?]{0,25}$", re.I)
_BOT = re.compile(r"(\bbot\b|automation|\bsystem\b|integration|^jira\b)", re.I)


def _says_parked(body: str):
    for m in _PARKED_TEXT.finditer(body or ""):
        if not _NEGATED.search(body[max(0, m.start() - 40):m.start()]):
            return m
    return None


LEFT_REASONS = {
    "moved_back": ("Moved back", 4, "Was in progress, then moved back to the backlog"),
    "parked_status": ("Parked", 4, "Its status says it is on hold"),
    "said_parked": ("Set aside", 4, "A comment says it was set aside"),
    "built_not_shipped": ("Built, not shipped", 3, "Development finished, stuck before review, QA or release"),
    "started": ("Started, then stopped", 3, "Was in progress, nothing since"),
    "code_written": ("Code mentioned", 2, "Comments mention a PR, a merge, a commit or a demo"),
    "feature_half_done": ("Feature half done", 1, "Other tickets of the same feature were finished"),
}


def _quote(text: str, match: re.Match, width: int = 70) -> str:
    """The sentence around a match, trimmed."""
    a, b = match.start(), match.end()
    start = max(0, a - width)
    end = min(len(text), b + width)
    out = re.sub(r"\s+", " ", text[start:end]).strip()
    return ("…" if start else "") + out + ("…" if end < len(text) else "")


def _last_activity(item: Dict) -> str:
    dates = [item["created"], item["resolved"]] + [c["date"] for c in item["comments"]] \
        + [h["date"] for h in item["history"]]
    return max((d for d in dates if d), default="")


def _last_event(item: Dict) -> Dict:
    events = [{"date": item["created"], "kind": "opened", "text": item["type"] or "Ticket", "by": ""}]
    events += [{"date": h["date"], "kind": "moved", "text": f"{h['from'] or '…'} → {h['to']}", "by": h["by"]}
               for h in item["history"]]
    events += [{"date": c["date"], "kind": "comment", "text": _clip(c["body"], 400), "by": c["author"]}
               for c in item["comments"]]
    return max((e for e in events if e["date"]), key=lambda e: e["date"], default={})


def _left_signals(item: Dict) -> List[Dict]:
    """Why this open ticket looks left behind, with the evidence."""
    out = []
    doing_dates = [h["date"] for h in item["history"] if state_of(h["to"]) == "doing"]
    back = [h for h in item["history"]
            if state_of(h["from"]) in ("doing", "done") and state_of(h["to"]) == "todo"]
    if back:
        h = back[-1]
        out.append({"kind": "moved_back", "date": h["date"], "by": h["by"], "text": f"{h['from']} → {h['to']}"})
    if _PARKED_STATUS.search(item["status"]) and item["state"] != "done":
        out.append({"kind": "parked_status", "date": "", "by": "", "text": item["status"]})
    # People's comments only: bots and automations say "paused" about themselves.
    texts = [(c["date"], c["author"], c["body"]) for c in item["comments"]
             if not _BOT.search(c["author"]) and "🤖" not in c["body"]]
    for date_, by, body in reversed(texts):  # the latest one says the most
        m = _says_parked(body)
        if m:
            out.append({"kind": "said_parked", "date": date_, "by": by, "text": _quote(body, m)})
            break
    if not any(s["kind"] == "said_parked" for s in out) and item["description"]:
        m = _says_parked(item["description"])
        if m and re.search(r"priorit|hold|park|postpon|defer|pause|backlog", m.group(0), re.I):
            out.append({"kind": "said_parked", "date": "", "by": "", "text": _quote(item["description"], m)})
    built = _BUILT_STATUS.search(item["status"])
    if built and not back:
        since = next((h["date"] for h in reversed(item["history"]) if h["to"] == item["status"]), "")
        out.append({"kind": "built_not_shipped", "date": since, "by": "",
                    "text": f"Still in “{item['status']}”"})
    elif (doing_dates or item["state"] == "doing") and not back:
        out.append({"kind": "started", "date": doing_dates[-1] if doing_dates else "", "by": "",
                    "text": f"Still in “{item['status']}”" if item["state"] == "doing"
                    else f"Was in progress, now “{item['status']}”"})
    for c in reversed(item["comments"]):  # a bot posting a merge request link is evidence too
        date_, by, body = c["date"], c["author"], c["body"]
        m = _CODE_TEXT.search(body or "")
        if m:
            out.append({"kind": "code_written", "date": date_, "by": by, "text": _quote(body, m)})
            break
    return out


def left_behind(payload: Dict, idle_days: int = LEFT_IDLE_DAYS, q: str = "", today: Optional[str] = None) -> Dict:
    """Open tickets that were started (or half the feature was built) and then
    left: no status change or comment for `idle_days`. Each one comes with the
    evidence: moved back to the backlog, an on-hold status, a comment saying it
    was set aside, code already mentioned, and where it stopped."""
    today = today or date.today().isoformat()
    cutoff = (date.fromisoformat(today) - timedelta(days=idle_days)).isoformat()
    groups = _grouped(payload, "feature", q)
    features, flagged_ids = [], set()
    for g in groups:
        steps = g["steps"]
        done = [i for i in steps if i["state"] == "done"]
        # Deployed / Verified / Released but never closed is finished work, not left behind.
        open_ = [i for i in steps if i["state"] != "done" and not _DONE.search(i["status"])]
        if not open_:
            continue
        half_done = bool(done) and bool(g["id"])
        feature_quiet = max((_last_activity(i) for i in steps), default="") <= cutoff
        tickets = []
        for i in open_:
            last = _last_activity(i)
            if not last or last > cutoff:
                continue
            signals = _left_signals(i)
            if half_done and (i["history"] or i["comments"]):
                signals.append({"kind": "feature_half_done", "date": max(d["resolved"] for d in done), "by": "",
                                "text": f"{len(done)} of {len(steps)} tickets of this feature are done"})
            kinds = {x["kind"] for x in signals}
            # Plain backlog that nobody touched is not "left behind".
            if not kinds - {"feature_half_done"} and not (half_done and feature_quiet and i["history"]):
                continue
            tickets.append({
                **{k: i[k] for k in ("id", "title", "type", "status", "state", "created", "assignee", "url")},
                "last_activity": last, "idle_days": _days(last, today),
                "score": sum(LEFT_REASONS[k][1] for k in kinds),
                "signals": signals, "last_event": _last_event(i),
                "comments": len(i["comments"]), "moves": len(i["history"]),
            })
        own = g["self"]
        # The feature itself (epic) parked or moved back counts too.
        own_signals = _left_signals(own) if own and own["state"] != "done" and not _DONE.search(own["status"]) else []
        if not tickets and not (own_signals and half_done and max(_last_activity(i) for i in steps) <= cutoff):
            continue
        tickets.sort(key=lambda t: (-t["score"], -(t["idle_days"] or 0)))
        flagged_ids.update(t["id"] for t in tickets)
        last = max((_last_activity(i) for i in steps), default="")
        resolved = [i["resolved"] for i in done if i["resolved"]]
        features.append({
            "id": g["id"], "title": g["title"], "url": g["url"] or (own or {}).get("url", ""),
            "ungrouped": not g["id"], "status": (own or {}).get("status", ""),
            "total": len(steps), "done": len(done), "open": len(open_),
            "never_started": sum(1 for i in open_ if not i["history"] and i["state"] == "todo"),
            "last_done": max(resolved) if resolved else "",
            "last_activity": last, "idle_days": _days(last, today) if last else None,
            "people": sorted({i["assignee"] for i in steps if i["assignee"]}),
            "signals": own_signals,
            "score": max([t["score"] for t in tickets] + [sum(LEFT_REASONS[s["kind"]][1] for s in own_signals)]),
            "tickets": tickets,
        })
    features.sort(key=lambda f: (f["ungrouped"], -f["score"], -len(f["tickets"]), -(f["idle_days"] or 0)))
    reasons = {k: 0 for k in LEFT_REASONS}
    for f in features:
        for t in f["tickets"]:
            for k in {s["kind"] for s in t["signals"]}:
                reasons[k] += 1
    idle = [t["idle_days"] for f in features for t in f["tickets"] if t["idle_days"] is not None]
    return {
        "source": payload.get("source", {}), "truncated": payload.get("truncated", False),
        "today": today, "idle_days": idle_days, "q": q,
        "reasons": [{"kind": k, "label": v[0], "help": v[2], "count": reasons[k]} for k, v in LEFT_REASONS.items()],
        "summary": {"features": sum(1 for f in features if not f["ungrouped"]), "tickets": len(flagged_ids),
                    "median_idle_days": statistics.median(idle) if idle else None,
                    "oldest_idle_days": max(idle) if idle else None},
        "features": features,
    }


RESUME_PROMPT = (
    "This software feature was started and then left behind, probably for more urgent work. From its "
    "tickets, write a short hand-over so someone can pick it up again. Use short Markdown sections: "
    "**What it is for** (one or two sentences), **What was already done** (bullets with ticket ids and "
    "dates), **Where it stopped and why** (the last things that happened and any reason the comments give "
    "for stopping: priorities, blockers, decisions), **What is left** (the open tickets, the next concrete "
    "step first). Only use what the tickets say. Never invent dates, names, reasons or tickets; if no reason "
    "is written down, say so."
)


STORY_PROMPT = (
    "You explain how a software feature was built, from its tickets. Write the story step by step, "
    "in the order the work happened, using the dates given. Use short Markdown sections: "
    "**Goal** (one or two sentences: what the feature is for), **How it was built** (a numbered list of "
    "the main steps, each with its date range and ticket ids in brackets), **Decisions and problems** "
    "(what the descriptions and comments say was decided, changed, blocked or fixed), and **Where it "
    "stands** (done, in progress, what is left). Only use what the tickets say. Never invent dates, "
    "names or tickets."
)


def story_messages(detail: Dict, budget_chars: int = 24000, kind: str = "story") -> List[Dict]:
    """The prompt for the feature story: tickets in build order with their
    text, trimmed evenly so a large feature still fits the model."""
    steps = detail["steps"]
    per_step = max(300, budget_chars // max(1, len(steps)))
    lines = [f"Feature: {detail['title']} ({detail['id'] or 'no id'})",
             f"Status: {detail['done']}/{detail['total']} tickets done, from {detail['start']} to "
             f"{detail['end'] or 'now (' + str(detail['days']) + ' days so far)'}."]
    if detail.get("description"):
        lines.append(f"Feature description: {_clip(detail['description'], 1500)}")
    for n, st in enumerate(steps, 1):
        block = [f"\n{n}. [{st['id']}] {st['title']} — {st['type']}, {st['status']}, "
                 f"opened {st['created'] or '?'}{', done ' + st['resolved'] if st['resolved'] else ''}"
                 f"{', by ' + st['assignee'] if st['assignee'] else ''}"]
        if st["history"]:
            block.append("   Moves: " + "; ".join(f"{h['date']} {h['to']}" for h in st["history"]))
        if st["description"]:
            block.append("   Description: " + st["description"].replace("\n", " "))
        for c in st["comments"]:
            block.append(f"   Comment {c['date']} {c['author']}: " + c["body"].replace("\n", " "))
        lines.append(_clip("\n".join(block), per_step))
    return [{"role": "system", "content": RESUME_PROMPT if kind == "resume" else STORY_PROMPT},
            {"role": "user", "content": "\n".join(lines)}]


def load(source: str, query: str = "", refresh: bool = False) -> Dict:
    if source == "jira":
        return jira_items(query, refresh)
    if source.startswith("file:"):
        return file_items(source)
    raise FileNotFoundError(source)


def sources() -> List[Dict]:
    out = []
    if jira_available():
        from backend.config import JIRA_BASE_URL
        out.append({"id": "jira", "kind": "jira", "name": f"Jira · {JIRA_BASE_URL.split('//')[-1]}",
                    "query": default_jira_query()})
    return out + list_files()
