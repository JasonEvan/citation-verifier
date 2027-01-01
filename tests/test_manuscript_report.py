import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from markdown_it import MarkdownIt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from manuscript_report import build, markdown


SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'schemas/manuscript-report.schema.json').read_text())


def fixtures():
    refs = [{'id': f'REF-{n:03}', 'bibliography': f'Paper {n}', 'identifier': None} for n in (1, 2)]
    occurrence = {'id': 'CIT-001', 'citation': '[1, 2]', 'statement': 'A claim [1, 2]',
                  'location': 'page 1', 'targets': [], 'ambiguous': False}
    decision = {'occurrence_id': occurrence['id'], 'status': 'MAPPED',
                'claims': [{'id': 'CLM-001', 'atomic': 'A claim', 'reference_ids': [r['id'] for r in refs]}]}
    return {'references': refs, 'occurrences': [occurrence], 'warnings': []}, {occurrence['id']: decision}


def pair(human=False, verdict='SUPPORTED'):
    return {'status': 'FINAL', 'reason': None, 'report': {
        'assessment': {'verdict': verdict, 'human_review': human, 'revision': None,
                       'explanation': 'Source supports claim', 'limitations': None},
        'review': {'status': 'NOT_REQUIRED'},
        'anchors': [{'quote': 'quoted evidence', 'relation': 'supports', 'pdf_page_index': 2,
                     'paragraph': 1, 'passage_id': 3, 'character_offset': 0}]}}


def test_multi_source_requires_synthesis_and_preserves_evidence():
    data, decisions = fixtures()
    pairs = {('CLM-001', ref['id']): pair() for ref in data['references']}
    report = build(data, decisions, {}, pairs, {})
    Draft202012Validator(SCHEMA).validate(report)
    assert report['summary']['coverage'] == 1
    assert report['summary']['conclusive_coverage'] == 0
    assert report['summary']['status'] == 'INCOMPLETE'
    assert report['claims'][0]['references'][0]['report']['anchors'][0]['quote'] == 'quoted evidence'
    synthesis = {'verdict': 'SUPPORTED', 'human_review': False,
                 'synthesis': {'explanation': 'Together they support it', 'limitations': None,
                               'revision': None, 'contributions': []}}
    report = build(data, decisions, {}, pairs, {'CLM-001': synthesis})
    Draft202012Validator(SCHEMA).validate(report)
    assert report['summary']['status'] == 'COMPLETE'
    assert report['summary']['verdict_distribution'] == {'SUPPORTED': 1}
    text = markdown(report)
    assert 'Together they support it' in text and 'quoted evidence' in text and 'page 1' in text


def test_pair_specific_matrix_keeps_all_evidence_and_no_provisional_material():
    data, decisions = fixtures()
    support, contradiction = pair(), pair(verdict='CONTRADICTED')
    anchors = contradiction['report']['anchors']
    anchors[0].update(quote='Mean time: 28 s', table='Table 2', relation='contradicts')
    anchors.append(dict(anchors[0], passage_id=4, quote='Run times', relation='context',
                        table=None, figure='Fig. 1', visual={'note': 'Bar above 20 s', 'image_sha256': 'a' * 64}))
    pairs = {('CLM-001', 'REF-001'): support, ('CLM-001', 'REF-002'): contradiction}
    report = build(data, decisions, {}, pairs, {})
    assert report['claims'][0]['verdict'] is None
    first, second = report['citation_matrix']
    assert first['status'] == 'VALID' and first['verdict'] == 'SUPPORTED'
    assert second['status'] == 'INVALID' and second['verdict'] == 'CONTRADICTED'
    assert second['evidence'] == anchors and first['evidence'] != anchors
    table = markdown(report).split('## Citation Evidence Matrix')[1].split('## Claims')[0]
    assert 'contradicts: “Mean time: 28 s”' in table and 'PDF index 2' in table
    assert 'Table 2' in table and 'Fig. 1' in table and 'Visual interpretation (not a quotation)' in table
    contradiction['status'] = 'REVIEW'
    row = build(data, decisions, {}, pairs, {})['citation_matrix'][1]
    assert not row['evidence'] and row['verdict'] is None and row['status'] == 'NOT AUDITED'


