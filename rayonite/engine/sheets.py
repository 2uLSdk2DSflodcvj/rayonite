"""Spreadsheets: XLSX, XLS, ODS, CSV, TSV, JSON, HTML, Markdown, PDF."""

from __future__ import annotations

import csv
import datetime as dt
import html as htmllib
import io
import json
import math
import re
from pathlib import Path

from rayonite import filetypes
from rayonite.engine import office
from rayonite.engine.base import Context, EngineError, Result
from rayonite.engine.documents import read_text_file
from rayonite.i18n import _

TARGETS = ["xlsx", "csv", "tsv", "ods", "json", "html", "md", "pdf"]
_DECIMAL = re.compile(r"-?(?:0|[1-9]\d*)?\.\d+")  # '12.50', '3.00', '.75'

Sheet = tuple[str, list[list]]


def targets_for(path: Path) -> list[str]:
    own = filetypes.normalized_format(path)
    if own == "numbers" and not office.available():
        return []
    return [t for t in TARGETS if t != own]


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------

def read(ctx: Context | None, src: Path, decimals: bool = False) -> list[Sheet]:
    """decimals: also read CSV values such as '12.50' as numbers, for a spreadsheet or JSON that must add them
    up (a JSON price column must not mix "12.50" and 3.99)."""
    ext = filetypes.normalized_format(src)
    if ext in ("xlsx", "xlsm"):
        return read_xlsx(src)
    if ext == "xls":
        return read_xls(src)
    if ext == "ods":
        return read_ods(src)
    if ext in ("csv", "tsv"):
        return [(filetypes.stem(src), read_delimited(src, "\t" if ext == "tsv" else None, decimals))]
    if ext == "json":
        return [(filetypes.stem(src), json_to_rows(json.loads(src.read_text(encoding="utf-8-sig"))))]
    if ext == "numbers" and ctx is not None:
        return read_xlsx(office.convert(ctx, src, "xlsx"))
    raise EngineError(_("Unsupported spreadsheet format."))


def read_xlsx(src: Path) -> list[Sheet]:
    from openpyxl import load_workbook

    wb = load_workbook(str(src), read_only=True, data_only=True)
    sheets = []
    for ws in wb.worksheets:
        rows = [list(row) for row in ws.iter_rows(values_only=True)]
        sheets.append((ws.title, _trim(rows)))
    wb.close()
    return sheets


def read_xls(src: Path) -> list[Sheet]:
    import xlrd

    book = xlrd.open_workbook(str(src))
    sheets = []
    for sh in book.sheets():
        rows = []
        for r in range(sh.nrows):
            row = []
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                        continue
                    except Exception:
                        pass
                row.append(cell.value if cell.value != "" else None)
            rows.append(row)
        sheets.append((sh.name, _trim(rows)))
    return sheets


def read_ods(src: Path) -> list[Sheet]:
    from odf import table, teletype, text
    from odf.opendocument import load

    doc = load(str(src))
    sheets = []
    for tbl in doc.spreadsheet.getElementsByType(table.Table):
        rows: list[list] = []
        for tr in tbl.getElementsByType(table.TableRow):
            repeat_rows = int(tr.getAttribute("numberrowsrepeated") or 1)
            row: list = []
            for cell in tr.childNodes:
                if cell.qname[1] not in ("table-cell", "covered-table-cell"):
                    continue
                repeat = int(cell.getAttribute("numbercolumnsrepeated") or 1)
                vtype = cell.getAttribute("valuetype")
                value = None
                if vtype in ("float", "percentage", "currency"):
                    try:
                        value = float(cell.getAttribute("value"))
                        if value.is_integer():
                            value = int(value)
                    except (TypeError, ValueError):
                        value = None
                elif vtype == "date":
                    value = cell.getAttribute("datevalue")
                elif vtype == "boolean":
                    value = cell.getAttribute("booleanvalue") == "true"
                if value is None:
                    paragraphs = cell.getElementsByType(text.P)
                    joined = "\n".join(teletype.extractText(p) for p in paragraphs)
                    value = joined if joined else None
                row.extend([value] * min(repeat, 1000))
            rows.extend([list(row) for _ in range(min(repeat_rows, 1000))])
        sheets.append((tbl.getAttribute("name") or _("Sheet"), _trim(rows)))
    return sheets


