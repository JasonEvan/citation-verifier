import sys
from pathlib import Path

import pytest
from docx import Document
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from documents import read_blocks


def test_plain_text_paragraph_locations(tmp_path):
    path = tmp_path / 'paper.txt'
    path.write_text('First line\ncontinued [1].\n\nSecond [2].\n', encoding='utf-8')
    assert read_blocks(path) == [
        {'text': 'First line\ncontinued [1].', 'location': 'line 1'},
        {'text': 'Second [2].', 'location': 'line 4'},
    ]


def test_pdf_pages_and_missing_text(tmp_path):
    path = tmp_path / 'paper.pdf'
    pdf = canvas.Canvas(str(path))
    pdf.drawString(50, 700, 'First page [1]')
    pdf.showPage()
    pdf.drawString(50, 700, 'Second page [2]')
    pdf.save()
    blocks = read_blocks(path)
    assert [block['location'] for block in blocks] == ['page 1', 'page 2']
    assert 'First page [1]' in blocks[0]['text']
    assert 'Second page [2]' in blocks[1]['text']

    blank = tmp_path / 'blank.pdf'
    pdf = canvas.Canvas(str(blank))
    pdf.drawString(50, 700, 'Text')
    pdf.showPage()
    pdf.showPage()
    pdf.save()
    with pytest.raises(ValueError, match='page 2'):
        read_blocks(blank)


def test_docx_tables_headings_and_superscripts(tmp_path):
    path = tmp_path / 'paper.docx'
    doc = Document()
    doc.add_heading('Results', level=1)
    paragraph = doc.add_paragraph('Claim')
    paragraph.add_run('1').font.superscript = True
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = 'Table claim [2]'
    table.cell(0, 1).text = 'Other cell'
    doc.save(path)
    blocks = read_blocks(path)
    assert blocks[0] == {'text': 'Results', 'location': 'paragraph 1', 'heading': True}
    assert blocks[1] == {'text': 'Claim1', 'location': 'paragraph 2', 'superscripts': [[5, 6]]}
    assert blocks[2] == {'text': 'Table claim [2]', 'location': 'table 1, row 1, cell 1, paragraph 1'}
    assert blocks[3]['text'] == 'Other cell'


def test_markdown_preserves_list_labels_and_masks_code_and_link_targets(tmp_path):
    path = tmp_path / 'paper.md'
    path.write_text('# References\n\n1. Smith, work.\n2. Jones, work.\n\n'
                    'A [visible](https://example.test/[99]) and `code [88]` [3].\n\n'
                    '```\nignored [77]\n```\n', encoding='utf-8')
    blocks = read_blocks(path)
    assert blocks[0]['heading'] is True
    assert blocks[1]['text'] == '1. Smith, work.'
    assert blocks[2]['text'] == '2. Jones, work.'
    assert blocks[2]['location'] == 'line 4'
    block = blocks[3]
    assert len(block['scan']) == len(block['text'])
    assert '[99]' not in block['scan'] and '[88]' not in block['scan']
    assert '[visible]' in block['scan'] and '[3]' in block['scan']
    assert all('ignored' not in block['text'] for block in blocks)


def test_tex_keeps_commands_and_masks_comments(tmp_path):
    path = tmp_path / 'paper.tex'
    path.write_text('\\section{Results} % \\cite{hidden}\n'
                    'Claim \\cite{source} and 10\\% growth. % \\cite{ignored}\n\n'
                    '\\bibitem{source} Author, title.\n', encoding='utf-8')
    blocks = read_blocks(path)
    assert blocks[0]['heading'] is True
    assert '\\cite{hidden}' in blocks[0]['text']
    assert '\\cite{hidden}' not in blocks[0]['scan']
    assert '\\cite{source}' in blocks[1]['scan']
    assert '10\\% growth' in blocks[1]['scan']
    assert '\\cite{ignored}' not in blocks[1]['scan']
    assert len(blocks[1]['scan']) == len(blocks[1]['text'])
    assert blocks[2]['location'] == 'line 4'
    assert blocks[2]['text'].startswith('\\bibitem{source}')


def test_unsupported_format(tmp_path):
    with pytest.raises(ValueError, match='Unsupported'):
        read_blocks(tmp_path / 'paper.html')
