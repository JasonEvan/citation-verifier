import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'evaluation'))
import agent_trial as trial
from verify import parser, run


def test_independent_anchor_check_rejects_wrong_position_or_source(tmp_path):
    path = tmp_path / 'paper.txt'
    path.write_text('Introduction\n\nTime: 28 seconds.\n\nAnother paragraph.')
    evidence = dict(passage_id=2, quote='28 seconds', relation='contradicts')
    anchor = dict(evidence, pdf_page_index=None, paragraph=2, character_offset=6)
    pair = dict(anchors=[anchor], assessment=dict(evidence=[evidence]), reference=dict(sha256=trial.digest(path)))
    assert trial.verify_anchors(path, pair)
    for change in (dict(character_offset=0), dict(pdf_page_index=0), dict(paragraph=1),
                   dict(passage_id=3), dict(quote='18 seconds'), dict(relation='supports')):
        assert not trial.verify_anchors(path, dict(pair, anchors=[dict(anchor, **change)]))
    path.write_text('Introduction\n\nTime: 28 seconds.\n\nDifferent study.')
    assert not trial.verify_anchors(path, pair)


def test_checkpoint_retains_decisions_across_a_new_client(tmp_path):
    project = tmp_path / 'project'
    project.mkdir()
    pdf = project / 'manuscript.pdf'
    trial.manuscript(pdf)
    work = project / 'audit'

    def client(command, *args):
        return run(parser().parse_args([command, '--workdir', str(work), *map(str, args)]))

    client('extract', '--manuscript', pdf)
    with pytest.raises(ValueError, match='mapping'):
        trial.checkpoint(tmp_path)
    batch = [dict(occurrence_id=f'CIT-{i:03}', status='MAPPED', reason='Explicit numbered citation',
                  claims=[dict(id=f'CLM-{i:03}', atomic=statement.split(' [')[0], reference_ids=[f'REF-{i:03}'])])
             for i, statement in enumerate(trial.STATEMENTS, 1)]
    submission = project / 'claims.json'
    submission.write_text(json.dumps(batch))
    client('claims', '--input', submission)
    client('resolve', '--offline')
    before = trial.checkpoint(tmp_path)
    assert client('next')['total'] == 3
    assert trial.snapshot(project) == before
    with pytest.raises(FileExistsError):
        trial.checkpoint(tmp_path)


def test_provisional_anchor_survives_human_escalation_in_manuscript_markdown(tmp_path):
    source = tmp_path / 'study.txt'
    source.write_text('Median time: 28 seconds.')
    article = tmp_path / 'article.txt'
    article.write_text('Time was 18 seconds [1].\nReferences\n[1] Benchmark study.')
    work = tmp_path / 'inventory'
    pair = tmp_path / 'pair'
    cli = parser()

    def cv(name, *args, directory=work, data=None):
        if data is not None:
            path = tmp_path / 'input.json'
            path.write_text(json.dumps(data))
            args += ('--input', path)
        return run(cli.parse_args([name, '--workdir', str(directory), *map(str, args)]))

    cv('extract', '--manuscript', article)
    cv('claims', data=[dict(occurrence_id='CIT-001', status='MAPPED', claims=[
        dict(id='CLM-001', atomic='Time was 18 seconds.', reference_ids=['REF-001'])])])
    cv('init-claim', '--inventory', work, '--claim-id', 'CLM-001', '--occurrence-id', 'CIT-001',
       '--reference-id', 'REF-001', '--source', source, '--identity', 'CONFIRMED', '--access', 'FULL_TEXT', directory=pair)
    reading = trial.read_json(trial.ROOT / 'examples/single-claim/assessment.json')
    reading.update(verdict='CONTRADICTED', explanation='Time differs.', limitations=None,
                   evidence=[dict(passage_id=1, quote='28 seconds', relation='contradicts')])
    cv('submit', data=reading, directory=pair)
    cv('reconcile', '--choice', 'human', '--reason', 'Second reading unavailable.', directory=pair)
    paths = cv('report')
    md = Path(paths['md']).read_text()
    assert trial.read_json(Path(paths['json']))['claims'][0]['verdict'] == 'UNVERIFIABLE'
    row, = trial.read_json(Path(paths['json']))['citation_matrix']
    assert row['verdict'] == 'UNVERIFIABLE' and row['human_review'] and not row['evidence']
    assert '28 seconds' not in md.split('## Citation Evidence Matrix')[1].split('## Claims')[0]
    assert 'Primary reading (not the final verdict)' in md and '28 seconds' in md
    assert 'QUANTITATIVE_CLAIM' in md and 'Second reading unavailable.' in md
