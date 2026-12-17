"""Zero-extra-dependency CSV, OOXML Excel (.xlsx) and print-ready PDF exporters.

- CSV & Excel neutralize spreadsheet formula injection (`=`, `+`, `@`, tab, CR).
- `.xlsx` writes a genuine Office Open XML ZIP workbook readable by Excel,
  LibreOffice Calc, and `openpyxl`.
- PDF uses `PySide6.QtGui.QPdfWriter` when Qt is installed (rich Unicode/RTL
  rendering), and falls back to a valid pure-Python PDF 1.4 writer when running
  headless without Qt (e.g., automated server tests).
"""
from __future__ import annotations

import csv
import re
import zipfile
from html import escape
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape


def _safe_cell(value) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "@", "\t", "\r"):
        return "'" + text
    if text.startswith("-"):
        try:
            float(text.replace(",", ""))
        except ValueError:
            return "'" + text
    return text


def export_csv_file(
    title: str,
    headers: list[str],
    rows: list[list],
    path: str | Path,
    *,
    subtitle: str = "",
    totals: list | None = None,
) -> str:
    out = str(path)
    with open(out, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([_safe_cell(title), _safe_cell(subtitle)] if subtitle else [_safe_cell(title)])
        writer.writerow([_safe_cell(h) for h in headers])
        for row in rows:
            writer.writerow([_safe_cell(c) for c in row])
        if totals:
            writer.writerow([_safe_cell(c) for c in totals])
    return out


def _col_letter(index: int) -> str:
    out = ""
    n = index + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _xlsx_clean_sheet_name(name: str) -> str:
    cleaned = re.sub(r"[\[\]:*?/\\]", " ", (name or "Report")).strip()
    return (cleaned or "Report")[:31]


def _xlsx_cell_xml(col_idx: int, row_idx: int, value, *, style_idx: int = 0) -> str:
    ref = f"{_col_letter(col_idx)}{row_idx}"
    safe = _safe_cell(value)
    safe = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", safe)
    return f'<c r="{ref}" t="inlineStr" s="{style_idx}"><is><t xml:space="preserve">{xml_escape(safe)}</t></is></c>'


def export_xlsx_file(
    title: str,
    headers: list[str],
    rows: list[list],
    path: str | Path,
    *,
    subtitle: str = "",
    totals: list | None = None,
    sheet_name: str = "Report",
) -> str:
    """Write a valid OOXML `.xlsx` Excel workbook using only Python stdlib."""
    out = str(path)
    safe_sheet = xml_escape(_xlsx_clean_sheet_name(sheet_name))

    sheet_rows: list[str] = []
    r_num = 1
    sheet_rows.append(f'<row r="{r_num}">{_xlsx_cell_xml(0, r_num, title, style_idx=1)}</row>')
    r_num += 1
    if subtitle:
        sheet_rows.append(f'<row r="{r_num}">{_xlsx_cell_xml(0, r_num, subtitle, style_idx=0)}</row>')
        r_num += 1
    hdr_cells = "".join(_xlsx_cell_xml(c, r_num, h, style_idx=1) for c, h in enumerate(headers))
    sheet_rows.append(f'<row r="{r_num}">{hdr_cells}</row>')
    r_num += 1
    for row in rows:
        cells = "".join(_xlsx_cell_xml(c, r_num, v, style_idx=0) for c, v in enumerate(row))
        sheet_rows.append(f'<row r="{r_num}">{cells}</row>')
        r_num += 1
    if totals:
        tot_cells = "".join(_xlsx_cell_xml(c, r_num, v, style_idx=1) for c, v in enumerate(totals))
        sheet_rows.append(f'<row r="{r_num}">{tot_cells}</row>')

    max_col = max(1, len(headers))
    cols_xml = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="18" customWidth="1"/>' for i in range(max_col)
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<cols>{cols_xml}</cols>'
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        '</worksheet>'
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="10"/><name val="Calibri"/></font>'
        '<font><b/><sz val="10"/><name val="Calibri"/></font>'
        '</fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        '</cellXfs>'
        '</styleSheet>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{safe_sheet}" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        '</Relationships>'
    )
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return out


def _pdf_escape(text: str) -> bytes:
    latin = text.encode("latin-1", errors="replace")
    return latin.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _write_simple_pdf(lines: list[str], path: str | Path) -> str:
    """Pure-Python valid PDF 1.4 multi-page text writer (fallback when PySide6 is absent)."""
    per_page = 52
    pages = [lines[i:i + per_page] for i in range(0, max(1, len(lines)), per_page)]
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pages_placeholder_id = add_obj(b"")  # filled after page objects exist
    page_ids: list[int] = []
    for chunk in pages:
        cmds = [b"BT", b"/F1 9 Tf", b"40 760 Td", b"13 TL"]
        for line in chunk:
            cmds.append(b"(" + _pdf_escape(line[:115]) + b") Tj T*")
        cmds.append(b"ET")
        stream = b"\n".join(cmds)
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_placeholder_id} 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_placeholder_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    catalog_id = add_obj(f"<< /Type /Catalog /Pages {pages_placeholder_id} 0 R >>".encode("ascii"))

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{idx} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    Path(path).write_bytes(bytes(buf))
    return str(path)


def html_table_document(
    title: str,
    headers: list[str],
    rows: list[list],
    *,
    subtitle: str = "",
    totals: list | None = None,
) -> str:
    cols = max(1, len(headers))
    width = f"{100 / cols:.2f}%"
    head = "".join(f'<th width="{width}">{escape(str(h))}</th>' for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>"
        for row in rows
    )
    if totals:
        body += "<tr>" + "".join(f"<td><b>{escape(str(v))}</b></td>" for v in totals) + "</tr>"
    sub_html = f"<p>{escape(subtitle)}</p>" if subtitle else ""
    return (
        f"<h2>{escape(title)}</h2>{sub_html}"
        f"<table border='1' cellspacing='0' cellpadding='4' width='100%'><tr>{head}</tr>{body}</table>"
    )


def export_html_pdf(html_content: str, plain_lines: list[str], path: str | Path) -> str:
    """Export HTML via Qt `QPdfWriter` when available, otherwise pure-Python PDF 1.4."""
    out = str(path)
    try:
        from PySide6.QtGui import QGuiApplication, QPdfWriter, QTextDocument

        # QPdfWriter needs a live GUI application for font and text-engine
        # initialization. Service-level exports may run headlessly (including
        # scheduled jobs and tests), where the pure-Python PDF is safer.
        if QGuiApplication.instance() is None:
            return _write_simple_pdf(plain_lines, out)
        writer = QPdfWriter(out)
        writer.setResolution(300)
        doc = QTextDocument()
        doc.setHtml(html_content)
        doc.print_(writer)
        return out
    except (ImportError, RuntimeError):
        return _write_simple_pdf(plain_lines, out)


def export_table_pdf(
    title: str,
    headers: list[str],
    rows: list[list],
    path: str | Path,
    *,
    subtitle: str = "",
    totals: list | None = None,
) -> str:
    html_content = html_table_document(title, headers, rows, subtitle=subtitle, totals=totals)
    plain = [title]
    if subtitle:
        plain.append(subtitle)
    plain.append(" | ".join(str(h) for h in headers))
    plain.append("-" * 80)
    for row in rows:
        plain.append(" | ".join(str(v) for v in row))
    if totals:
        plain.append("-" * 80)
        plain.append(" | ".join(str(v) for v in totals))
    return export_html_pdf(html_content, plain, path)
