import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import schedule
from verify import parser, run


@pytest.fixture
def cv(tmp_path):
    def invoke(command, *options, folder=None, data=None):
        if data is not None:
            path = tmp_path / 'submission.json'
            path.write_text(json.dumps(data))
            options += ('--input', path)
        return run(parser().parse_args([command, '--workdir', str(folder or tmp_path / 'inventory'), *map(str, options)]))
    return invoke


@pytest.fixture
def approvals(cv, tmp_path):
    manuscript = tmp_path / 'article.txt'
    papers = tmp_path / 'papers'
    papers.mkdir()
    manuscript.write_text('Birds nested locally [2].\n\nBirds nested locally [1].\n\n'
                          'Nests were shaded [1].\n\nBirds nested locally [1].\n\nReferences\n'
                          '[1] 10.5555/urban\n[2] 10.5555/rural')
    (papers / 'lee.txt').write_text('Urban birds. DOI: 10.5555/urban\n\nBirds nested locally. Nests were shaded.')
    (papers / 'kay.txt').write_text('Rural birds. DOI: 10.5555/rural\n\nBirds nested locally.')
    cv('extract', '--manuscript', manuscript)
    decisions = []
    for i, (cid, rid) in enumerate([(1, 2), (2, 1), (3, 1), (2, 1)], 1):
        atomic = 'Nests were shaded.' if cid == 3 else 'Birds nested locally.'
        decisions.append(dict(occurrence_id=f'CIT-{i:03}', status='MAPPED', claims=[
            dict(id=f'CLM-{cid:03}', atomic=atomic, reference_ids=[f'REF-{rid:03}'])]))
    cv('claims', data=decisions)
    resolved = [cv('resolve', '--papers', papers, '--offset', i, '--limit', 1)['resolutions'][0] for i in range(2)]
    return {r['reference_id']: dict(sha256=r['source']['sha256'], identity='CONFIRMED', access='FULL_TEXT')
            for r in resolved}


def test_checkpoint_after_interruption_and_cache_reuse(cv, approvals, monkeypatch):
    assert [x['reference_id'] for x in cv('next')['items']] == ['REF-001', 'REF-002']
    original = schedule.initialize
    def interrupt(db, args):
        info = original(db, args)
        if args.claim_id == 'CLM-003':
            raise KeyboardInterrupt
        return info
    with monkeypatch.context() as patch:
        patch.setattr(schedule, 'initialize', interrupt)
        with pytest.raises(KeyboardInterrupt):
            cv('batch', data=approvals)
    checkpoint, = cv('next', '--action', 'ASSESS')['items']
    assert checkpoint['claim_id'] == 'CLM-002'
    second, = cv('batch', '--limit', 1, data=approvals)['items']
    assert second['claim_id'] == 'CLM-003' and second['cache_hit']
    last, = cv('batch', data=approvals)['items']
    assert last['reference_id'] == 'REF-002'
    assert cv('batch', data=approvals)['items'] == []
    assert cv('next')['items'][0]['folder'] == checkpoint['folder']
    assert cv('history', folder=second['folder']) == []


def test_retry_isolated_failures_and_skip_restore(cv, approvals):
    bad = dict(approvals, **{'REF-001': dict(approvals['REF-001'], sha256='0' * 64)})
    result = cv('batch', data=bad)
    assert result['errors'] == 2 and result['initialized'] == 1
    assert cv('next')['pair_counts'] == {'ERROR': 2, 'PENDING': 1}
    assert cv('batch', data=approvals)['items'] == []
    assert cv('batch', '--retry', data=approvals)['initialized'] == 2
    key = ('--claim-id', 'CLM-002', '--reference-id', 'REF-001')
    cv('skip-pair', *key, '--reason', 'Outside requested scope')
    partial = cv('report')
    assert partial['summary']['status'] == 'INCOMPLETE' and partial['summary']['skipped_claims'] == 1
    assert 'Outside requested scope' in Path(partial['md']).read_text()
    cv('skip-pair', *key, '--restore')
    assert cv('next')['pair_counts'] == {'PENDING': 3}


def test_complete_report_and_invalidation(cv, approvals, tmp_path, monkeypatch):
    batch = cv('batch', data=approvals)
    reading = json.loads((ROOT / 'examples/single-claim/assessment.json').read_text())
    for item in batch['items']:
        statement = 'Nests were shaded.' if item['claim_id'] == 'CLM-003' else 'Birds nested locally.'
        reading.update(explanation='Direct observation.', limitations=None, search_notes='Read the paper.',
                       evidence=[dict(passage_id=2, quote=statement, relation='supports')])
        submission = cv('submit', data=reading, folder=item['folder'])
        assert 'NOTICE_CHECK_INCOMPLETE' in submission['review']['reasons']
        packet = tmp_path / item['claim_id']
        cv('review-packet', '--output', packet, folder=item['folder'])
        cv('search', folder=packet)
        cv('submit', data=reading, folder=packet)
        cv('review', '--packet', packet, '--mode', 'ISOLATED', folder=item['folder'])
    assert not cv('next')['items']
    full = cv('report')
    summary = full['summary']
    assert summary['status'] == 'COMPLETE' and summary['conclusive_coverage'] == 1
    assert summary['in_text_occurrences'] == 4 and summary['atomic_claims'] == 3
    assert summary['verdict_distribution'] == {'SUPPORTED': 3}
    assert 'Nests were shaded.' in Path(full['md']).read_text()
    report = json.loads(Path(full['json']).read_text())
    assert report['claims'][0]['references'][0]['report']['anchors'][0]['paragraph'] == 2
    rows = report['citation_matrix']
    assert [r['occurrence_id'] for r in rows] == ['CIT-001', 'CIT-002', 'CIT-003', 'CIT-004']
    assert rows[1]['claim_id'] == rows[3]['claim_id'] and rows[1]['location'] != rows[3]['location']
    assert rows[1]['evidence'] == rows[3]['evidence']
    with monkeypatch.context() as patch:
        patch.setattr(schedule, '_policy', lambda: 'changed-rubric')
        assert cv('next')['pair_counts'] == {'STALE': 3}
    (tmp_path / 'papers/lee.txt').write_text('Changed')
    assert cv('next')['pair_counts'] == {'STALE': 2, 'FINAL': 1}
    refreshed = cv('report')
    summary = refreshed['summary']
    assert summary['status'] == 'INCOMPLETE' and summary['coverage'] == pytest.approx(1 / 3)
    rows = json.loads(Path(refreshed['json']).read_text(encoding='utf-8'))['citation_matrix']
    assert rows[0]['status'] == 'VALID'
    assert all(r['processing'] == 'STALE' and r['verdict'] is None and not r['evidence'] for r in rows[1:])