def test_matrix_accounts_for_missing_and_unmapped_candidates():
    data, decisions = fixtures()
    decisions['CIT-001']['claims'][0]['reference_ids'] = ['REF-001']
    for i, status in enumerate(('AMBIGUOUS', 'UNRESOLVED', 'SKIPPED', 'NOT_CITATION', 'PENDING'), 2):
        oid = f'CIT-{i:03}'
        data['occurrences'].append(dict(data['occurrences'][0], id=oid, location=f'line {i}'))
        if status != 'PENDING':
            decisions[oid] = dict(occurrence_id=oid, status=status, reason='Check source')
    pairs = {('CLM-001', 'REF-001'): dict(status='BLOCKED', reason='FULL_TEXT_UNAVAILABLE')}
    rows = build(data, decisions, {}, pairs, {})['citation_matrix']
    assert [r['processing'] for r in rows] == ['BLOCKED', 'AMBIGUOUS', 'UNRESOLVED', 'SKIPPED', 'PENDING']
    assert [r['number'] for r in rows] == list(range(1, 6))
    assert rows[0]['status'] == 'UNVERIFIABLE' and rows[0]['explanation'] == 'FULL_TEXT_UNAVAILABLE'
    assert rows[1]['status'] == 'AMBIGUOUS' and rows[1]['human_review']
    assert all(not r['evidence'] and r['verdict'] is None for r in rows)


def test_matrix_escapes_untrusted_content_without_changing_json():
    data, decisions = fixtures()
    hostile = '<script>bad()</script> | `x`\\\n# attack ![link](https://example.com)'
    data['references'][0]['bibliography'] = hostile
    report = build(data, decisions, {}, {}, {})
    assert report['citation_matrix'][0]['bibliography'] == hostile
    table = markdown(report).split('## Citation Evidence Matrix')[1].split('## Claims')[0]
    rendered = MarkdownIt().enable('table').render(table)
    assert rendered.count('</td>') == 16 and '&lt;script&gt;' in rendered
    assert not any(tag in rendered for tag in ('<script>', '<h1>', '<img ', '<code>'))


def test_pending_skipped_and_human_review_prevent_complete():
    data, decisions = fixtures()
    decisions['CIT-001']['claims'][0]['reference_ids'] = ['REF-001']
    data['occurrences'].append(dict(data['occurrences'][0], id='CIT-002', citation='[?]'))
    report = build(data, decisions, {}, {('CLM-001', 'REF-001'): pair(human=True)}, {})
    assert report['summary']['status'] == 'INCOMPLETE'
    assert report['summary']['unresolved_occurrences'] == 1
    assert report['summary']['human_review_claims'] == 1
    decisions['CIT-002'] = {'occurrence_id': 'CIT-002', 'status': 'SKIPPED', 'reason': 'Cannot determine'}
    report = build(data, decisions, {}, {}, {})
    Draft202012Validator(SCHEMA).validate(report)
    assert report['summary']['skipped_occurrences'] == 1
    assert report['summary']['coverage'] == 0
    assert 'Cannot determine' in markdown(report)


def test_resolution_issues_and_safe_markdown():
    data, decisions = fixtures()
    data['references'][0]['bibliography'] = '<script>alert(1)</script>\n# injected heading'
    resolutions = {'REF-001': {'status': 'CONFLICT', 'source': None, 'issues': ['DOI_MISMATCH']}}
    report = build(data, decisions, resolutions, {}, {})
    assert report['summary']['invalid_or_inconsistent_references'] == 1
    assert report['summary']['inaccessible_references'] == 1
    assert '\n    # injected heading' in markdown(report)
    assert '\n    <script>' in markdown(report)
    Draft202012Validator(SCHEMA).validate(report)
