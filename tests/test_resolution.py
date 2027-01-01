import io
import json
import sys
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import acquisition
from identity import compare, doi, profile
from retrieval import FetchError
from verify import parser, run


def test_local_index_preserves_related_documents(tmp_path):
    from identity import inspect_document, profile
    from resolution import _local_hits, _local_index

    texts = [
        'Pilot accuracy in classrooms\nExample 2025\nDOI: 10.5555/pilot',
        'Pilot accuracy in classrooms\nExample 2025\nDOI: 10.5555/wrong',
        'Unrelated title\nDOI: 10.5555/pilot',
        'Other content\nReferences\nDOI: 10.5555/pilot',
        'Punctuation only',
    ]
    local = [(tmp_path / str(i), text) for i, text in enumerate(texts)]
    index = _local_index(local)
    for bibliography in ('Example (2025). Pilot accuracy in classrooms. DOI: 10.5555/pilot',
                         'DOI: 10.5555/pilot', 'Example (2025). Pilot accuracy in classrooms.',
                         'Example (2025). !!!'):
        expected = profile({'bibliography': bibliography})
        exhaustive = [(path, text, check) for path, text in local
                      if (check := inspect_document(expected, text))['related']]
        indexed = [hit for hit in _local_hits(expected, local, index) if hit[2]['related']]
        assert indexed == exhaustive


TITLE = 'Pilot accuracy in classrooms'
HEADER = f'{TITLE}\nA. Example (2025)\nDOI: 10.5555/Pilot'
BIB = f'Example, A. (2025). {TITLE}. Studies. https://doi.org/10.5555/Pilot.'


def pdf(header):
    out = io.BytesIO()
    doc = Canvas(out)
    for index, line in enumerate(header.splitlines()):
        doc.drawString(30, 710 - 25 * index, line)
    doc.save()
    return out.getvalue()


@pytest.fixture
def cv(tmp_path, monkeypatch):
    monkeypatch.setattr(acquisition, 'fetch', lambda *a, **kw: pytest.fail('Unexpected network request'))
    work = tmp_path / 'work'
    (tmp_path / 'papers').mkdir()

    def invoke(command, *args, pair=False):
        if command == 'extract':
            manuscript = tmp_path / 'manuscript.txt'
            manuscript.write_text('A finding [1].\nReferences\n' + '\n'.join(
                f'[{i}] {entry}' for i, entry in enumerate(args or [BIB], 1)))
            args = ('--manuscript', manuscript)
        if command == 'init-claim':
            decisions = tmp_path / 'claims.json'
            decisions.write_text(json.dumps([dict(occurrence_id='CIT-001', status='MAPPED', claims=[
                dict(id='CLM-001', atomic='A finding.', reference_ids=['REF-001'])])]))
            invoke('claims', '--input', decisions)
            args = ('--inventory', work, '--occurrence-id', 'CIT-001', '--claim-id', 'CLM-001',
                    '--reference-id', 'REF-001', '--identity', 'CONFIRMED', '--access', 'FULL_TEXT', *args)
            pair = True
        return run(parser().parse_args([command, '--workdir', str(tmp_path / 'pair' if pair else work), *map(str, args)]))
    return invoke


@pytest.fixture
def registry(monkeypatch):
    calls = []
    cross = {'DOI': '10.5555/PILOT', 'title': [TITLE], 'author': [{'family': 'Example'}],
             'published': {'date-parts': [[2025]]}, 'type': 'journal-article'}
    alex = {'doi': 'https://doi.org/10.5555/pilot', 'title': TITLE, 'type': 'article',
            'publication_year': 2025, 'authorships': [{'author': {'display_name': 'A Example'}}],
            'locations': [{'is_oa': True, 'pdf_url': 'https://repo.example/paper', 'version': 'publishedVersion'}]}
    responses = {'pdf': pdf(HEADER)}

    def transport(url, *, limit, timeout):
        calls.append(url)
        if url.startswith('https://api.crossref.org/'):
            work = {'items': [cross]} if 'query.bibliographic' in url else cross
            return json.dumps({'message': work}).encode(), url
        if url.startswith('https://api.openalex.org/'):
            assert 'api_key=fixture-token' in url
            work = {'results': [alex]} if 'search=' in url else alex
            return json.dumps(work).encode(), url
        assert url == 'https://repo.example/paper'
        return responses['pdf'], url

    monkeypatch.setenv('OPENALEX_API_KEY', 'fixture-token')
    monkeypatch.setattr(acquisition, 'fetch', transport)
    return calls, cross, alex, responses


