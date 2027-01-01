import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from semantics import evaluate


@pytest.fixture
def assessment():
    return dict(verdict='SUPPORTED', evidence=[dict(passage_id=1, quote='Accuracy rose from 70% to 82% in 120 images.', relation='supports')],
                explanation='Consistent.', limitations=None, revision=None, human_review=False,
                search_notes='Checked.', checks=dict(scope='EXACT', causality='NOT_CLAIMED',
                attribution='PRIMARY', counterevidence='NONE_FOUND', high_risk=False))


@pytest.fixture
def source():
    return dict(identity='CONFIRMED', access='FULL_TEXT')


def evaluate_text(text, assessment, source):
    return evaluate(dict(atomic=text), assessment, source)


def test_normalized_quantities_trigger_review(assessment, source):
    assessment['evidence'][0]['quote'] = 'Accuracy rose from 70.0 percent to 82% in 120 images.'
    assert evaluate_text('Accuracy rose from 70% to 82.00 percent in 120 images.', assessment, source) == ['QUANTITATIVE_CLAIM']


@pytest.mark.parametrize('change', [dict(scope='PARTIAL'), dict(scope='NARROWER'), dict(scope='UNCLEAR'),
                                  dict(attribution='SECONDARY_AS_PRIMARY'), dict(attribution='UNCLEAR'),
                                  dict(counterevidence='UNRESOLVED'), dict(counterevidence='NOT_CHECKED')])
def test_inconsistent_supported_checks_are_rejected(assessment, source, change):
    assessment['checks'].update(change)
    with pytest.raises(ValueError):
        evaluate_text('Accuracy rose from 70% to 82% in 120 images.', assessment, source)


@pytest.mark.parametrize('claim', ['The treatment caused improvement.', 'The treatment increased accuracy.'])
def test_association_cannot_be_presented_as_causal(assessment, source, claim):
    assessment['checks']['causality'] = 'ASSOCIATION_ONLY'
    assessment['evidence'][0]['quote'] = 'The treatment was associated with improvement.'
    with pytest.raises(ValueError):
        evaluate_text(claim, assessment, source)


@pytest.mark.parametrize('claim,quote', [
    ('The value was -5%.', 'The value was 5%.'),
    ('The effect had p < 0.05.', 'Reported p > 0.05.'),
    ('The test yielded p ≤ 0.01.', 'The test yielded p < 0.01.'),
    ('The value was 5%.', 'The value was 5 percentage points.'),
    ('The change was 5 percentage points.', 'The change was 5%.'),
    ('The value was 0.05.', 'The value was 5%.'),
    ('The count was 101.', 'The count was 100.'),
    ('The sample had 2000 patients.', 'The sample had 2100 patients.'),
    ('It rose from 70% to 82%.', 'It fell from 82% to 70%.'),
    ('10 out of 100 responded.', '100 out of 10 responded.'),
    ('A relative increase of 10%.', 'An increase of 10%.'),
    ('The result was significant.', 'The result was not significant.'),
    ('The result was not statistically significant.', 'The result was statistically significant.'),
])
def test_supported_numeric_and_significance_discrepancies(claim, quote, assessment, source):
    assessment['evidence'][0]['quote'] = quote
    with pytest.raises(ValueError):
        evaluate_text(claim, assessment, source)


def test_year_and_model_labels_do_not_become_quantities(assessment, source):
    assessment['evidence'][0]['quote'] = 'The model performed well.'
    assert evaluate_text('In 2020, model 3 performed well.', assessment, source) == []


@pytest.mark.parametrize('revision', ['Accuracy was 90%.', 'Treatment caused improvement.', '10 out of 120 images improved.'])
def test_revision_cannot_add_unsubstantiated_content(revision, assessment, source):
    assessment['revision'] = revision
    with pytest.raises(ValueError):
        evaluate_text('Accuracy rose from 70% to 82% in 120 images.', assessment, source)


def test_revision_may_use_anchored_values(assessment, source):
    assessment['revision'] = 'Accuracy was 82% in 120 images.'
    assert 'QUANTITATIVE_CLAIM' in evaluate_text('Accuracy rose from 70% to 82% in 120 images.', assessment, source)


@pytest.mark.parametrize('verdict', ['UNSUPPORTED', 'CONTRADICTED', 'AMBIGUOUS', 'MISATTRIBUTED'])
def test_adverse_verdicts_require_review(verdict, assessment, source):
    assessment['verdict'] = verdict
    assert 'ADVERSE_OR_AMBIGUOUS_VERDICT' in evaluate_text('The model performed well.', assessment, source)


def test_combined_risk_reasons(assessment, source):
    assessment['verdict'] = 'AMBIGUOUS'
    assessment['human_review'] = True
    assessment['checks'].update(high_risk=True, scope='UNCLEAR', causality='CAUSAL_DESIGN',
                                attribution='SECONDARY_AS_PRIMARY', counterevidence='UNRESOLVED')
    source['resolution'] = dict(notices=[{'type': 'correction'}], notice_status='FOUND')
    reasons = evaluate_text('Treatment caused improvement in 10 patients.', assessment, source)
    assert set(reasons) == {'QUANTITATIVE_CLAIM', 'CAUSAL_CLAIM', 'HIGH_RISK',
                            'ADVERSE_OR_AMBIGUOUS_VERDICT', 'CONFLICT_OR_UNCHECKED_COUNTEREVIDENCE',
                            'UNCLEAR_CHECK', 'SECONDARY_AS_PRIMARY', 'HUMAN_REVIEW_REQUESTED', 'SOURCE_NOTICE'}


def test_unavailable_notices_and_contradicting_evidence_require_review(assessment, source):
    assessment['verdict'] = 'PARTIALLY_SUPPORTED'
    assessment['evidence'].append(dict(passage_id=2, quote='No improvement.', relation='contradicts'))
    source['resolution'] = dict(notices=[], notice_status='UNAVAILABLE')
    assert set(evaluate_text('The model improved.', assessment, source)) == {
        'CONFLICT_OR_UNCHECKED_COUNTEREVIDENCE', 'NOTICE_CHECK_INCOMPLETE'}


def test_supported_reading_requires_review_for_competing_referents_and_credit(assessment, source):
    assessment['evidence'][0]['quote'] = 'The classifier was faster.'
    claim = dict(atomic='The new model was faster.',
                 statement='The classifier and simulator changed; the new model was faster [1].')
    assert 'CITATION_SCOPE' in evaluate(claim, assessment, source)
    assert 'CITATION_SCOPE' in evaluate_text('It ran faster.', assessment, source)
    assessment['evidence'][0]['quote'] = 'Vega and Lin measured the decline.'
    assert 'AUTHOR_ATTRIBUTION' in evaluate_text('The cited authors measured the decline.', assessment, source)


def test_unverifiable_with_no_access_can_escalate_without_second_review(assessment, source):
    assessment.update(verdict='UNVERIFIABLE', evidence=[])
    assessment['checks']['counterevidence'] = 'NOT_CHECKED'
    source['access'] = 'EXTRACTION_FAILED'
    assert evaluate_text('The model performed well.', assessment, source) == []
