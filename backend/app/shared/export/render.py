"""Server-side report renderers: Excel (.xlsx via openpyxl) and PDF (fpdf2).

The PDF path uses fpdf2 with HarfBuzz text shaping (uharfbuzz) and an embedded
Noto Sans Khmer font, because reportlab cannot shape Khmer and drew blank /
garbled text. The SPA posts the page's filtered rows, so the exported file
contains exactly the data on screen (after search + date filters).
"""

from __future__ import annotations

import glob
import io
import logging
import re
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from app.shared.export.letterhead import Letterhead

logger = logging.getLogger("mj.export")

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF_MEDIA_TYPE = "application/pdf"
SUPPORTED_FORMATS = ("xlsx", "pdf")

# Hanuman (OFL, vendored under app/assets/fonts) covers Khmer *and* Latin in a
# single font, so fpdf2 needs no fallback font (its fallback+shaping leaked the
# Khmer font into neighbouring cells and dropped digits). The Noto Khmer family
# has no Latin glyphs, which is why the report PDF previously lost all numbers.
_VENDORED_FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
_REPORT_REGULAR_CANDIDATES = (
    str(_VENDORED_FONTS / "Hanuman-Regular.ttf"),
    "/usr/share/fonts/**/Hanuman-Regular.ttf",
)
_REPORT_BOLD_CANDIDATES = (
    str(_VENDORED_FONTS / "Hanuman-Bold.ttf"),
    "/usr/share/fonts/**/Hanuman-Bold.ttf",
)

_NUMERIC_TYPES = ("number", "money")
_MONEY_FORMAT = '#,##0.00'
_NUMBER_FORMAT = '#,##0.####'
_DATE_FORMAT = 'yyyy-mm-dd'


def _as_number(value) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) and Decimal(str(value)).is_finite()


def _text(value) -> str:
    return "" if value is None else str(value)


def _first_existing(candidates: tuple[str, ...]) -> str | None:
    for pattern in candidates:
        for path in glob.glob(pattern, recursive=True):
            return path
    return None


def _safe_sheet_name(title: str) -> str:
    cleaned = re.sub(r"[\[\]:*?/\\]", " ", str(title or "Sheet")).strip()
    return (cleaned or "Sheet")[:31]


def _column_type(column: dict, rows: list[dict]) -> str:
    explicit = str(column.get("type") or "").strip().lower()
    if explicit in ("text", "number", "money", "date"):
        return explicit
    # Infer when the caller did not classify the column.
    values = [row.get(column.get("key")) for row in rows]
    non_empty = [value for value in values if value not in (None, "")]
    if non_empty and all(_as_number(value) for value in non_empty):
        return "number"
    return "text"


def _format_money(value) -> str:
    try:
        amount = Decimal(str(value))
        return f"{amount:,.2f}" if amount.is_finite() else "0.00"
    except (TypeError, ValueError, InvalidOperation):
        return _text(value)


def _parse_date(value):
    if isinstance(value, datetime):
        return value.astimezone(ZoneInfo("Asia/Phnom_Penh")).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return _parse_date(parsed)
    except ValueError:
        return None


