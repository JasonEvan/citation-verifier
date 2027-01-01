import csv
import json
import sys
from pathlib import Path

import pytest
from docx import Document
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from verify import parser, run


@pytest.fixture
def cv(tmp_path):
    def invoke(command, *args, batch=None, directory='inventory'):
        if batch is not None:
            path = tmp_path / 'batch.json'
            path.write_text(json.dumps(batch))
            args += ('--input', path)
        return run(parser().parse_args([command, '--workdir', str(tmp_path / directory), *map(str, args)]))
    return invoke


def test_example_to_evidence_report(cv, tmp_path):
    demo = ROOT / 'examples/manuscript-audit'
    evidence = ROOT / 'examples/single-claim'
    cv('extract', '--manuscript', demo / 'manuscript.md')
    occurrence, = cv('inventory')['occurrences']
    assert occurrence['ambiguous'] and occurrence['citation'] == '[1]'
    with pytest.raises(ValueError, match='Incomplete'):
        cv('validate')
    insufficient = json.loads((demo / 'claims.json').read_text())
    del insufficient[0]['reason']
    with pytest.raises(ValueError, match='ambiguity'):
        cv('claims', batch=insufficient)
    cv('claims', '--input', demo / 'claims.json')
    summary = cv('validate')
    assert summary['atomic_claims'] == 2 and summary['cited_references'] == 1
    args = ('--inventory', tmp_path / 'inventory', '--claim-id', 'CLM-002', '--occurrence-id', 'CIT-001',
            '--source', evidence / 'source.txt', '--identity', 'CONFIRMED', '--access', 'FULL_TEXT')
    with pytest.raises(ValueError, match='No mapped'):
        cv('init-claim', *args, '--reference-id', 'REF-002', directory='pair')
    cv('init-claim', *args, '--reference-id', 'REF-001', directory='pair')
    cv('submit', '--input', evidence / 'assessment.json', directory='pair')
    cv('review-packet', '--output', tmp_path / 'second', directory='pair')
    cv('search', directory='second')
    cv('submit', '--input', evidence / 'second-reading.json', directory='second')
    cv('review', '--packet', tmp_path / 'second', '--mode', 'NON_ISOLATED', directory='pair')
    reports = cv('report', directory='pair')
    result = json.loads(Path(reports['json']).read_text())
    assert result['claim']['origin']['reference_id'] == 'REF-001'
    assert result['claim']['id'] == 'CLM-002' and result['claim']['location'] == 'line 3'
    assert result['claim']['statement'] == occurrence['statement']
    assert 'CLM-002' in Path(reports['md']).read_text()
    paths = cv('report')
    report = json.loads(Path(paths['json']).read_text(encoding='utf-8'))
    pending, audited = report['citation_matrix']
    assert pending['claim_id'] == 'CLM-001' and pending['status'] == 'NOT AUDITED'
    assert audited['claim_id'] == 'CLM-002' and audited['human_review']
    assert pending['sentence'] == audited['sentence'] == occurrence['statement']
    assert audited['evidence'] == result['anchors']
    with Path(paths['csv']).open(encoding='utf-8-sig', newline='') as f:
        first, second = csv.DictReader(f)
    assert first['Verdict'] == '' and second['Verdict'] == 'SUPPORTED'
    assert second['Status'] == 'VALID (HUMAN REVIEW)' and audited['evidence'][0]['quote'] in second['Evidence']
    md = Path(paths['md']).read_text(encoding='utf-8')
    assert 'VALID · HUMAN REVIEW REQUIRED' in md and md.index('## Citation Evidence Matrix') < md.index('## Claims')


@pytest.mark.parametrize('suffix', ['.docx', '.txt', '.pdf', '.md'])
def test_real_documents_separate_references(cv, tmp_path, suffix):
    path = tmp_path / ('paper' + suffix)
    lines = ['Results [1-2].', 'References', '[1] Smith, J. (2020). A.', '[2] Lee, X. (2021). B.']
    if suffix == '.docx':
        doc = Document()
        for line in lines:
            doc.add_paragraph(line)
        doc.save(path)
    elif suffix == '.pdf':
        doc = Canvas(str(path))
        for i, line in enumerate(lines):
            doc.drawString(40, 720 - i * 20, line)
        doc.save()
    else:
        path.write_text('\n'.join(lines))
    cv('extract', '--manuscript', path)
    data = cv('inventory')
    item, = data['occurrences']
    assert [t['candidates'] for t in item['targets']] == [['REF-001'], ['REF-002']]
    assert data['references'][1]['bibliography'] == lines[3]