def test_doi_normalization_and_local_duplicate(cv, tmp_path):
    assert doi('DOI: https://doi.org/10.5555%2FABC(2)).') == '10.5555/abc(2)'
    assert doi('not an identifier') is None
    papers = tmp_path / 'papers'
    source = papers / 'unrelated-name.txt'
    source.write_text(HEADER)
    cv('extract', BIB, BIB.upper())
    first, second = cv('resolve', '--papers', papers, '--offline')['resolutions']
    assert first['status'] == 'LOCAL_CANDIDATE' and first['source']['path'] == str(source)
    assert first['duplicates'] == ['REF-002'] and 'DUPLICATE_REFERENCE' in second['issues']
    assert first['notice_status'] == 'UNAVAILABLE'
    source.write_text('Different paper')
    with pytest.raises(ValueError, match='differs'):
        cv('init-claim')


def test_ignore_filenames_and_citations_in_reference_list(cv, tmp_path):
    papers = tmp_path / 'papers'
    (papers / 'pilot.txt').write_text('Different study\nReferences\n' + HEADER)
    cv('extract')
    record, = cv('resolve', '--papers', papers)['resolutions']
    assert record['source'] is None and 'FULL_TEXT_UNAVAILABLE' in record['issues']
    with pytest.raises(ValueError, match='No matching paper'):
        cv('init-claim', '--source', papers / 'pilot.txt')


def test_local_priority_and_notices_reach_reports(cv, tmp_path, registry):
    calls, cross, alex, _ = registry
    cross['updated-by'] = [{'type': 'correction', 'DOI': '10.5555/fix'}]
    alex['is_retracted'] = True
    papers = tmp_path / 'papers'
    (papers / 'local.txt').write_text(HEADER)
    cv('extract')
    record, = cv('resolve', '--online', '--download', '--papers', papers)['resolutions']
    assert len(calls) == 2 and record['source']['origin'] == 'local'
    assert set(record['issues']) == {'RETRACTED', 'CORRECTED'}
    cv('init-claim')
    submission = tmp_path / 'decision.json'
    assessment = json.loads((ROOT / 'examples/single-claim/assessment.json').read_text())
    assessment['evidence'] = [{'quote': TITLE, 'passage_id': 1, 'relation': 'context'}]
    assessment.update(verdict='AMBIGUOUS')
    submission.write_text(json.dumps(dict(assessment, verdict='UNSUPPORTED')))
    with pytest.raises(ValueError, match='notice'):
        cv('submit', '--input', submission, pair=True)
    submission.write_text(json.dumps(dict(assessment, human_review=True)))
    cv('submit', '--input', submission, pair=True)
    cv('reconcile', '--choice', 'human', '--reason', 'Correction and retraction need inspection.', pair=True)
    reports = cv('report', pair=True)
    assert 'RETRACTED' in Path(reports['md']).read_text()
    assert json.loads(Path(reports['json']).read_text())['reference']['resolution'] == record


