"""One spreadsheet of the AI document. Read-only: it only reshapes the cached Jira text."""
import re
from io import BytesIO

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

CASE_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")

COLUMNS = (
    ("chapter", "Chapter"),
    ("epic", "Epic"),
    ("epic_title", "Epic title"),
    ("case", "Case"),
    ("type", "Type"),
    ("status", "Status"),
    ("assignee", "Assignee"),
    ("title", "Title"),
    ("documentation", "Documentation"),
    ("mentioned", "Mentioned together"),
    ("updated", "Updated"),
    ("url", "Jira"),
)

NOTE = (
    "Documentation is the Jira description as it was written. "
    "Epic text is kept up to 1,200 characters and other cases up to 500. "
    "Mentioned together is a case named in the write-up, a comment, or a file "
    "when Jira did not parent-link the two."
)

_CHAPTER_FILL = {
    "AI Assistant": "EDE9FE",
    "APIs": "DBEAFE",
    "Integrations": "D1FAE5",
    "AI in the product": "FEF3C7",
}
_HEADER_FILL = PatternFill("solid", fgColor="1F2937")
_HEADER_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
_BODY = Font(name="Arial", size=10, color="111827")
_EPIC = Font(name="Arial", size=10, bold=True, color="111827")
_LINK = Font(name="Arial", size=10, color="1D4ED8", underline="single")
_LABEL = Font(name="Arial", size=10, bold=True, color="374151")
_TITLE = Font(name="Arial", size=14, bold=True, color="111827")
_NOTE = Font(name="Arial", size=9, italic=True, color="6B7280")
_THIN = Border(
    left=Side(style="thin", color="E5E7EB"),
    right=Side(style="thin", color="E5E7EB"),
    top=Side(style="thin", color="E5E7EB"),
    bottom=Side(style="thin", color="E5E7EB"),
)
_WRAP = Alignment(wrap_text=True, vertical="top")
_TOP = Alignment(vertical="top")
_WIDTHS = (22, 14, 36, 14, 16, 18, 22, 42, 72, 28, 14, 46)


def sheet_rows(doc: dict) -> list[dict]:
    """One row per epic, linked case, and case with no epic. Text is not rewritten."""
    flat = []
    by_key = {}
    parent_of = {}

    def walk(issue, chapter, epic_key, epic_title, parent_key, depth):
        by_key[issue["key"]] = issue
        if parent_key:
            parent_of[issue["key"]] = parent_key
        updated = (issue.get("updated") or "")[:10]
        flat.append({
            "chapter": chapter,
            "epic": epic_key,
            "epic_title": epic_title,
            "case": issue.get("key") or "",
            "type": issue.get("type") or "",
            "status": issue.get("status") or "",
            "assignee": issue.get("assignee") or "",
            "title": issue.get("summary") or "",
            "documentation": issue.get("description") or "",
            "mentioned": "",
            "updated": updated,
            "url": issue.get("url") or "",
            "depth": depth,
        })
        for child in issue.get("children") or []:
            walk(child, chapter, epic_key, epic_title, issue.get("key") or "", depth + 1)

    for section in doc.get("sections") or []:
        name = section.get("name") or ""
        for epic in section.get("epics") or []:
            walk(epic, name, epic.get("key") or "", epic.get("summary") or "", "", 0)
        for issue in section.get("loose") or []:
            walk(issue, name, "", "", "", 0)

    related = _mentions(by_key, parent_of)
    for row in flat:
        names = sorted(related.get(row["case"]) or [])
        row["mentioned"] = ", ".join(names)
    return flat


def workbook_bytes(doc: dict) -> bytes:
    rows = sheet_rows(doc)
    book = Workbook()
    sheet = book.active
    sheet.title = "AI work"

    sheet["A1"] = "AI work"
    sheet["A1"].font = _TITLE
    sheet["A2"] = "Cases"
    sheet["B2"] = f'=COUNTA(D6:D{5 + max(len(rows), 1)})'
    sheet["C2"] = "Epics"
    sheet["D2"] = f'=COUNTIF(E6:E{5 + max(len(rows), 1)},"Epic")'
    for cell in ("A2", "C2"):
        sheet[cell].font = _LABEL
    for cell in ("B2", "D2"):
        sheet[cell].font = _BODY
    sheet["A3"] = NOTE
    sheet["A3"].font = _NOTE
    sheet.merge_cells("A3:L3")

    for index, (_, label) in enumerate(COLUMNS, start=1):
        cell = sheet.cell(5, index, label)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(vertical="center")
        cell.border = _THIN
    sheet.cell(5, 9).comment = Comment(NOTE, "SmartMOM")

    for offset, row in enumerate(rows):
        excel_row = 6 + offset
        for index, (key, _) in enumerate(COLUMNS, start=1):
            value = row[key]
            cell = sheet.cell(excel_row, index, value)
            cell.font = _EPIC if row["type"] == "Epic" else _BODY
            cell.border = _THIN
            cell.alignment = _WRAP if key in ("epic_title", "title", "documentation", "mentioned") else _TOP
            if key == "chapter":
                color = _CHAPTER_FILL.get(value)
                if color:
                    cell.fill = PatternFill("solid", fgColor=color)
            if key == "title" and row["depth"]:
                cell.alignment = Alignment(wrap_text=True, vertical="top", indent=min(row["depth"], 6))
            if key == "case" and row["url"]:
                cell.hyperlink = row["url"]
                cell.font = _LINK
            if key == "url" and value:
                cell.hyperlink = value
                cell.font = _LINK
        sheet.row_dimensions[excel_row].height = 48

    for index, width in enumerate(_WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[1].height = 22
    sheet.row_dimensions[3].height = 32
    sheet.freeze_panes = "A6"
    sheet.auto_filter.ref = f"A5:L{5 + max(len(rows), 1)}"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_setup.paperSize = sheet.PAPERSIZE_TABLOID
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.oddHeader.left.text = "AI work"
    sheet.print_title_rows = "5:5"
    sheet.page_setup.horizontalCentered = True
    sheet.sheet_view.showGridLines = False

    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _mentions(by_key: dict, parent_of: dict) -> dict:
    def formal(key: str) -> set:
        skip = set()
        parent = parent_of.get(key)
        while parent:
            skip.add(parent)
            parent = parent_of.get(parent)
        pending = list((by_key.get(key) or {}).get("children") or [])
        while pending:
            child = pending.pop()
            skip.add(child.get("key") or "")
            pending.extend(child.get("children") or [])
        return skip

    related = {}
    for key, issue in by_key.items():
        skip = formal(key)
        parts = [issue.get("summary") or "", issue.get("description") or ""]
        parts.extend((comment.get("body") or "") for comment in issue.get("comments") or [])
        parts.extend(
            f"{item.get('filename') or ''} {item.get('reading') or ''}"
            for item in issue.get("attachments") or []
        )
        seen = set()
        for other in CASE_KEY.findall("\n".join(parts)):
            if other == key or other in skip or other in seen:
                continue
            seen.add(other)
            related.setdefault(key, set()).add(other)
            if other in by_key:
                related.setdefault(other, set()).add(key)
    return related
