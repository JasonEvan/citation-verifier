import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/single-claim'
sys.path.insert(0, str(ROOT / 'scripts'))
from verify import parser, run


@pytest.fixture
def cv(tmp_path):
    def invoke(command, *args, folder='primary', data=None):
        if data is not None:
            path = tmp_path / 'submission.json'
            path.write_text(json.dumps(data))
            args += ('--input', path)
        return run(parser().parse_args([command, '--workdir', str(tmp_path / folder), *map(str, args)]))
    return invoke


@pytest.fixture
def reading(cv):
    cv('init', '--source', EXAMPLE / 'source.txt', '--claim', 'Accuracy rose from 70% to 82%.',
       '--statement', 'Accuracy rose from 70% to 82% [1].', '--citation', '[1]', '--location', 'Results',
       '--reference', 'A. Example (2025). Classroom accuracy pilot.', '--identity', 'CONFIRMED', '--access', 'FULL_TEXT')
    return json.loads((EXAMPLE / 'assessment.json').read_text())


def test_packet_is_blind_and_review_cannot_be_self_certified(cv, reading, tmp_path):
    with pytest.raises(ValueError, match='review'):
        cv('submit', data=dict(reading, review='INDEPENDENT'))
    cv('search', '--query', 'private-query')
    pending = cv('submit', data=dict(reading, explanation='private-rationale'))
    assert pending['review']['status'] == 'PENDING'
    with pytest.raises(ValueError, match='PENDING'):
        cv('report')
    packet = tmp_path / 'blind'
    cv('review-packet', '--output', packet)
    assert cv('status', folder='blind')['assessment'] is None
    assert cv('history', folder='blind') == []
    assert b'private-rationale' not in (packet / 'audit.sqlite3').read_bytes()
    with pytest.raises(ValueError, match='inspect'):
        cv('submit', folder='blind', data=reading)
    cv('search', '--passage-id', '1', folder='blind')
    with pytest.raises(ValueError, match='inspect'):
        cv('submit', folder='blind', data=reading)
    cv('search', '--query', 'accuracy', folder='blind')
    cv('submit', folder='blind', data=reading)
    with pytest.raises(ValueError, match='REVIEW_SUBMITTED'):
        cv('report', folder='blind')
    with pytest.raises(ValueError, match='does not belong'):
        cv('review', '--packet', tmp_path / 'primary', '--mode', 'INDEPENDENT')
    info = cv('review', '--packet', packet, '--mode', 'ISOLATED')['review']
    assert info['status'] == 'AGREED' and info['mode'] == 'ISOLATED'
    with pytest.raises(ValueError, match='outstanding'):
        cv('review', '--packet', packet, '--mode', 'INDEPENDENT')
    assert cv('validate')['verdict'] == 'SUPPORTED'


@pytest.mark.parametrize('choice,expected', [('human', 'AMBIGUOUS'), ('first', 'SUPPORTED'), ('second', 'PARTIALLY_SUPPORTED')])
def test_disagreement_requires_explicit_reconciliation(cv, reading, tmp_path, choice, expected):
    cv('submit', data=reading)
    cv('review-packet', '--output', tmp_path / 'blind')
    cv('search', folder='blind')
    reading['checks']['scope'] = 'PARTIAL'
    reading.update(verdict='PARTIALLY_SUPPORTED', explanation='The scope needs qualification.')
    cv('submit', folder='blind', data=reading)
    status = cv('review', '--packet', tmp_path / 'blind', '--mode', 'INDEPENDENT')
    assert status['review']['status'] == 'DISAGREEMENT'
    with pytest.raises(ValueError, match='DISAGREEMENT'):
        cv('validate')
    with pytest.raises(ValueError, match='Explain'):
        cv('reconcile', '--choice', choice, '--reason', ' ')
    cv('reconcile', '--choice', choice, '--reason', 'Rechecked the sample boundary in Methods.')
    output = cv('report')
    report = json.loads(Path(output['json']).read_text())
    assert report['assessment']['verdict'] == expected and report['assessment']['human_review']
    assert cv('status')['assessment'] == report['assessment']
    assert report['review']['primary']['verdict'] == 'SUPPORTED'
    assert report['review']['secondary']['verdict'] == 'PARTIALLY_SUPPORTED'
    assert 'Rechecked the sample boundary' in Path(output['md']).read_text()
    if choice == 'human':
        assert report['anchors'] == [] and report['review']['primary_anchors']
    with pytest.raises(ValueError, match='Reconcile'):
        cv('reconcile', '--choice', 'first', '--reason', 'Attempt to override')


