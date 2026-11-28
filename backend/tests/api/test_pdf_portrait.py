"""Physical page geometry stays portrait even at the export column limit."""
import re

import pytest

from app.shared.export.letterhead import Letterhead
from app.shared.export.render import render_pdf


@pytest.mark.parametrize('title, column_count, expected_pages', [
    ('Report', 1, 1), ('Report', 6, 1), ('Report', 7, 2), ('Report', 80, 20),
    ('Customer Statement', 7, 2), ('Supplier Statement', 5, 1),
])
def test_report_pdf_keeps_all_column_groups_on_portrait_a4(title, column_count, expected_pages):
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