def read_delimited(src: Path, delimiter: str | None = None, decimals: bool = False) -> list[list]:
    text = read_text_file(src)  # also UTF-16, as in Excel's "Unicode Text" export
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    return [_coerce_row(row, decimals) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _coerce_row(row: list[str], decimals: bool = False) -> list:
    """Numbers only when written back identically: '2.50', '007', '+336…', '1E5' or long IDs stay text.
    With decimals, plain decimals such as '2.50' become numbers too."""
    out = []
    for value in row:
        v = value.strip()
        if v == "":
            out.append(None)
            continue
        try:
            n = int(v)
        except ValueError:
            pass
        else:  # spreadsheets keep 15 significant digits: a longer ID must not become a float either
            out.append(n if str(n) == v and len(v.lstrip("-")) <= 15 else value)
            continue
        try:
            f = float(v)
            if math.isfinite(f) and (_text(f) == v or (decimals and _DECIMAL.fullmatch(v))):
                out.append(f)
                continue
        except ValueError:
            pass
        out.append(value)
    return out


def json_to_rows(data) -> list[list]:
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                data = value
                break
        else:
            data = [data]
    if not isinstance(data, list):
        raise EngineError(_("This JSON does not contain a table."))
    if data and all(isinstance(item, dict) for item in data):
        headers: list[str] = []
        for item in data:
            for key in item:
                if key not in headers:
                    headers.append(key)
        rows = [headers]
        for item in data:
            rows.append([_scalar(item.get(h)) for h in headers])
        return rows
    return [[_scalar(v) for v in (item if isinstance(item, list) else [item])] for item in data]


def _scalar(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _trim(rows: list[list]) -> list[list]:
    while rows and all(v is None or v == "" for v in rows[-1]):
        rows.pop()
    width = 0
    for row in rows:
        for i in range(len(row) - 1, -1, -1):
            if row[i] is not None and row[i] != "":
                width = max(width, i + 1)
                break
    return [list(row[:width]) + [None] * (width - len(row[:width])) for row in rows]


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------

def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat(sep=" ") if isinstance(value, dt.datetime) else value.isoformat()
    return str(value)


def write_xlsx(sheets: list[Sheet], out: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    used = set()
    for name, rows in sheets:
        title = "".join(c for c in (name or "Sheet") if c not in "[]:*?/\\")[:31] or "Sheet"
        base, i = title, 2
        while title in used:
            title = f"{base[:28]} {i}"
            i += 1
        used.add(title)
        ws = wb.create_sheet(title)
        for r, row in enumerate(rows, 1):
            values = [ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in row]
            ws.append(values)
            for c, v in enumerate(values, 1):
                if isinstance(v, str) and v.startswith("="):  # text, not a formula
                    cell = ws.cell(r, c)
                    cell.data_type = "s"
                    cell.quotePrefix = True
        if rows:
            for cell in ws[1]:
                cell.font = Font(bold=True)
                cell.fill = PatternFill("solid", fgColor="FFF1E6")
            ws.freeze_panes = "A2"
            for col in range(1, max(len(r) for r in rows) + 1):
                width = max((len(_text(r[col - 1])) for r in rows[:500] if col - 1 < len(r)), default=8)
                ws.column_dimensions[get_column_letter(col)].width = min(60, max(8, width + 2))
    if not wb.worksheets:
        wb.create_sheet("Sheet")
    wb.save(str(out))


def write_delimited(rows: list[list], out: Path, delimiter: str) -> None:
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=delimiter)
        for row in rows:
            writer.writerow([_text(v) for v in row])


def write_ods(sheets: list[Sheet], out: Path) -> None:
    from odf.opendocument import OpenDocumentSpreadsheet
    from odf.table import Table, TableCell, TableRow
    from odf.text import P

    doc = OpenDocumentSpreadsheet()
    for name, rows in sheets:
        tbl = Table(name=name or "Sheet")
        for row in rows:
            tr = TableRow()
            for value in row:
                if isinstance(value, bool):
                    cell = TableCell(valuetype="boolean", booleanvalue="true" if value else "false")
                elif isinstance(value, (int, float)):
                    cell = TableCell(valuetype="float", value=value)
                elif isinstance(value, (dt.datetime, dt.date)):
                    cell = TableCell(valuetype="date", datevalue=value.isoformat())
                else:
                    cell = TableCell(valuetype="string")
                text = _text(value)
                if text:
                    cell.addElement(P(text=text))
                tr.addElement(cell)
            tbl.addElement(tr)
        doc.spreadsheet.addElement(tbl)
    doc.save(str(out))


def rows_to_json(rows: list[list]):
    if len(rows) >= 2 and all(isinstance(h, str) and h for h in rows[0]):
        headers = rows[0]
        return [{h: _jsonable(r[i] if i < len(r) else None) for i, h in enumerate(headers)} for r in rows[1:]]
    return [[_jsonable(v) for v in r] for r in rows]


def _jsonable(value):
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    return value


def table_html(name: str, rows: list[list], heading: bool = True) -> str:
    parts = [f"<h2>{htmllib.escape(name)}</h2>" if heading else "", "<table>"]
    for i, row in enumerate(rows):
        tag = "th" if i == 0 else "td"
        cells = "".join(f"<{tag}>{htmllib.escape(_text(v))}</{tag}>" for v in row)
        parts.append(f"<tr>{cells}</tr>")
    parts.append("</table>")
    return "\n".join(parts)


def table_markdown(rows: list[list]) -> str:
    if not rows:
        return ""

    def cell(v) -> str:
        return _text(v).replace("|", "\\|").replace("\n", " ")

    width = max(len(r) for r in rows)
    lines = ["| " + " | ".join(cell(v) for v in rows[0] + [None] * (width - len(rows[0]))) + " |",
             "|" + "|".join(["---"] * width) + "|"]
    for row in rows[1:]:
        lines.append("| " + " | ".join(cell(v) for v in row + [None] * (width - len(row))) + " |")
    return "\n".join(lines)


def convert(ctx: Context, src: Path, target: str) -> Result:
    target = target.lower()
    own = filetypes.normalized_format(src)
    if target == "pdf" and office.available() and own in ("xlsx", "xls", "ods", "xlsm", "numbers"):
        produced = office.convert(ctx, src, "pdf")
        out = ctx.out(src, "pdf")
        out.write_bytes(produced.read_bytes())
        return Result([out])
    ctx.progress(0.1)
    sheets = read(ctx, src, decimals=target in ("xlsx", "ods", "json"))
    ctx.check()
    ctx.progress(0.5)
    if not sheets:
        raise EngineError(_("This spreadsheet is empty."))
    if target in ("csv", "tsv", "json", "md") and len(sheets) > 1:
        from rayonite.naming import unique_path

        folder = ctx.out_dir(src, target.upper())
        for name, rows in sheets:
            # Distinct sheet names can give the same file name ('A<B' and 'A>B' both give 'A_B').
            path = unique_path(folder / f"{filetypes.stem(src)} - {_safe(name)}.{target}")
            _write_single(target, rows, path)
        return Result([folder])
    out = ctx.out(src, target)
    if target == "xlsx":
        write_xlsx(sheets, out)
    elif target == "ods":
        write_ods(sheets, out)
    elif target in ("csv", "tsv", "json", "md"):
        _write_single(target, sheets[0][1], out)
    elif target == "html":
        from rayonite.engine.documents import wrap_html

        body = "\n".join(table_html(name, rows, len(sheets) > 1) for name, rows in sheets)
        out.write_text(wrap_html(body, filetypes.stem(src)), encoding="utf-8")
    elif target == "pdf":
        from rayonite.engine.documents import html_to_pdf

        body = "\n".join(table_html(name, rows, len(sheets) > 1) for name, rows in sheets)
        html_to_pdf(ctx, body, out, filetypes.stem(src))
    else:
        raise EngineError(_("Unsupported conversion."))
    return Result([out])


def _write_single(target: str, rows: list[list], path: Path) -> None:
    if target == "csv":
        write_delimited(rows, path, ",")
    elif target == "tsv":
        write_delimited(rows, path, "\t")
    elif target == "json":
        path.write_text(json.dumps(rows_to_json(rows), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    elif target == "md":
        path.write_text(table_markdown(rows) + "\n", encoding="utf-8")


def _safe(name: str) -> str:
    from rayonite.naming import safe_filename

    return safe_filename(name, "Sheet")
