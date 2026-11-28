import io
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.shared.export import letterhead
from app.shared.export.render import render_pdf, render_xlsx


def test_pdf_letterhead_is_page_centered_and_omits_invoice_terms(monkeypatch):
    from fpdf import FPDF

    drawn = []
    original = FPDF.multi_cell

    def capture(pdf, w, h=None, text='', *args, **kwargs):
        drawn.append((text, pdf.get_x() + w / 2, pdf.w / 2))
        return original(pdf, w, h, text, *args, **kwargs)

    monkeypatch.setattr(FPDF, 'multi_cell', capture)
    identity = letterhead.Letterhead('MJ Printing', logo=str(Path(__file__).resolve().parents[2] / 'app/assets/logo.png'))
    render_pdf(title='Customer Statement', columns=[{'key': 'name', 'label': 'Name'}],
               rows=[{'name': 'Customer A'}], letterhead=identity)
    for value in (identity.name, identity.address, identity.phone):
        matches = [item for item in drawn if item[0] == value]
        assert matches
        for _, center, page_center in matches:
            assert center == pytest.approx(page_center)
    for text, _, _ in drawn:
        assert 'ចំណាំ / Note' not in text
        assert not any(note in text for note in letterhead.DOCUMENT_NOTES)


async def test_report_contacts_use_owner_static_wording(monkeypatch):
    async def app_info(service):
        return {'businessName': 'Configured title', 'address': 'Old address', 'supportPhone': 'Old phone',
                'description': 'Printing services', 'branding': {}}
    monkeypatch.setattr(letterhead, 'get_app_info', app_info)
    identity = await letterhead.report_letterhead(object())
    assert identity.name == 'Configured title'
    assert identity.address == letterhead.LETTERHEAD_ADDRESS
    assert identity.phone == 'Telephone No.: +855 081 99 25 15 / 096 20 21 233 / 068 99 25 15 / 099 99 25 15'
    assert identity.description == 'Printing services'


def test_pdf_statement_metadata_is_larger_left_aligned_and_table_centered(monkeypatch):
    from fpdf import FPDF
    from fpdf.enums import Align

    metadata = []
    tables = []
    original_cell, original_table = FPDF.multi_cell, FPDF.table

    def capture_cell(pdf, w, h=None, text='', *args, **kwargs):
        metadata.append((text, pdf.font_size_pt, kwargs.get('align'), pdf.get_x()))
        return original_cell(pdf, w, h, text, *args, **kwargs)

    def capture_table(pdf, *args, **kwargs):
        tables.append(kwargs)
        return original_table(pdf, *args, **kwargs)

    monkeypatch.setattr(FPDF, 'multi_cell', capture_cell)
    monkeypatch.setattr(FPDF, 'table', capture_table)
    subtitle = 'Customer Name: customer A\nកាលបរិច្ឆេទ: 2026-11-01 - 2026-11-28'
    render_pdf(title='Customer Statement', subtitle=subtitle,
               columns=[{'key': 'name', 'label': 'Invoice'}, {'key': 'total', 'label': 'Total', 'type': 'money'}],
               rows=[{'name': 'INV-1', 'total': 10}])
    for text in (subtitle, 'ចំនួនប្រតិបត្តិការ: 1'):
        item = next(item for item in metadata if item[0] == text)
        assert item[1] == 10
        assert item[2] == Align.L
        assert item[3] == 8
    assert all(align == Align.C for align in tables[0]['text_align'])


def test_excel_omits_invoice_terms_and_preserves_data_formulas():
    data = render_xlsx(title='Customer Statement', columns=[{'key': 'amount', 'label': 'Amount', 'type': 'money'}],
                       rows=[{'amount': 12.34}], letterhead=letterhead.Letterhead('MJ'))
    sheet = load_workbook(io.BytesIO(data)).active
    cells = [cell for row in sheet for cell in row if cell.value is not None]
    values = [cell.value for cell in cells]
    assert letterhead.LETTERHEAD_ADDRESS in values
    assert letterhead.LETTERHEAD_PHONE in values
    assert 'ចំណាំ / Note' not in values
    for note in letterhead.DOCUMENT_NOTES:
        assert f'• {note}' not in values
    first_data_row = int(sheet.freeze_panes[1:])
    assert sheet.cell(first_data_row, 1).value == 12.34
    assert sheet.cell(first_data_row + 1, 1).value == f'=SUM(A{first_data_row}:A{first_data_row})'
    assert sheet.auto_filter.ref.endswith(str(first_data_row))
    assert sheet.max_row == first_data_row + 1
