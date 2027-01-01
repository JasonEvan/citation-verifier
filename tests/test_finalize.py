import io
import json
import sys
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/single-claim'
sys.path.insert(0, str(ROOT / 'scripts'))
import acquisition
import verify
from verify import parser, run


@pytest.fixture
def cli(tmp_path):
    def invoke(command, *args, workdir=None, data=None):
        if data is not None:
            submission = tmp_path / 'submission.json'
            submission.write_text(json.dumps(data), encoding='utf-8')
            args += ('--input', submission)
        return run(parser().parse_args([command, '--workdir', str(workdir or tmp_path / 'audit'),
                                       *map(str, args)]))
    return invoke


def init_standalone(cli):
    cli('init', '--source', EXAMPLE / 'source.txt',
        '--claim', 'Accuracy rose from 70% to 82% on 120 classroom images.',
        '--statement', 'Accuracy rose from 70% to 82% on 120 classroom images [1].',
        '--citation', '[1]', '--location', 'Results, paragraph 1',
        '--reference', (EXAMPLE / 'source.txt').read_text().splitlines()[0],
        '--identity', 'CONFIRMED', '--access', 'FULL_TEXT')


def complete_standalone(cli, tmp_path):
    cli('submit', '--input', EXAMPLE / 'assessment.json')
    packet = tmp_path / 'audit/.workspace/reviews/second'
    cli('review-packet', '--output', packet)
    cli('search', workdir=packet)
    cli('submit', '--input', EXAMPLE / 'second-reading.json', workdir=packet)
    cli('review', '--packet', packet, '--mode', 'NON_ISOLATED')


def inventory(cli, tmp_path, count=2):
    manuscript = tmp_path / 'manuscript.txt'
    manuscript.write_text('\n\n'.join(f'Finding {i} was observed [{i}].' for i in range(1, count + 1))
                          + '\n\nReferences\n'
                          + '\n'.join(f'[{i}] 10.5555/final{i}' for i in range(1, count + 1)),
                          encoding='utf-8')
    cli('extract', '--manuscript', manuscript)
    cli('claims', data=[dict(occurrence_id=f'CIT-{i:03}', status='MAPPED', claims=[
        dict(id=f'CLM-{i:03}', atomic=f'Finding {i} was observed.', reference_ids=[f'REF-{i:03}'])])
        for i in range(1, count + 1)])


def test_standalone_pending_and_interrupted_report_resume(cli, tmp_path, monkeypatch):
    init_standalone(cli)
    with pytest.raises(ValueError):
        cli('finalize')
    cli('submit', '--input', EXAMPLE / 'assessment.json')
    with pytest.raises(ValueError):
        cli('finalize')
    packet = tmp_path / 'audit/.workspace/reviews/second'
    cli('review-packet', '--output', packet)
    cli('search', workdir=packet)
    cli('submit', '--input', EXAMPLE / 'second-reading.json', workdir=packet)
    cli('review', '--packet', packet, '--mode', 'NON_ISOLATED')
    checkpoint = cli('report')
    assert Path(checkpoint['json']).is_file()
    db = tmp_path / 'audit/.workspace/audit.sqlite3'
    assert db.is_file()
    original = verify.export
    def fail(*args, **kwargs):
        raise OSError('simulated report failure')
    monkeypatch.setattr(verify, 'export', fail)
    with pytest.raises(OSError, match='simulated report failure'):
        cli('finalize', '--retention', 'results-only')
    assert db.is_file()
    monkeypatch.setattr(verify, 'export', original)
    result = cli('finalize', '--retention', 'results-only')
    assert {'json', 'md', 'cleanup'} <= result.keys()
    report = json.loads(Path(result['json']).read_text())
    assert report['assessment']['verdict'] == 'SUPPORTED'
    assert 'SUPPORTED' in Path(result['md']).read_text()
    assert not (tmp_path / 'audit/.workspace').exists()


def test_keep_all_standalone_retains_database(cli, tmp_path):
    init_standalone(cli)
    complete_standalone(cli, tmp_path)
    result = cli('finalize', '--retention', 'keep-all')
    assert Path(result['json']).is_file() and Path(result['md']).is_file()
    assert (tmp_path / 'audit/.workspace/audit.sqlite3').is_file()


def test_completed_batch_retains_only_results_and_original_inputs(cli, tmp_path):
    inventory(cli, tmp_path)
    papers = tmp_path / 'papers'
    papers.mkdir()
    for i in (1, 2):
        (papers / f'{i}.txt').write_text(f'DOI: 10.5555/final{i}\n\nFinding {i} was observed.')
    resolutions = cli('resolve', '--offline', '--papers', papers)['resolutions']
    approvals = {r['reference_id']: dict(identity='CONFIRMED', access='FULL_TEXT',
                                        sha256=r['source']['sha256']) for r in resolutions}
    batch = cli('batch', data=approvals)
    assert batch['initialized'] == 2
    for item in batch['items']:
        folder = Path(item['folder'])
        index = int(item['reference_id'].split('-')[1])
        quote = f'Finding {index} was observed.'
        reading = json.loads((EXAMPLE / 'assessment.json').read_text())
        reading.update(explanation='Direct observation.', limitations=None,
                       evidence=[dict(quote=quote, relation='supports', passage_id=2)])
        cli('submit', workdir=folder, data=reading)
        packet = cli('review-packet', workdir=folder)['packet']
        cli('search', workdir=packet)
        cli('submit', workdir=packet, data=reading)
        cli('review', '--packet', packet, '--mode', 'NON_ISOLATED', workdir=folder)
        cli('report', workdir=folder)
    progress = cli('report')
    original = json.loads(Path(progress['json']).read_text(encoding='utf-8'))
    result = cli('finalize')
    after = json.loads(Path(result['json']).read_text(encoding='utf-8'))
    assert after['citation_matrix'] == original['citation_matrix']
    assert [r['verdict'] for r in after['citation_matrix']] == ['SUPPORTED', 'SUPPORTED']
    assert after['summary']['status'] == 'INCOMPLETE' and after['summary']['human_review_claims'] == 2
    assert result['cleanup']['warnings'] == []
    assert [p.name for p in (tmp_path / 'audit').iterdir()] == ['reports']
    assert (papers / '1.txt').read_text().endswith('Finding 1 was observed.')
    assert (tmp_path / 'submission.json').is_file()