def test_unsupported_requires_broad_search_and_escalates(cv, reading):
    reading.update(verdict='UNSUPPORTED', evidence=[], explanation='No direct evidence.')
    cv('search', '--contradictions')
    with pytest.raises(ValueError, match='coverage'):
        cv('submit', data=reading)
    cv('search')
    cv('submit', data=reading)
    cv('reconcile', '--choice', 'human', '--reason', 'No second reviewer available.')
    report = json.loads(Path(cv('report')['json']).read_text())
    assert report['assessment']['verdict'] == 'UNVERIFIABLE'
    assert report['assessment']['human_review'] and report['review']['primary']['verdict'] == 'UNSUPPORTED'


@pytest.mark.parametrize('verdict,relation,scope,attribution', [
    ('CONTRADICTED', 'contradicts', 'EXACT', 'PRIMARY'),
    ('MISATTRIBUTED', 'context', 'EXACT', 'SECONDARY_AS_PRIMARY'),
    ('OVERGENERALIZED', 'supports', 'NARROWER', 'PRIMARY'),
    ('AMBIGUOUS', 'context', 'UNCLEAR', 'UNCLEAR'),
])
def test_second_reading_for_adverse_verdicts(cv, reading, tmp_path, verdict, relation, scope, attribution):
    reading.update(verdict=verdict, human_review=verdict == 'AMBIGUOUS')
    reading['evidence'][0]['relation'] = relation
    reading['checks'].update(scope=scope, attribution=attribution)
    cv('submit', data=reading)
    cv('review-packet', '--output', tmp_path / 'second')
    cv('search', folder='second')
    cv('submit', data=reading, folder='second')
    cv('review', '--packet', tmp_path / 'second', '--mode', 'NON_ISOLATED')
    report = json.loads(Path(cv('report')['json']).read_text())
    assert report['assessment']['verdict'] == verdict and report['assessment']['human_review']


def test_collective_rechecks_every_source(cv, tmp_path):
    manuscript = tmp_path / 'study.txt'
    manuscript.write_text('Birds nested locally [1,2].\nReferences\n[1] First study.\n[2] Second study.')
    cv('extract', '--manuscript', manuscript)
    ids = ['REF-001', 'REF-002']
    cv('claims', data=[dict(occurrence_id='CIT-001', status='MAPPED',
                           claims=[dict(id='CLM-001', atomic='Birds nested locally.', reference_ids=ids)])])
    reading = json.loads((EXAMPLE / 'assessment.json').read_text())
    reading.update(explanation='Observed locally.', limitations=None,
                   evidence=[dict(passage_id=1, quote='Birds nested locally.', relation='supports')])
    for ref in ids:
        source = tmp_path / (ref + '.txt')
        source.write_text(f'{ref}: Birds nested locally.')
        cv('init-claim', '--inventory', tmp_path / 'primary', '--occurrence-id', 'CIT-001',
           '--reference-id', ref, '--claim-id', 'CLM-001', '--source', source,
           '--access', 'FULL_TEXT', '--identity', 'CONFIRMED', folder=ref)
        cv('submit', data=reading, folder=ref)
    submission = dict(verdict='SUPPORTED', explanation='Both observed local nesting.', limitations=None,
                      revision=None, human_review=False,
                      contributions=[dict(reference_id=ref, explanation='Local nesting observed.') for ref in ids])
    args = ('--claim-id', 'CLM-001', '--pair', tmp_path / ids[0])
    with pytest.raises(ValueError, match='every distinct'):
        cv('collective', *args, data=submission)
    args += ('--pair', tmp_path / ids[1])
    assert cv('next')['items'][0]['action'] == 'SYNTHESIZE'
    assert cv('report')['summary']['status'] == 'INCOMPLETE'
    paths = cv('collective', *args, data=submission)
    assert json.loads(Path(paths['json']).read_text())['source_verdicts'] == dict.fromkeys(ids, 'SUPPORTED')
    assert 'Local nesting observed' in Path(paths['md']).read_text()
    assert cv('report')['summary']['status'] == 'COMPLETE'
    source.write_text('Replaced after submission')
    assert cv('report')['summary']['verdict_distribution'] == {}
    with pytest.raises(ValueError, match='Source changed'):
        cv('collective', *args, data=submission)
