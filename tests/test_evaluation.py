import json
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'evaluation'))
import evaluate as bench
from reliability import prior_failures, summarize
from verify import parser, run


def test_scoring_counts_missing_and_abstentions_without_inflating_f1():
    cases = [dict(id=str(i), verdict=v) for i, v in enumerate(
        ['SUPPORTED', 'CONTRADICTED', 'AMBIGUOUS', 'CONTRADICTED', 'UNSUPPORTED'])]
    predictions = [dict(id=str(i), verdict=v, reason='Test', quotes=[]) for i, v in enumerate(
        ['SUPPORTED', 'SUPPORTED', 'AMBIGUOUS', 'SKIPPED'])]
    result = bench.score(cases, bench.index_predictions(cases, predictions))
    assert result['false_supported_ids'] == ['1']
    assert result['false_supported_rate'] == 1 / 4
    assert result['supported_false_discovery_rate'] == 1 / 2
    assert result['per_class']['SUPPORTED']['f1'] == pytest.approx(2 / 3)
    assert result['per_class']['CONTRADICTED']['f1'] == 0
    assert result['macro_f1'] == pytest.approx((2 / 3 + 1) / 4)
    assert result['accounting_coverage'] == 4 / 5 and result['audit_coverage'] == 3 / 5
    assert result['silent_skips'] == 1 and result['skipped'] == 1
    assert result['abstention_rate'] == 1 / 3 and result['non_abstained_accuracy'] == .5
    assert result['confusion']['UNSUPPORTED']['MISSING'] == 1
    with pytest.raises(ValueError, match='Duplicate'):
        bench.index_predictions(cases, predictions * 2)
    with pytest.raises(ValueError, match='unknown'):
        bench.index_predictions(cases, [dict(predictions[0], id='foreign')])


def test_blind_export_contains_no_answer_fields(tmp_path):
    cases = bench.corpus()
    assert len(cases) == 120 and len(Counter(c['scenario'] for c in cases)) == 15
    assert set(c['verdict'] for c in cases) == set(bench.LABELS)
    directory = tmp_path / 'blind'
    bench.export(cases, directory)
    packets = [row for file in directory.glob('*.json') for row in json.loads(file.read_text())]
    assert {p['id'] for p in packets} == {c['id'] for c in cases}
    for p in packets:
        assert set(p) == {'id', 'statement', 'claim', 'sources'}
        assert all(set(s) == {'bibliography', 'document'} for s in p['sources'])


def test_quote_cannot_move_between_papers_or_paragraphs():
    case = next(c for c in bench.corpus() if c['id'] == 'C35')
    exact = dict(source=1, paragraph=2, quote=case['sources'][0]['evidence'])
    wrong = [dict(exact, source=2), dict(exact, paragraph=1), dict(exact, quote='invented')]
    result = bench.pipeline([case], {'C35': dict(verdict='SUPPORTED', quotes=wrong)})
    assert result['failures']['support_without_anchors'] == ['C35']
    assert result['accepted_quote_integrity'] is None
    result = bench.pipeline([case], {'C35': dict(verdict='SUPPORTED', quotes=[exact, *wrong])})
    assert result['accepted_quote_integrity'] == 1 and result['quote_acceptance'] == .25
    assert result['failures']['rejected_quotes'] == ['C35']


@pytest.mark.parametrize('key,trigger', [('B27', 'AUTHOR_ATTRIBUTION'), ('C30', 'CITATION_SCOPE'),
                                         ('C31', 'CITATION_SCOPE')])
def test_false_support_cannot_finalize_without_review(tmp_path, key, trigger):
    case = next(c for c in bench.corpus() if c['id'] == key)
    raw = next(p for p in bench.load(bench.HERE / 'predictions.json') if p['id'] == key)
    packet = bench.packet(case)
    source = tmp_path / 'paper.txt'
    source.write_text(packet['sources'][0]['document'])
    cli = parser()

    def cv(cmd, *args):
        return run(cli.parse_args([cmd, '--workdir', str(tmp_path), *map(str, args)]))

    cv('init', '--source', source, '--statement', packet['statement'], '--claim', case['claim'],
       '--location', 'line 1', '--reference', case['sources'][0]['doi'], '--citation', '[1]',
       '--identity', 'CONFIRMED', '--access', 'FULL_TEXT')
    reading = bench.load(bench.ROOT / 'examples/single-claim/assessment.json')
    reading.update(verdict=raw['verdict'], explanation=raw['reason'], limitations=None,
                   search_notes='Regression: simulate a mistaken confident reading.',
                   evidence=[dict(passage_id=q['paragraph'], quote=q['quote'], relation='supports')
                             for q in raw['quotes']])
    path = tmp_path / 'reading.json'
    path.write_text(json.dumps(reading))
    review = cv('submit', '--input', path)['review']
    assert trigger in review['reasons']
    with pytest.raises(ValueError, match='PENDING'):
        cv('report')


def test_escalation_is_not_scored_as_a_corrected_claim():
    cases = [dict(id='p', expected='MISATTRIBUTED'), dict(id='q', expected='SUPPORTED')]
    rows = [dict(id='p', proposed='SUPPORTED', verdict='AMBIGUOUS', review='HUMAN_REVIEW_REQUIRED', human_review=True),
            dict(id='q', proposed='SUPPORTED', verdict='SUPPORTED', review='NOT_REQUIRED', human_review=False)]
    result = summarize(cases, rows)
    assert result['metrics']['proposed']['false_supported_rate'] == 1
    assert result['metrics']['verdict']['false_supported_rate'] == 0
    assert result['metrics']['verdict']['accuracy'] == .5
    assert result['metrics']['verdict']['abstention_rate'] == .5
    with pytest.raises(ValueError, match='Missing'):
        summarize(cases, rows[:1])


def test_blind_rereads_escalate_prior_false_supports(tmp_path):
    results = prior_failures(parser(), tmp_path)
    assert {r['id'] for r in results} == {'B27', 'C30', 'C31'}
    assert all(r['proposed'] == 'SUPPORTED' and r['verdict'] == 'AMBIGUOUS' and r['human_review']
               for r in results)


def test_no_labels_or_evidence_does_not_imply_success():
    result = bench.score([dict(id='1', verdict='SUPPORTED')], {})
    assert result['false_supported_rate'] is None
    assert result['non_abstained_accuracy'] is None
    assert result['macro_f1'] == 0 and result['audit_coverage'] == 0