def test_missing_sources_are_terminal_and_visible(cli, tmp_path):
    inventory(cli, tmp_path)
    checkpoint = cli('report')
    assert checkpoint['summary']['status'] == 'INCOMPLETE'
    cli('resolve', '--offline')
    result = cli('finalize', '--retention', 'results-only')
    assert result['summary']['status'] == 'INCOMPLETE'
    rows = json.loads(Path(result['json']).read_text())['citation_matrix']
    assert len(rows) == 2 and all(not row['evidence'] for row in rows)
    assert Path(result['csv']).is_file() and Path(result['md']).is_file()
    assert not (tmp_path / 'audit/.workspace').exists()


def test_inventory_pending_primary_and_review_rejected(cli, tmp_path):
    inventory(cli, tmp_path, count=1)
    papers = tmp_path / 'papers'
    papers.mkdir()
    (papers / 'one.txt').write_text('DOI: 10.5555/final1\n\nFinding 1 was observed.')
    record, = cli('resolve', '--offline', '--papers', papers)['resolutions']
    batch = cli('batch', data={'REF-001': dict(sha256=record['source']['sha256'],
                                                 identity='CONFIRMED', access='FULL_TEXT')})
    pair = Path(batch['items'][0]['folder'])
    with pytest.raises(ValueError):
        cli('finalize')
    reading = json.loads((EXAMPLE / 'assessment.json').read_text())
    reading['evidence'] = [dict(passage_id=2, quote='Finding 1 was observed.', relation='supports')]
    cli('submit', workdir=pair, data=reading)
    with pytest.raises(ValueError):
        cli('finalize')
    cli('skip-pair', '--claim-id', 'CLM-001', '--reference-id', 'REF-001',
        '--reason', 'Escalated for human review')
    result = cli('finalize', '--retention', 'keep-all')
    assert result['summary']['status'] == 'INCOMPLETE'
    assert (tmp_path / 'audit/.workspace/audit.sqlite3').is_file()


@pytest.mark.parametrize('retention,modified', [('keep-sources', False), ('results-only', False), ('results-only', True)])
def test_open_access_download_retention(cli, tmp_path, monkeypatch, retention, modified):
    title = 'Pilot accuracy in classrooms'
    bib = f'Example, A. (2025). {title}. Studies. https://doi.org/10.5555/Pilot.'
    manuscript = tmp_path / 'manuscript.txt'
    manuscript.write_text(f'A finding [1].\nReferences\n[1] {bib}')
    cli('extract', '--manuscript', manuscript)
    cli('claims', data=[dict(occurrence_id='CIT-001', status='MAPPED', claims=[
        dict(id='CLM-001', atomic='A finding.', reference_ids=['REF-001'])])])
    cross = {'DOI': '10.5555/PILOT', 'title': [title], 'author': [{'family': 'Example'}],
             'published': {'date-parts': [[2025]]}, 'type': 'journal-article'}
    alex = {'doi': 'https://doi.org/10.5555/pilot', 'title': title, 'type': 'article',
            'publication_year': 2025, 'authorships': [{'author': {'display_name': 'A Example'}}],
            'locations': [{'is_oa': True, 'pdf_url': 'https://repo.example/paper', 'version': 'publishedVersion'}]}
    stream = io.BytesIO()
    pdf = Canvas(stream)
    for index, line in enumerate([title, 'A. Example (2025)', 'DOI: 10.5555/Pilot']):
        pdf.drawString(30, 710 - 25 * index, line)
    pdf.save()
    def fetch(url, *, limit, timeout):
        if url.startswith('https://api.crossref.org/'):
            return json.dumps({'message': cross}).encode(), url
        if url.startswith('https://api.openalex.org/'):
            return json.dumps(alex).encode(), url
        assert url == 'https://repo.example/paper'
        return stream.getvalue(), url
    monkeypatch.setenv('OPENALEX_API_KEY', 'fixture-token')
    monkeypatch.setattr(acquisition, 'fetch', fetch)
    record, = cli('resolve', '--online', '--download')['resolutions']
    source = Path(record['source']['path'])
    assert record['source']['origin'] == 'open_access'
    assert source.is_file() and source.is_relative_to(tmp_path / 'audit/.workspace/papers')
    cli('skip-pair', '--claim-id', 'CLM-001', '--reference-id', 'REF-001',
        '--reason', 'Requires human assessment')
    if modified:
        source.write_bytes(b'researcher replacement')
    result = cli('finalize', '--retention', retention)
    assert result['summary']['status'] == 'INCOMPLETE'
    assert not (tmp_path / 'audit/.workspace/audit.sqlite3').exists()
    snapshot = json.loads(Path(result['json']).read_text(encoding='utf-8'))['references'][0]['resolution']['source']
    assert snapshot['sha256'] == record['source']['sha256'] and snapshot['url'] == 'https://repo.example/paper'
    if modified:
        assert source.read_bytes() == b'researcher replacement' and result['cleanup']['warnings']
    elif retention == 'keep-sources':
        assert source.is_file() and snapshot['path'] == str(source)
    else:
        assert not source.exists() and snapshot['path'] is None
    assert Path(result['json']).is_file()
