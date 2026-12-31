"""Optional local PDF rendering and OCR for reference pages.

Install pypdfium2 (tested with 5.16.1) and Pillow (13.0.0) for
rendering; OCR also requires tesserocr (2.13.0), its native Tesseract
and Leptonica libraries, and the requested Tesseract traineddata files.
Set TESSDATA_PREFIX to the tessdata directory, or place the files in
sys.prefix/tessdata. Tesseract's normal data search is used otherwise.
"""
import io
import math
import os
import re
import sys
from contextlib import closing, contextmanager
from pathlib import Path

# Bound both the image allocation and a single pathological image dimension.
_MAX_PIXELS = 40_000_000
_MAX_DIMENSION = 20_000
_MAX_DPI = 600
_OCR_DPI = 300
_LANGUAGE = re.compile(r'[A-Za-z0-9_-]+(?:\+[A-Za-z0-9_-]+)*\Z')


class _PageImageError(ValueError):
    pass


@contextmanager
def _image(path: Path, page_index: int, dpi: int):
    """Own native resources until the caller is finished with the bitmap."""
    if not isinstance(page_index, int) or isinstance(page_index, bool) or page_index < 0:
        raise ValueError('Invalid PDF page index; expected a non-negative integer')
    if not isinstance(dpi, int) or isinstance(dpi, bool) or not 1 <= dpi <= _MAX_DPI:
        raise ValueError(f'Invalid render DPI; expected an integer from 1 to {_MAX_DPI}')
    try:
        import pypdfium2
        from PIL import Image  # noqa: F401 - required by bitmap.to_pil()
    except ImportError as exc:
        raise ValueError('PDF rendering requires pypdfium2 and Pillow; install both packages') from exc

    try:
        with closing(pypdfium2.PdfDocument(path)) as document:
            if page_index >= len(document):
                raise _PageImageError(f'Invalid PDF page index {page_index}; document has {len(document)} pages')
            with closing(document[page_index]) as page:
                width, height = page.get_size()
                scale = dpi / 72
                if not math.isfinite(width) or not math.isfinite(height) or width <= 0 or height <= 0:
                    raise _PageImageError('Invalid PDF page dimensions')
                pixel_width, pixel_height = math.ceil(width * scale), math.ceil(height * scale)
                if (pixel_width > _MAX_DIMENSION or pixel_height > _MAX_DIMENSION
                        or pixel_width * pixel_height > _MAX_PIXELS):
                    raise _PageImageError('PDF page render exceeds the image size limit')
                with closing(page.render(scale=scale)) as bitmap, closing(bitmap.to_pil()) as image:
                    yield image
    except _PageImageError:
        raise
    except Exception as exc:
        raise ValueError(f'Failed to render PDF page {page_index}: {exc}') from exc


def render(path: Path, page_index: int, dpi: int) -> bytes:
    """Render a zero-based PDF page to PNG, subject to allocation limits."""
    with _image(path, page_index, dpi) as image:
        output = io.BytesIO()
        image.save(output, format='PNG')
        return output.getvalue()


def ocr(path: Path, page_index: int, language: str) -> str:
    """Recognize a reference PDF page locally using installed Tesseract data."""
    if not isinstance(language, str) or not _LANGUAGE.fullmatch(language):
        raise ValueError('Invalid OCR language; use Tesseract language codes separated by +')
    try:
        import tesserocr
    except ImportError as exc:
        raise ValueError('OCR requires tesserocr and Pillow; install them and Tesseract language data') from exc

    prefix = os.environ.get('TESSDATA_PREFIX')
    if not prefix:
        local_data = Path(sys.prefix) / 'tessdata'
        prefix = str(local_data) if local_data.is_dir() else None
    options = {'lang': language}
    if prefix:
        options['path'] = prefix
    try:
        with tesserocr.PyTessBaseAPI(**options) as api, _image(path, page_index, _OCR_DPI) as image:
            api.SetImage(image)
            return api.GetUTF8Text()
    except RuntimeError as exc:
        raise ValueError(f'OCR failed for language {language!r}; check Tesseract and its traineddata: {exc}') from exc