def test_online_search_pdf_and_persistent_cache(cv, tmp_path, registry):
    calls, _, _, _ = registry
    cv('extract', BIB.split(' https')[0])
    result, = cv('resolve', '--online', '--download')['resolutions']
    assert len(calls) == 3 and result['doi'] == '10.5555/pilot'
    assert result['source']['origin'] == 'open_access'
    assert 'fixture-token' not in (tmp_path / 'work/.workspace/audit.sqlite3').read_bytes().decode('latin1')
    cached, = cv('resolve', '--offline')['resolutions']
    assert len(calls) == 3 and cached['source'] == result['source']
    assert cached['checks']['openalex']['requests'][0]['cached']
    assert cv('inventory')['references'][0]['resolution'] == cached
    assert cv('init-claim')['reference']['identifier'] == '10.5555/pilot'
    cv('resolve', '--online', '--refresh', '--download')
    assert len(calls) == 6


@pytest.mark.parametrize('bad,issue', [('doi', 'DOI_MISMATCH'), ('title', 'METADATA_MISMATCH'),
                                        ('version', 'VERSION_MISMATCH'), ('year', 'METADATA_MISMATCH'),
                                        ('author', 'METADATA_MISMATCH')])
def test_conflicting_registries_block_handoff(cv, registry, bad, issue):
    calls, cross, _, _ = registry
    cross.update({'doi': {'DOI': '10.5555/wrong'}, 'title': {'title': ['A different title']},
                  'version': {'type': 'posted-content'}, 'year': {'published': {'date-parts': [[2023]]}},
                  'author': {'author': [{'family': 'Other'}]}}[bad])
    cv('extract')
    record, = cv('resolve', '--online', '--download')['resolutions']
    assert issue in record['issues'] and record['status'] == 'CONFLICT'
    assert len(calls) == 2
    with pytest.raises(ValueError, match='conflict'):
        cv('init-claim')


def test_wrong_oa_pdf_is_never_selected(cv, registry):
    registry[3]['pdf'] = pdf(HEADER.replace('10.5555/Pilot', '10.5555/Other'))
    cv('extract')
    record, = cv('resolve', '--online', '--download')['resolutions']
    assert record['source'] is None and 'DOI_MISMATCH' in record['issues']
    assert record['rejected'][0]['url'] == 'https://repo.example/paper'
    with pytest.raises(ValueError, match='conflict'):
        cv('init-claim')


def test_standalone_doi_conflict_cannot_be_confirmed(cv, tmp_path):
    paper = tmp_path / 'wrong.txt'
    paper.write_text(HEADER.replace('10.5555/Pilot', '10.5555/Other'))
    with pytest.raises(ValueError, match='DOI mismatch'):
        cv('init', '--source', paper, '--statement', 'A finding [1].', '--location', 'line 1',
           '--reference', BIB, '--claim', 'A finding.', '--citation', '[1]', '--identity', 'CONFIRMED')


def test_missing_openalex_key_and_wrong_venue(cv, registry, monkeypatch):
    monkeypatch.delenv('OPENALEX_API_KEY')
    ref = profile({'bibliography': BIB, 'fields': {'title': TITLE, 'journal': 'Studies', 'year': '2025'}})
    assert compare(ref, dict(doi='10.5555/pilot', title=TITLE, venue='Other journal',
                             year=2025, version='published', authors=['Example'])) == ['venue']
    cv('extract')
    record, = cv('resolve', '--online')['resolutions']
    assert record['checks']['openalex']['status'] == 'UNAVAILABLE'
    assert record['checks']['crossref']['status'] == 'FOUND'


def test_lookup_absence_is_not_a_verdict(cv, monkeypatch):
    def missing(*args, **kwargs):
        raise FetchError('Missing', 404)
    monkeypatch.setattr(acquisition, 'fetch', missing)
    monkeypatch.setenv('OPENALEX_API_KEY', 'fixture-token')
    cv('extract')
    with pytest.raises(ValueError, match='require --online'):
        cv('resolve', '--offline', '--download')
    record, = cv('resolve', '--online')['resolutions']
    assert 'REFERENCE_NOT_FOUND' in record['issues'] and 'verdict' not in record
    assert record['source'] is None