def test_latex_group_and_repeat_incremental_accounting(cv, tmp_path):
    tex = tmp_path / 'article.tex'
    tex.write_text('Evidence \\citep{a,b}. % \\cite{x}\n\nEvidence \\cite{a}.')
    bib = tmp_path / 'article.bib'
    bib.write_text('@article{a,title={Paper A},journal={Journal A},year={2021}}\n'
                   '@article{b,title={Paper B},year={2022}}')
    cv('extract', '--manuscript', tex, '--bib', bib)
    assert 'Journal A' in cv('inventory', '--section', 'references')['references'][0]['bibliography']
    claim = dict(id='CLM-001', atomic='A finding.', reference_ids=['REF-001'])
    first = dict(occurrence_id='CIT-001', status='MAPPED', claims=[claim])
    with pytest.raises(ValueError, match='per cited target'):
        cv('claims', batch=[first])
    first['claims'].append(dict(id='CLM-002', atomic='A separate finding.', reference_ids=['REF-002']))
    second = dict(occurrence_id='CIT-002', status='MAPPED', claims=[dict(claim, atomic='Different.')])
    with pytest.raises(ValueError, match='inconsistent'):
        cv('claims', batch=[first, second])
    assert cv('status')['pending'] == ['CIT-001', 'CIT-002']
    assert cv('claims', batch=[first])['pending'] == ['CIT-002']
    second['claims'] = [claim]
    cv('claims', batch=[second])
    result = cv('validate')
    assert result['accounted'] and result['atomic_claims'] == result['claim_reference_pairs'] == 2
    assert cv('inventory', '--limit', '1', '--offset', '1')['occurrences'][0]['decision'] == second
    bib.write_text('Changed')
    with pytest.raises(ValueError, match='bib changed'):
        cv('validate')


def test_unresolved_and_skipped_are_visible(cv, tmp_path):
    text = tmp_path / 'unmapped.txt'
    text.write_text('See [7]. Eq. (2). Possibly (Smith, 2019). Out of scope [8].')
    cv('extract', '--manuscript', text)
    assert cv('status')['citation_occurrences'] == 0
    assert cv('report')['summary']['in_text_occurrences'] == 0
    decisions = [dict(occurrence_id=f'CIT-{i:03}', status=s, reason=reason) for i, (s, reason) in enumerate([
        ('UNRESOLVED', 'No references'), ('NOT_CITATION', 'Equation'),
        ('AMBIGUOUS', 'Unclear scope'), ('SKIPPED', 'Outside scope')], 1)]
    with pytest.raises(ValueError, match='reason'):
        cv('claims', batch=[{'occurrence_id': 'CIT-001', 'status': 'SKIPPED'}])
    cv('claims', batch=decisions)
    summary = cv('validate')
    assert summary['accounted'] and summary['unresolved'] == 3
    assert summary['citation_occurrences'] == 3 and summary['atomic_claims'] == 0
    text.write_text('Updated manuscript.')
    with pytest.raises(ValueError, match='manuscript changed'):
        cv('inventory')


def test_resolution_summary_keeps_details_for_paged_inspection(cv, tmp_path):
    path = tmp_path / 'refs.txt'
    path.write_text('A result [1].\nReferences\n[1] 10.5555/unknown')
    cv('extract', '--manuscript', path)
    result = cv('resolve', '--offline', '--summary-only')
    assert result['processed'] == 1 and result['issues']['FULL_TEXT_UNAVAILABLE'] == 1
    assert 'resolutions' not in result
    record = cv('inventory', '--section', 'references', '--limit', 1)['references'][0]['resolution']
    assert record['doi'] == '10.5555/unknown' and record['source'] is None


def test_shared_author_cannot_drop_second_year(cv, tmp_path):
    path = tmp_path / 'years.txt'
    path.write_text('A result (Lee, 2019, 2021).\nReferences\nLee, X. (2019). First.\nLee, X. (2021). Second.')
    cv('extract', '--manuscript', path)
    with pytest.raises(ValueError, match='per cited target'):
        cv('claims', batch=[dict(occurrence_id='CIT-001', status='MAPPED', reason='Both works by Lee',
                                claims=[dict(id='CLM-001', atomic='A result', reference_ids=['REF-001'])])])


def test_missed_candidate_requires_real_span(cv, tmp_path):
    path = tmp_path / 'unusual.txt'
    path.write_text('Claim {A}.\n\nReferences\n[1] Paper.')
    cv('extract', '--manuscript', path)
    with pytest.raises(ValueError, match='Incomplete'):
        cv('validate')
    args = ('--block', '1', '--start', '6', '--reference-id', 'REF-001')
    with pytest.raises(ValueError, match='exactly match'):
        cv('add-citation', *args, '--citation', '{B}')
    item = cv('add-citation', *args, '--citation', '{A}')
    assert item['ambiguous'] and cv('status')['pending'] == [item['id']]
    with pytest.raises(ValueError, match='Overlapping'):
        cv('add-citation', *args, '--citation', '{A}')
