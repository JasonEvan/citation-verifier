import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import collective


@pytest.fixture
def example():
    occurrences = [dict(id=f'CIT-00{i}', statement=f'Finding [{i}]', citation=f'[{i}]',
                        location=f'line {i}', ambiguous=False,
                        targets=[dict(candidates=[f'REF-00{i}'])]) for i in (1, 2)]
    refs = [dict(id=f'REF-00{i}', bibliography=f'Paper {i}', identifier=None) for i in (1, 2)]
    data = dict(occurrences=occurrences, references=refs,
                inputs={'manuscript': {'sha256': 'a' * 64}})
    decisions = {o['id']: dict(status='MAPPED', claims=[dict(id='CLM-001', atomic='Finding',
                  reference_ids=[r['id']])]) for o, r in zip(occurrences, refs)}
    reports = [dict(claim=dict(id='CLM-001', atomic='Finding', statement=o['statement'],
                               citation=o['citation'], location=o['location'],
                               origin=dict(manuscript_sha256='a' * 64, occurrence_id=o['id'],
                                           reference_id=r['id'])),
                    reference=dict(bibliography=r['bibliography'], identifier=None, sha256='b' * 64),
                    assessment=dict(verdict='SUPPORTED', human_review=False,
                                    evidence=[dict(relation='supports', quote='Finding')]),
                    anchors=[dict(quote='Finding')], review=dict(status='NOT_REQUIRED', reasons=[]))
               for o, r in zip(occurrences, refs)]
    submission = dict(verdict='SUPPORTED', explanation='Both support the finding.', limitations=None,
                      revision=None, human_review=False,
                      contributions=[dict(reference_id=r['id'], explanation='Direct support') for r in refs])
    return data, decisions, reports, submission


def combine(example, resolutions=None):
    data, decisions, reports, submission = example
    return collective.combine(data, decisions, 'CLM-001', reports, submission, resolutions or {})


def test_preserves_evidence_and_safe_markdown(example):
    example[2][0]['anchors'][0]['quote'] = '</code><script>alert(1)</script>\n```'
    result = combine(example)
    assert result['verdict'] == 'SUPPORTED' and not result['human_review']
    assert result['reports'] == example[2]
    md = collective.markdown(result)
    assert '## REF-001 — SUPPORTED' in md and 'Both support the finding.' in md
    assert '\n    </code><script>alert(1)</script>\n    ```' in md


@pytest.mark.parametrize('change', ['missing', 'duplicate', 'foreign', 'hash', 'occurrence', 'atomic', 'bibliography', 'contribution'])
def test_rejects_incomplete_or_stale(example, change):
    data, decisions, reports, submission = example
    if change == 'missing': reports.pop()
    elif change == 'duplicate': reports.append(copy.deepcopy(reports[0]))
    elif change == 'foreign': reports[0]['claim']['origin']['reference_id'] = 'REF-999'
    elif change == 'hash': reports[0]['claim']['origin']['manuscript_sha256'] = 'c' * 64
    elif change == 'occurrence': reports[0]['claim']['origin']['occurrence_id'] = 'CIT-002'
    elif change == 'atomic': reports[0]['claim']['atomic'] = 'Other'
    elif change == 'bibliography': reports[0]['reference']['bibliography'] = 'Other'
    else: submission['contributions'][1]['reference_id'] = 'REF-001'
    with pytest.raises(ValueError):
        combine(example)


def test_repeated_occurrences_need_only_one_report_per_reference(example):
    data, decisions, reports, _ = example
    occurrence = copy.deepcopy(data['occurrences'][0])
    occurrence.update(id='CIT-003', statement='Another occurrence [1]', location='line 3')
    data['occurrences'].append(occurrence)
    decisions['CIT-003'] = copy.deepcopy(decisions['CIT-001'])
    reports[0]['claim'].update(statement=occurrence['statement'], location=occurrence['location'])
    reports[0]['claim']['origin']['occurrence_id'] = 'CIT-003'
    assert combine(example)['verdict'] == 'SUPPORTED'
    reports.append(copy.deepcopy(reports[0]))
    with pytest.raises(ValueError, match='Duplicate'):
        combine(example)


def test_current_resolution_required(example):
    resolution = dict(reference_id='REF-001', doi=None, source=dict(sha256='b' * 64))
    with pytest.raises(ValueError, match='resolution'):
        combine(example, {'REF-001': resolution})
    example[2][0]['reference']['resolution'] = copy.deepcopy(resolution)
    assert combine(example, {'REF-001': resolution})['verdict'] == 'SUPPORTED'
    resolution['source']['sha256'] = 'c' * 64
    with pytest.raises(ValueError, match='resolution'):
        combine(example, {'REF-001': resolution})


def test_disagreement_requires_escalation_and_blocks_support(example):
    example[2][1]['assessment']['verdict'] = 'CONTRADICTED'
    example[2][1]['assessment']['evidence'][0]['relation'] = 'contradicts'
    with pytest.raises(ValueError, match='human review'):
        combine(example)
    example[3]['human_review'] = True
    with pytest.raises(ValueError, match='SUPPORTED'):
        combine(example)
    example[3]['verdict'] = 'AMBIGUOUS'
    result = combine(example)
    assert result['disagreement'] and result['source_verdicts']['REF-002'] == 'CONTRADICTED'
    assert result['human_review']


def test_partial_sources_alone_cannot_prove_full_support(example):
    for report in example[2]:
        report['assessment']['verdict'] = 'PARTIALLY_SUPPORTED'
    with pytest.raises(ValueError, match='direct support'):
        combine(example)
    example[3]['verdict'] = 'PARTIALLY_SUPPORTED'
    assert combine(example)['verdict'] == 'PARTIALLY_SUPPORTED'


def test_human_review_source_cannot_be_suppressed(example):
    example[2][0]['assessment']['human_review'] = True
    with pytest.raises(ValueError, match='human review'):
        combine(example)
    example[3].update(verdict='UNVERIFIABLE', human_review=True)
    assert combine(example)['human_review']
