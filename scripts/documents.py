"""Extract traceable manuscript blocks without executing document content."""
import re
from pathlib import Path

from audit import extract
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from markdown_it import MarkdownIt


def _block(text, location, *, heading=False, scan=None):
    result = {'text': text, 'location': location}
    if heading:
        result['heading'] = True
    if scan is not None and scan != text:
        result['scan'] = scan
    return result


def _plain(text, prefix='line'):
    blocks = []
    lines = text.splitlines()
    start = None
    for i in range(len(lines) + 1):
        if i < len(lines) and lines[i].strip():
            if start is None:
                start = i
        elif start is not None:
            blocks.append(_block('\n'.join(lines[start:i]), f'{prefix} {start + 1}'))
            start = None
    return blocks


def _pdf(path):
    blocks = []
    for index, text in extract(path):
        if not text or not text.strip():
            raise ValueError(f'PDF page {index + 1} has no extractable text')
        # A page remains one block, preserving the extractor's text and page reference.
        blocks.append(_block(text, f'page {index + 1}'))
    if not blocks:
        raise ValueError('PDF contains no pages')
    return blocks


def _docx(path):
    try:
        document = Document(path)
    except PackageNotFoundError as exc:
        raise ValueError(f'Not a readable DOCX: {path}') from exc
    blocks = []
    def walk(parent, location=''):
        paragraph_number = table_number = 0
        for child in parent._element.iterchildren():
            if child.tag == qn('w:p'):
                paragraph_number += 1
                paragraph = Paragraph(child, parent)
                text = paragraph.text
                if text.strip():
                    style = paragraph.style.name if paragraph.style else ''
                    block = _block(text, f'{location}paragraph {paragraph_number}',
                                   heading=style.lower().startswith('heading'))
                    spans = []
                    offset = 0
                    for item in paragraph.iter_inner_content():
                        runs = [item] if hasattr(item, 'font') else item.runs
                        for run in runs:
                            end = offset + len(run.text)
                            if run.font.superscript and end > offset:
                                spans.append([offset, end])
                            offset = end
                    if spans:
                        block['superscripts'] = spans
                    blocks.append(block)
            elif child.tag == qn('w:tbl'):
                table_number += 1
                table = Table(child, parent)
                for row_index, row in enumerate(table.rows, 1):
                    seen = set()
                    for cell_index, cell in enumerate(row.cells, 1):
                        if cell._tc in seen:
                            continue
                        seen.add(cell._tc)
                        walk(cell, f'{location}table {table_number}, row {row_index}, cell {cell_index}, ')
    # Document's element includes body; cells expose their content directly.
    walk(document._body)
    return blocks


def _mask_range(chars, start, end):
    for i in range(start, end):
        if chars[i] != '\n':
            chars[i] = ' '


def _markdown_scan(text):
    chars = list(text)
    # Backtick code spans can use any matching delimiter length.
    code = re.compile(r'(?<!`)`+').finditer(text)
    delimiters = list(code)
    i = 0
    while i < len(delimiters):
        opening = delimiters[i]
        j = i + 1
        while j < len(delimiters) and len(delimiters[j].group()) != len(opening.group()):
            j += 1
        if j < len(delimiters):
            _mask_range(chars, opening.start(), delimiters[j].end())
            i = j + 1
        else:
            i += 1
    # Mask inline link destinations, preserving the visible link label.
    for match in re.finditer(r'(?<!!)\]\(', text):
        if chars[match.start()] == ' ':
            continue
        depth, pos = 1, match.end()
        while pos < len(text) and depth:
            if text[pos] == '\\':
                pos += 2
                continue
            if text[pos] == '(':
                depth += 1
            elif text[pos] == ')':
                depth -= 1
            pos += 1
        if depth == 0:
            _mask_range(chars, match.start() + 1, pos)
    for match in re.finditer(r'<(?:https?://|mailto:)[^<>\s]+>', text, re.IGNORECASE):
        _mask_range(chars, match.start(), match.end())
    return ''.join(chars)


def _markdown(path):
    text = path.read_text(encoding='utf-8-sig')
    lines = text.splitlines(keepends=True)
    tokens = MarkdownIt().parse(text)
    blocks = []
    for token in tokens:
        if token.type not in ('paragraph_open', 'heading_open') or not token.map:
            continue
        start, end = token.map
        raw = ''.join(lines[start:end]).rstrip('\r\n')
        if raw.strip():
            blocks.append(_block(raw, f'line {start + 1}', heading=token.type == 'heading_open',
                                 scan=_markdown_scan(raw)))
    return blocks


def _tex(path):
    text = path.read_text(encoding='utf-8-sig')
    lines = text.splitlines()
    masked = []
    for line in lines:
        chars = list(line)
        for i, ch in enumerate(line):
            if ch == '%':
                backslashes = 0
                j = i - 1
                while j >= 0 and line[j] == '\\':
                    backslashes += 1
                    j -= 1
                if backslashes % 2 == 0:
                    _mask_range(chars, i, len(chars))
                    break
        masked.append(''.join(chars))
    blocks = []
    start = None
    # Structural lines delimit blocks even without intervening blank lines.
    structural = re.compile(r'^\s*\\(?:part|chapter|(?:sub)*section|paragraph|subparagraph|bibitem|end\{thebibliography\})\*?(?:\s*\[|\s*\{|$)')
    def emit(end):
        raw = '\n'.join(lines[start:end])
        scan = '\n'.join(masked[start:end])
        if scan.strip():
            heading = bool(re.match(r'^\s*\\(?:part|chapter|(?:sub)*section|paragraph|subparagraph)\*?(?:\s*\[|\s*\{)', scan))
            blocks.append(_block(raw, f'line {start + 1}', heading=heading, scan=scan))
    for i in range(len(lines) + 1):
        if i == len(lines) or not masked[i].strip():
            if start is not None:
                emit(i)
                start = None
        elif structural.match(masked[i]):
            if start is not None:
                emit(i)
            start = i
        elif start is not None and re.match(r'^\s*\\(?:part|chapter|(?:sub)*section|paragraph|subparagraph)\*?(?:\s*\[|\s*\{)', masked[start]):
            emit(i)
            start = i
        elif start is None:
            start = i
    return blocks


def read_blocks(path: Path) -> list[dict]:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == '.txt':
        return _plain(path.read_text(encoding='utf-8-sig'))
    if suffix == '.pdf':
        return _pdf(path)
    if suffix == '.docx':
        return _docx(path)
    if suffix in ('.md', '.markdown'):
        return _markdown(path)
    if suffix == '.tex':
        return _tex(path)
    raise ValueError(f'Unsupported manuscript format: {suffix}')
