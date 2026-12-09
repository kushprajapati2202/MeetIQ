import os
import re

def export_to_docx(markdown_content: str, output_path: str):
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    lines = markdown_content.split("\n")

    in_table = False
    table_rows = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.startswith("|"):
            # Table row handling
            if "---" in stripped:
                continue
            cells = [c.strip() for c in stripped.split("|")[1:-1]]
            if cells:
                table_rows.append(cells)
            continue
        elif table_rows:
            # Flush table
            tbl = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
            tbl.style = 'Table Grid'
            for r_idx, row in enumerate(table_rows):
                for c_idx, val in enumerate(row):
                    if c_idx < len(tbl.rows[r_idx].cells):
                        tbl.rows[r_idx].cells[c_idx].text = val
            table_rows = []

        if stripped.startswith("# "):
            p = doc.add_paragraph()
            r = p.add_run(stripped[2:])
            r.font.size = Pt(20)
            r.font.bold = True
            r.font.color.rgb = RGBColor(15, 23, 42)
        elif stripped.startswith("## "):
            h = doc.add_heading(stripped[3:], level=1)
        elif stripped.startswith("- ") or stripped.startswith("* "):
            p = doc.add_paragraph(style='List Bullet')
            text = stripped[2:]
            # Clean markdown bold markers for simple clean docx text
            text = re.sub(r'\*\*(.*?)\*\*', r'\1', text)
            p.add_run(text)
        else:
            text = re.sub(r'\*\*(.*?)\*\*', r'\1', stripped)
            doc.add_paragraph(text)

    if table_rows:
        tbl = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        tbl.style = 'Table Grid'
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                if c_idx < len(tbl.rows[r_idx].cells):
                    tbl.rows[r_idx].cells[c_idx].text = val

    doc.save(output_path)
    return output_path


def export_to_pdf(markdown_content: str, output_path: str):
    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib import colors

    doc = SimpleDocTemplate(output_path, pagesize=letter)
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Heading1'],
        fontSize=18,
        leading=22,
        textColor=colors.HexColor('#0F172A'),
        spaceAfter=12
    )
    heading_style = ParagraphStyle(
        'SectionHeading',
        parent=styles['Heading2'],
        fontSize=14,
        leading=18,
        textColor=colors.HexColor('#2563EB'),
        spaceBefore=10,
        spaceAfter=6
    )
    body_style = styles['BodyText']

    elements = []
    lines = markdown_content.split("\n")
    table_rows = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.startswith("|"):
            if "---" in stripped:
                continue
            cells = [c.strip() for c in stripped.split("|")[1:-1]]
            if cells:
                table_rows.append(cells)
            continue
        elif table_rows:
            # Flush PDF table
            t_data = []
            for r in table_rows:
                t_data.append([Paragraph(cell, body_style) for cell in r])
            t = Table(t_data)
            t.setStyle(TableStyle([
                ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#E2E8F0')),
                ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
                ('PADDING', (0,0), (-1,-1), 5),
            ]))
            elements.append(t)
            elements.append(Spacer(1, 10))
            table_rows = []

        if stripped.startswith("# "):
            elements.append(Paragraph(stripped[2:], title_style))
        elif stripped.startswith("## "):
            elements.append(Paragraph(stripped[3:], heading_style))
        elif stripped.startswith("- ") or stripped.startswith("* "):
            text = stripped[2:]
            text = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', text)
            elements.append(Paragraph(f"• {text}", body_style))
            elements.append(Spacer(1, 4))
        else:
            text = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', stripped)
            elements.append(Paragraph(text, body_style))
            elements.append(Spacer(1, 6))

    if table_rows:
        t_data = []
        for r in table_rows:
            t_data.append([Paragraph(cell, body_style) for cell in r])
        t = Table(t_data)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#E2E8F0')),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
            ('PADDING', (0,0), (-1,-1), 5),
        ]))
        elements.append(t)

    doc.build(elements)
    return output_path
