import io
import os
import sys
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from page_images import ocr, render


@pytest.fixture
def paper(tmp_path):
    path = tmp_path / 'reference.pdf'
    pdf = canvas.Canvas(str(path), pagesize=(612, 792))
    pdf.setFont('Helvetica', 30)
    pdf.drawString(72, 650, 'FIRST REFERENCE PAGE')
    pdf.showPage()
    pdf.setFont('Helvetica', 30)
    pdf.drawString(72, 650, 'SECOND REFERENCE PAGE')
    pdf.save()
    return path


def test_render_real_pdf_pages(paper):
    pytest.importorskip('pypdfium2')
    image_module = pytest.importorskip('PIL.Image')
    first = render(paper, 0, 72)
    second = render(paper, 1, 72)
    assert first.startswith(b'\x89PNG\r\n\x1a\n')
    assert first != second
    with image_module.open(io.BytesIO(first)) as image:
        assert image.size == (612, 792)


def test_render_invalid_page_and_dpi(paper):
    with pytest.raises(ValueError, match='page index'):
        render(paper, -1, 72)
    with pytest.raises(ValueError, match='DPI'):
        render(paper, 0, 0)
    with pytest.raises(ValueError, match='DPI'):
        render(paper, 0, 601)
    pytest.importorskip('pypdfium2')
    pytest.importorskip('PIL')
    with pytest.raises(ValueError, match='page index'):
        render(paper, 2, 72)


def test_render_rejects_excessive_allocation(tmp_path):
    pytest.importorskip('pypdfium2')
    pytest.importorskip('PIL')
    path = tmp_path / 'large.pdf'
    pdf = canvas.Canvas(str(path), pagesize=(10000, 10000))
    pdf.drawString(10, 10, 'large')
    pdf.save()
    with pytest.raises(ValueError, match='size limit'):
        render(path, 0, 300)


def test_render_missing_dependency(paper, monkeypatch):
    monkeypatch.setitem(sys.modules, 'pypdfium2', None)
    with pytest.raises(ValueError, match='pypdfium2 and Pillow'):
        render(paper, 0, 72)


def test_render_bad_pdf(tmp_path):
    pytest.importorskip('pypdfium2')
    pytest.importorskip('PIL')
    path = tmp_path / 'bad.pdf'
    path.write_bytes(b'not a pdf')
    with pytest.raises(ValueError, match='Failed to render PDF'):
        render(path, 0, 72)


def test_ocr_real_pdf(paper):
    pytest.importorskip('pypdfium2')
    pytest.importorskip('PIL')
    pytest.importorskip('tesserocr')
    prefix = os.environ.get('TESSDATA_PREFIX') or str(Path(sys.prefix) / 'tessdata')
    if not (Path(prefix) / 'eng.traineddata').is_file():
        pytest.skip('English Tesseract traineddata is not provisioned')
    text = ocr(paper, 1, 'eng')
    assert 'SECOND REFERENCE PAGE' in text.upper()
    assert 'FIRST REFERENCE PAGE' not in text.upper()


@pytest.mark.parametrize('language', ['', '../eng', 'eng/other', 'eng --help', '+eng'])
def test_ocr_rejects_invalid_language(paper, language):
    with pytest.raises(ValueError, match='Invalid OCR language'):
        ocr(paper, 0, language)


def test_ocr_missing_dependency(paper, monkeypatch):
    monkeypatch.setitem(sys.modules, 'tesserocr', None)
    with pytest.raises(ValueError, match='tesserocr and Pillow'):
        ocr(paper, 0, 'eng')


def test_ocr_missing_language_data(paper, tmp_path, monkeypatch):
    pytest.importorskip('pypdfium2')
    pytest.importorskip('PIL')
    pytest.importorskip('tesserocr')
    monkeypatch.setenv('TESSDATA_PREFIX', str(tmp_path))
    with pytest.raises(ValueError, match='OCR failed.*traineddata'):
        ocr(paper, 0, 'eng')