def _totals(columns: list[dict], rows: list[dict]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for column in columns:
        if _column_type(column, rows) not in _NUMERIC_TYPES:
            continue
        if not column.get("total", True):
            continue
        if _column_type(column, rows) == "money" and len({row.get("currency") for row in rows if row.get("currency")}) > 1:
            continue
        total = Decimal(0)
        found = False
        for row in rows:
            value = row.get(column.get("key"))
            if value in (None, ""):
                continue
            try:
                amount = Decimal(str(value))
                if not amount.is_finite():
                    continue
                total += amount
                found = True
            except (TypeError, ValueError, InvalidOperation):
                continue
        if found:
            totals[str(column.get("key"))] = total
    return totals


def _summary_lines(
    *, company: str, title: str, subtitle: str | None, generated_at: datetime, row_count: int
) -> list[str]:
    lines = [company, f"របាយការណ៍: {title}"]
    if subtitle:
        lines.append(subtitle)
    lines.append(
        f"កាលបរិច្ឆេទនាំចេញ: {generated_at.strftime('%Y-%m-%d %H:%M')} · "
        f"ចំនួនប្រតិបត្តិការ: {row_count}"
    )
    return lines


# --------------------------------------------------------------------- excel


def render_xlsx(
    *,
    title: str,
    columns: list[dict],
    rows: list[dict],
    subtitle: str | None = None,
    company: str = "Stock & POS",
    letterhead: Letterhead | None = None,
    workbook=None,
) -> bytes:
    """Styled spreadsheet: title, filter info, bold header, auto-filter, freeze,
    typed number/date formats, real SUM formulas, and A4 fit-to-width printing."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.properties import PageSetupProperties

    generated_at = datetime.now(ZoneInfo("Asia/Phnom_Penh"))
    standalone = workbook is None
    if standalone:
        workbook = Workbook()
        workbook.remove(workbook.active)
    sheet = workbook.create_sheet(_safe_sheet_name(title))
    sheet.sheet_view.showGridLines = False
    last_column = get_column_letter(max(len(columns), 4))
    identity = letterhead or Letterhead(company)
    # Center the title/details on the sheet, with the logo in the left zone.
    if identity.logo:
        from openpyxl.drawing.image import Image
        from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
        from openpyxl.drawing.xdr import XDRPositiveSize2D
        from openpyxl.utils.units import pixels_to_EMU
        logo = Image(identity.logo)
        ratio = min(95 / logo.width, 64 / logo.height)
        logo.width, logo.height = logo.width * ratio, logo.height * ratio
        logo.anchor = OneCellAnchor(
            _from=AnchorMarker(col=0, row=0),
            ext=XDRPositiveSize2D(pixels_to_EMU(logo.width), pixels_to_EMU(logo.height)),
        )
        sheet.add_image(logo)
    header_lines = [identity.name]
    if identity.description:
        header_lines.append(identity.description)
    header_lines.extend(line for line in (identity.address, identity.phone, identity.email) if line)
    header_start = 2 if identity.logo else 1
    for index, line in enumerate(header_lines, start=1):
        sheet.merge_cells(start_row=index, start_column=header_start, end_row=index, end_column=max(len(columns), 4))
        cell = sheet.cell(index, header_start, line)
        cell.data_type = "s"
        cell.font = Font(name="Hanuman", bold=index == 1, size=18 if index == 1 else 10)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sheet.row_dimensions[index].height = max(28 if index == 1 else 15, len(line.splitlines()) * 14)

    summary = _summary_lines(
        company=identity.name, title=title, subtitle=subtitle, generated_at=generated_at, row_count=len(rows)
    )
    row = len(header_lines) + 1
    for index, line in enumerate(summary[1:]):
        sheet.merge_cells(f"A{row}:{last_column}{row}")
        cell = sheet.cell(row=row, column=1, value=line)
        cell.data_type = "s"
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        sheet.row_dimensions[row].height = max(18, len(line.splitlines()) * 14)
        cell.font = Font(name="Hanuman", bold=index == 0, size=14 if index == 0 else 10, color="FF000000")
        row += 1

    header_row = row
    header_fill = PatternFill("solid", fgColor="FFD9D9D9")
    header_font = Font(name="Hanuman", bold=True, color="FF000000")
    thin = Side(style="thin", color="FFCBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for index, column in enumerate(columns, start=1):
        cell = sheet.cell(row=header_row, column=index, value=str(column.get("label", "")))
        cell.data_type = "s"
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False, shrink_to_fit=True)
        cell.border = border
    sheet.row_dimensions[header_row].height = 23

    types = {str(column.get("key")): _column_type(column, rows) for column in columns}
    first_data_row = header_row + 1
    for offset, data_row in enumerate(rows, start=first_data_row):
        sheet.row_dimensions[offset].height = 17
        for index, column in enumerate(columns, start=1):
            key = str(column.get("key"))
            value = data_row.get(key)
            cell = sheet.cell(row=offset, column=index)
            cell.font = Font(name="Hanuman", size=10)
            column_kind = types[key]
            if column_kind in _NUMERIC_TYPES and _as_number(value):
                cell.value = value
                cell.number_format = _MONEY_FORMAT if column_kind == "money" else _NUMBER_FORMAT
                cell.alignment = Alignment(horizontal="right", vertical="center", shrink_to_fit=True)
            elif column_kind == "date" and _parse_date(value) is not None:
                cell.value = _parse_date(value)
                cell.number_format = _DATE_FORMAT
                cell.alignment = Alignment(horizontal="left", vertical="center", shrink_to_fit=True)
            else:
                cell.value = _text(value)
                # User-entered descriptions/names must never become formulas.
                cell.data_type = "s"
                cell.alignment = Alignment(vertical="center", wrap_text=False, shrink_to_fit=True)
            cell.border = border
    last_data_row = first_data_row + len(rows) - 1

    # Totals row with real SUM formulas for numeric columns.
    if rows and any(types[str(col.get("key"))] in _NUMERIC_TYPES and col.get("total", True) for col in columns):
        total_row = last_data_row + 1
        total_font = Font(name="Hanuman", bold=True)
        for index, column in enumerate(columns, start=1):
            key = str(column.get("key"))
            cell = sheet.cell(row=total_row, column=index)
            cell.font = total_font
            cell.border = border
            if types[key] in _NUMERIC_TYPES and column.get("total", True):
                letter = get_column_letter(index)
                # Mixed document currencies have no meaningful grand total.
                currencies = {str(row.get("currency")) for row in rows if row.get("currency")}
                if types[key] != "money" or len(currencies) <= 1:
                    cell.value = f"=SUM({letter}{first_data_row}:{letter}{last_data_row})"
                cell.number_format = _MONEY_FORMAT if types[key] == "money" else _NUMBER_FORMAT
                cell.alignment = Alignment(horizontal="right", shrink_to_fit=True)
            elif index == 1:
                cell.value = "សរុប"
        last_data_row = total_row

    for index, column in enumerate(columns, start=1):
        width = len(str(column.get("label", ""))) + 2
        for data_row in rows[:200]:
            width = max(width, len(_text(data_row.get(str(column.get("key"))))) + 2)
        sheet.column_dimensions[get_column_letter(index)].width = min(max(width, 10), 45)
    if identity.logo:
        sheet.column_dimensions['A'].width = max(sheet.column_dimensions['A'].width, 14)

    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)
    if rows:
        last_column = get_column_letter(len(columns))
        sheet.auto_filter.ref = f"A{header_row}:{last_column}{first_data_row + len(rows) - 1}"
        sheet.print_area = f"A1:{last_column}{last_data_row}"
    sheet.print_area = f"A1:{get_column_letter(max(len(columns), 4))}{max(last_data_row, header_row)}"
    sheet.print_title_rows = f"1:{header_row}"
    sheet.page_setup.orientation = "landscape" if len(columns) > 6 else "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.page_margins.left = 0.5
    sheet.page_margins.right = 0.5
    sheet.page_margins.top = 0.5
    sheet.page_margins.bottom = 0.5

    if not standalone:
        return b""
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ----------------------------------------------------------------------- pdf


def _report_fonts() -> tuple[str | None, str | None]:
    return _first_existing(_REPORT_REGULAR_CANDIDATES), _first_existing(_REPORT_BOLD_CANDIDATES)


def render_pdf(
    *,
    title: str,
    columns: list[dict],
    rows: list[dict],
    subtitle: str | None = None,
    company: str = "Stock & POS",
    letterhead: Letterhead | None = None,
) -> bytes:
    """Portrait A4 report with a Khmer font,
    compact repeating header, fitted single-line cells, totals and page
    numbers (ទំព័រ X / Y)."""
    from fpdf import FPDF
    from fpdf.enums import Align, XPos, YPos
    from fpdf.fonts import FontFace

    generated_at = datetime.now(ZoneInfo("Asia/Phnom_Penh"))
    identity = letterhead or Letterhead(company)
    regular, bold = _report_fonts()
    unicode_ok = regular is not None

    def safe(value) -> str:
        """Fall back to Latin text when no Unicode (Khmer) font is available."""
        text = _text(value)
        if unicode_ok:
            return text
        return text.encode("latin-1", "replace").decode("latin-1")

    total_label = "សរុប" if unicode_ok else "Total"

    class _ReportPDF(FPDF):
        def header(self) -> None:
            top = self.get_y()
            inset = 36 if identity.logo else 0
            if identity.logo:
                self.image(identity.logo, x=self.l_margin, y=top, w=32, h=25, keep_aspect_ratio=True)
            self.set_x(self.l_margin + inset)
            self.set_font(family, bold_style, 17)
            self.set_text_color(0, 0, 0)
            self.multi_cell(self.epw - inset, 8, safe(identity.name), align=Align.C, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            self.set_font(family, "", 8)
            for line in (identity.description, identity.address, identity.phone, identity.email):
                if line:
                    self.set_x(self.l_margin + inset)
                    self.multi_cell(self.epw - inset, 4, safe(line), align=Align.C, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            self.set_y(max(self.get_y(), top + (25 if identity.logo else 0)) + 1)
            self.set_font(family, bold_style, 13)
            self.set_text_color(30, 41, 59)
            self.multi_cell(self.epw, 6, safe(title), align=Align.C, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            self.set_font(family, "", 8)
            self.set_text_color(100, 116, 139)
            if subtitle:
                self.multi_cell(self.epw, 4, safe(subtitle), align=Align.C, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            meta_label = "កាលបរិច្ឆេទនាំចេញ" if unicode_ok else "Exported"
            rows_label = "ចំនួនប្រតិបត្តិការ" if unicode_ok else "Rows"
            self.multi_cell(self.epw, 4,
                f"{meta_label}: {generated_at.strftime('%Y-%m-%d %H:%M')} · {rows_label}: {len(rows)}",
                align=Align.C, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            self.ln(2)
            self.set_font(family, "", 8)
            self.set_text_color(15, 23, 42)

        def footer(self) -> None:  # page numbers on every page
            self.set_y(-12)
            self.set_font(family, "", 8)
            self.set_text_color(120, 120, 120)
            width = (self.w - self.l_margin - self.r_margin) / 2
            page_text = (
                f"ទំព័រ {self.page_no()} / {{nb}}"
                if unicode_ok
                else f"Page {self.page_no()} / {{nb}}"
            )
            self.set_x(self.l_margin)
            self.cell(width, 6, safe(identity.name), align=Align.L)
            self.cell(width, 6, page_text, align=Align.R)

    pdf = _ReportPDF(orientation="P", unit="mm", format="A4")
    pdf.set_margins(8, 8, 8)
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.alias_nb_pages()

    family = "helvetica"
    if regular:
        pdf.add_font(family="report", style="", fname=regular)
        if bold:
            pdf.add_font(family="report", style="B", fname=bold)
        family = "report"
        try:
            pdf.set_text_shaping(True)
        except Exception:  # noqa: BLE001 - shaping optional; still renders with the font
            logger.warning("Text shaping unavailable; Khmer may render imperfectly")

    bold_style = "B" if (regular and bold) else ""
    types = {str(column.get("key")): _column_type(column, rows) for column in columns}

    def cell_text(key: str, value) -> str:
        if value in (None, ""):
            return ""
        if types[key] == "money":
            return _format_money(value)
        if types[key] == "date":
            parsed = _parse_date(value)
            if parsed:
                return parsed.strftime("%Y-%m-%d %H:%M" if isinstance(parsed, datetime) else "%Y-%m-%d")
        return safe(value)

    totals = _totals(columns, rows)
    pdf.set_draw_color(203, 213, 225)
    pdf.add_page()

    def single_line(value) -> str:
        return ' '.join(safe(value).split())

    @lru_cache(maxsize=4096)
    def text_width(value: str, bold: bool = False) -> float:
        with pdf.use_font_face(FontFace(size_pt=8, emphasis=bold_style if bold else "")):
            return pdf.get_string_width(value)

    headings = [single_line(column.get('label', '')) for column in columns]
    total_cells = [
        _format_money(totals[str(column.get('key'))]) if str(column.get('key')) in totals
        else (total_label if index == 0 else '')
        for index, column in enumerate(columns)
    ]
    # Allocate width by actual shaped text, bounding long descriptions so one
    # verbose field cannot squeeze every numeric column. Individual cells fit
    # their full value at a smaller size when necessary; no clipping/ellipsis.
    weights = []
    for index, column in enumerate(columns):
        key = str(column.get('key'))
        needed = max(text_width(headings[index], True), text_width(total_cells[index], True))
        for row in rows[:200]:
            needed = max(needed, text_width(single_line(cell_text(key, row.get(key)))))
        weights.append(min(60, max(14, needed + 2.2)))
    widths = [pdf.epw * weight / sum(weights) for weight in weights]
    padding = min(1.1, min(widths) * 0.1)
    aligns = tuple(Align.R if types[str(column.get('key'))] in _NUMERIC_TYPES else Align.L for column in columns)
    with pdf.table(text_align=aligns, col_widths=widths, line_height=5,
                   padding=(0.7, padding), width=pdf.epw, first_row_as_headings=True) as table:
        def add_row(values, *, bold=False):
            row = table.row()
            for index, value in enumerate(values):
                value = single_line(value)
                available = widths[index] - 2 * padding
                measured = text_width(value, bold)
                size = min(8, 8 * available / measured * 0.96) if measured else 8
                row.cell(value, style=FontFace(size_pt=size, emphasis=bold_style if bold else ""))

        add_row(headings, bold=True)
        for data_row in rows:
            add_row([cell_text(str(column.get('key')), data_row.get(str(column.get('key')))) for column in columns])
        if totals:
            add_row(total_cells, bold=True)

    return bytes(pdf.output())


def render_table(
    *,
    fmt: str,
    title: str,
    columns: list[dict],
    rows: list[dict],
    subtitle: str | None = None,
    company: str = "Stock & POS",
    letterhead: Letterhead | None = None,
) -> tuple[bytes, str, str]:
    """Render one table; returns (content, media_type, extension)."""
    normalized = str(fmt or "").strip().lower()
    if normalized not in SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported export format: {fmt}")
    if normalized == "xlsx":
        content = render_xlsx(title=title, columns=columns, rows=rows, subtitle=subtitle, company=company, letterhead=letterhead)
        return content, XLSX_MEDIA_TYPE, "xlsx"
    content = render_pdf(title=title, columns=columns, rows=rows, subtitle=subtitle, company=company, letterhead=letterhead)
    return content, PDF_MEDIA_TYPE, "pdf"


def export_filename(title: str, extension: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", str(title or "export")).strip("-") or "export"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{base}-{stamp}.{extension}"


def render_report_bundle(*, tables, fmt: str, subtitle: str, letterhead: Letterhead):
    """Synchronous file rendering; callers run it in the worker thread pool."""
    from openpyxl import Workbook

    buffer = io.BytesIO()
    if fmt == "xlsx":
        workbook = Workbook()
        workbook.remove(workbook.active)
        for table in tables:
            render_xlsx(title=table.title, columns=table.columns, rows=table.rows,
                        subtitle=f"{subtitle}\n{table.note}", letterhead=letterhead, workbook=workbook)
        workbook.save(buffer)
        return buffer.getvalue(), XLSX_MEDIA_TYPE, "xlsx"
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for table in tables:
            archive.writestr(f"{table.title}.pdf", render_pdf(
                title=table.title, columns=table.columns, rows=table.rows,
                subtitle=f"{subtitle}\n{table.note}", letterhead=letterhead,
            ))
    return buffer.getvalue(), "application/zip", "zip"
