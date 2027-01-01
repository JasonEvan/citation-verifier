import hashlib
import json
import os
import sys
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'tests/evaluation'
sys.path.insert(0, str(ROOT / 'scripts'))
from verify import parser, run


@pytest.fixture
def cv(tmp_path):
    def invoke(command, *options, source=None, evidence=None):
        if command == 'init':
            options += ('--source', str(source or DATA / 'retrieval.txt'), '--reference', 'Synthetic study',
                        '--statement', 'A claim [1].', '--location', 'line 1', '--citation', '[1]',
                        '--claim', 'A claim.', '--identity', 'CONFIRMED', '--access', 'FULL_TEXT')
        if evidence:
            submission = json.loads((ROOT / 'examples/single-claim/assessment.json').read_text())
            submission['evidence'] = [evidence]
            path = tmp_path / 'decision.json'
            path.write_text(json.dumps(submission))
            options += ('--input', str(path))
        return run(parser().parse_args([command, '--workdir', str(tmp_path / 'audit'), *options]))
    return invoke


def test_recall_at_ten(cv):
    cv('init')
    cases = json.loads((DATA / 'retrieval.json').read_text())
    source = (DATA / 'retrieval.txt').read_text()
    recalls = []
    for case in cases:
        hits = cv('search', '--limit', '10', *case['args'])
        assert len(hits) <= 10
        assert all(source.count(excerpt) == 1 for excerpt in case['gold'])
        matched = sum(any(excerpt in h['text'] for h in hits) for excerpt in case['gold'])
        recalls.append(matched / len(case['gold']))
        assert matched, case['args']
    recall = sum(recalls) / len(recalls)
    print(f'Synthetic macro Recall@10: {recall:.2%} ({len(cases)} queries)')
    assert recall >= 0.90


def test_rank_history_no_hits_and_contradiction_search(cv):
    cv('init')
    ranked = cv('search', '--query', 'median wait')
    assert len(ranked) >= 3
    assert ranked[0]['bm25'] < ranked[-1]['bm25']
    hit, = cv('search', '--query', 'median wait', '--phrase', '--contradictions', '--section', 'RESULTS',
              '--context', '1')
    assert 'no improvement' in hit['text']
    assert '14 to 11' in hit['context'][0]['text']
    assert hit['context'][1]['table'] == 'Table 2'
    assert cv('search', '--query', 'unknownterm') == []
    latest, prior = cv('history', '--limit', '2')
    assert latest['params']['query'] == 'unknownterm' and latest['hits'] == []
    assert prior['params']['contradictions']
    assert prior['hits'][0]['context'] == [r['passage_id'] for r in hit['context']]
    assert cv('history', '--offset', '2')[0]['params']['query'] == 'median wait'
    assert cv('search', '--passage-id', str(hit['passage_id']))[0]['text'] == hit['text']


@pytest.mark.parametrize('number,expected', [('1200', 'commuters'), ('2.50%', 'above baseline'),
                                             ('-2.5%', 'Central'), ('0.52', 'rainfall')])
def test_numeric_boundaries(cv, number, expected):
    cv('init')
    hit, = cv('search', '--number=' + number)
    assert expected in hit['text']
    assert not cv('search', '--number', '2.5')
    assert not cv('search', '--number', '200')


def test_table_anchor_in_both_reports(cv):
    cv('init')
    hit, = cv('search', '--table', 'Table 2', '--number=-2.5%')
    cv('submit', evidence=dict(passage_id=hit['passage_id'], quote='Central  −2.50%  480', relation='supports'))
    paths = cv('report')
    anchor, = json.loads(Path(paths['json']).read_text())['anchors']
    assert anchor['table'] == 'Table 2' and anchor['section'] == '3. Results'
    assert anchor['figure'] is None and not anchor['ocr']
    md = Path(paths['md']).read_text()
    assert 'Table 2' in md and '3. Results' in md


@pytest.mark.parametrize('quote', ['', ' ', '\n'])
def test_blank_quote_cannot_anchor_evidence(quote):
    import sqlite3
    from evidence import anchor, prepare

    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('CREATE VIRTUAL TABLE passages USING fts5(text, pdf_page_index UNINDEXED, paragraph UNINDEXED)')
    prepare(db)
    db.execute('INSERT INTO passages VALUES (?, ?, ?)', ('Result: 11 minutes.\n', 0, 1))
    with pytest.raises(ValueError, match='Exact quote not found'):
        anchor(db, {'passage_id': 1, 'quote': quote, 'relation': 'supports'})


def test_invalid_filters_do_not_log_searches(cv):
    cv('init')
    for arg in ['--context=11', '--number=nan', '--number=5.2.3', '--page-index=-1', '--phrase']:
        with pytest.raises(ValueError):
            cv('search', arg)
    assert cv('history') == []


def test_ocr_unavailable_abstains(cv, tmp_path, monkeypatch):
    path = tmp_path / 'scan.pdf'
    pdf = Canvas(str(path))
    pdf.showPage()
    pdf.save()
    monkeypatch.setitem(sys.modules, 'tesserocr', None)
    source = cv('init', '--ocr', 'auto', source=path)['reference']
    assert source['access'] == 'EXTRACTION_FAILED'
    assert source['empty_pages'] == [0] and 'tesserocr' in source['ocr']['warnings'][0]


def test_scanned_page_requires_correct_visual_record(cv, tmp_path):
    pytest.importorskip('pypdfium2')
    pytest.importorskip('tesserocr')
    prefix = os.environ.get('TESSDATA_PREFIX') or str(Path(sys.prefix) / 'tessdata')
    if not (Path(prefix) / 'eng.traineddata').is_file():
        pytest.skip('English OCR model unavailable')
    from page_images import render
    native = tmp_path / 'native.pdf'
    doc = Canvas(str(native), pagesize=(420, 180))
    doc.setFont('Helvetica', 26)
    doc.drawString(25, 90, 'Median wait fell to 11 minutes.')
    doc.save()
    png = tmp_path / 'scan.png'
    png.write_bytes(render(native, 0, 150))
    path = tmp_path / 'mixed.pdf'
    doc = Canvas(str(path), pagesize=(420, 180))
    doc.drawString(25, 90, 'Results')
    doc.showPage()
    doc.drawImage(str(png), 0, 0, width=420, height=180)
    doc.save()
    source = cv('init', '--ocr', 'auto', source=path)['reference']
    assert source['ocr']['pages'] == [1] and source['access'] == 'FULL_TEXT'
    hit, = cv('search', '--page-index', '1', '--number', '11', '--context', '1')
    assert hit['ocr'] and hit['section'] == 'Results'
    assert hit['context'][0]['pdf_page_index'] == 0
    evidence = dict(passage_id=hit['passage_id'], quote='11 minutes', relation='supports')
    with pytest.raises(ValueError, match='visual verification'):
        cv('submit', evidence=evidence)
    wrong = cv('render', '--page-index', '0')
    evidence['visual'] = dict(image_sha256=wrong['image_sha256'], note='Checked the unit and value.')
    with pytest.raises(ValueError, match='this page'):
        cv('submit', evidence=evidence)
    correct = cv('render', '--page-index', '1')
    assert hashlib.sha256(Path(correct['path']).read_bytes()).hexdigest() == correct['image_sha256']
    evidence['visual']['image_sha256'] = correct['image_sha256']
    cv('submit', evidence=evidence)
    anchor, = json.loads(Path(cv('report')['json']).read_text())['anchors']
    assert anchor['ocr'] and anchor['visual'] == evidence['visual']
