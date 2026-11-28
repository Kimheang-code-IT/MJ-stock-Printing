"""Physical page geometry stays portrait even at the export column limit."""
import re
import io
from pathlib import Path

import pytest

from app.shared.export.letterhead import Letterhead
from app.shared.export.render import render_pdf, render_xlsx


@pytest.mark.parametrize('title, column_count, expected_pages', [
    ('Report', 1, 1), ('Report', 6, 1), ('Report', 7, 1), ('Report', 80, 1),
    ('Customer Statement', 7, 1), ('Supplier Statement', 5, 1),
])
def test_report_pdf_keeps_all_columns_together_on_portrait_a4(title, column_count, expected_pages):
    columns = [{'key': f'field{i}', 'label': f'Field {i}'} for i in range(column_count)]
    content = render_pdf(title=title, columns=columns,
                         rows=[{f'field{i}': f'Value {i}' for i in range(column_count)}],
                         letterhead=Letterhead('Test Company', description='Description line'))
    pages = re.findall(rb'/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]', content)
    # fpdf2 shares an inherited MediaBox on the Pages tree when all sheets
    # have the same size, so count leaf Page objects separately.
    assert len(re.findall(rb'/Type\s*/Page\b', content)) == expected_pages
    assert pages
    for width, height in pages:
        assert float(width) == pytest.approx(595.28, abs=0.1)
        assert float(height) == pytest.approx(841.89, abs=0.1)


def test_excel_has_compact_letterhead_and_single_line_table_cells():
    from openpyxl import load_workbook

    logo = Path(__file__).resolve().parents[2] / 'app/assets/logo.png'
    content = render_xlsx(title='Customer Statement',
        columns=[{'key': 'invoice', 'label': 'Invoice Number'}, {'key': 'amount', 'label': 'Paid Amount', 'type': 'money'}],
        rows=[{'invoice': 'INV-000001', 'amount': 1200.25}],
        letterhead=Letterhead('Test Company', description='Khmer description\nEnglish description', logo=str(logo)))
    sheet = load_workbook(io.BytesIO(content)).active
    assert sheet['B1'].value == 'Test Company'
    assert sheet['B2'].value == 'Khmer description\nEnglish description'
    assert sheet.row_dimensions[1].height == 28
    assert sheet.row_dimensions[2].height == 28
    header_row = int(re.search(r'\d+', sheet.freeze_panes).group()) - 1
    for row in sheet.iter_rows(min_row=1, max_row=header_row):
        assert any(cell.value is not None for cell in row), 'Unnecessary blank header row'
    for row in sheet.iter_rows(min_row=header_row, max_row=header_row + 1, max_col=2):
        for cell in row:
            assert cell.alignment.shrinkToFit and not cell.alignment.wrapText
    assert sheet.cell(header_row + 1, 2).value == 1200.25
    assert sheet.cell(header_row + 2, 2).value == f'=SUM(B{header_row + 1}:B{header_row + 1})'