def test_budget_does_not_truncate_or_record_unseen_passages(cv, tmp_path):
    path = tmp_path / 'long.txt'
    path.write_text('Long ' * 400 + '[1].\n\nSecond [2].')
    cv('extract', '--manuscript', path)
    output = cv('next', '--max-chars', 512)
    assert len(json.dumps(output)) <= 512
    assert output['items'][0]['detail_omitted'] and output['items'][0]['occurrence_id'] == 'CIT-001'
    assert cv('next', '--offset', output['next_offset'])['items'][0]['occurrence_id'] == 'CIT-002'
    pair = tmp_path / 'paper'
    cv('init', '--source', path, '--statement', 'A claim [1].', '--claim', 'A claim.', '--citation', '[1]',
       '--location', 'line 1', '--reference', 'Source', folder=pair)
    with pytest.raises(ValueError, match='max-chars'):
        cv('search', '--max-chars', 300, folder=pair)
    assert cv('history', folder=pair) == []
    assert cv('search', '--offset', 1, '--max-chars', 300, folder=pair)[0]['text'] == 'Second [2].'


def test_queue_budget_resumes_without_losing_tasks(cv, approvals):
    cv('batch', '--limit', 1, data=approvals)
    offset = 0
    seen = []
    while True:
        page = cv('next', '--limit', 100, '--max-chars', 512, '--offset', offset)
        assert len(json.dumps(page, ensure_ascii=False)) <= 512
        seen.extend((item['action'], item.get('claim_id'), item.get('reference_id')) for item in page['items'])
        if page['next_offset'] is None:
            break
        assert page['next_offset'] > offset
        offset = page['next_offset']
    assert len(seen) == len(set(seen)) == 3
    assert sum(action == 'ASSESS' for action, _, _ in seen) == 1
    assert sum(action == 'ATTEST' for action, _, _ in seen) == 2


def test_batch_rejects_symlink_and_resource_violations(cv, tmp_path, approvals):
    outside = tmp_path / 'unrelated'
    outside.mkdir()
    (tmp_path / 'inventory/.workspace/pairs').symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        cv('batch', data=approvals)
    assert not list(outside.iterdir())
    with pytest.raises(ValueError, match='limit'):
        cv('batch', '--limit', 101, data=approvals)
    with pytest.raises(ValueError, match='max-mb'):
        cv('batch', '--max-mb', 0, data=approvals)


def test_changed_paper_and_oversized_file_do_not_block_other_references(cv, approvals, tmp_path):
    path = tmp_path / 'papers/lee.txt'
    path.write_bytes(b'x' * (1024 * 1024 + 1))
    batch = cv('batch', '--max-mb', 1, data=approvals)
    assert batch['initialized'] == 1
    assert all('max-mb' in item['reason'] for item in batch['items'][:2])
    retry = cv('batch', '--retry', data=approvals)
    assert retry['errors'] == 2 and all('differs' in item['reason'] for item in retry['items'])


def test_resume_pending_review_and_disagreement(cv, approvals, tmp_path):
    item, = cv('batch', '--limit', 1, data=approvals)['items']
    reading = json.loads((ROOT / 'examples/single-claim/assessment.json').read_text())
    reading['checks']['high_risk'] = True
    reading['evidence'] = [dict(passage_id=2, quote='Birds nested locally.', relation='supports')]
    cv('submit', data=reading, folder=item['folder'])
    packet = tmp_path / 'review'
    cv('review-packet', '--output', packet, folder=item['folder'])
    task, = cv('next', '--action', 'REVIEW')['items']
    assert task['packet'] == str(packet.resolve())
    cv('search', folder=packet)
    reading.update(verdict='PARTIALLY_SUPPORTED')
    reading['checks']['scope'] = 'PARTIAL'
    cv('submit', folder=packet, data=reading)
    cv('review', '--packet', packet, '--mode', 'NON_ISOLATED', folder=item['folder'])
    assert cv('next', '--action', 'CONFLICT')['items'][0]['claim_id'] == item['claim_id']
    assert cv('report')['summary']['human_review_claims'] == 1
