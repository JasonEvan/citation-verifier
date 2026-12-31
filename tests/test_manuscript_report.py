import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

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
        'anchors': [{'quote': 'quoted evidence', 'page': 3}]}}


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
