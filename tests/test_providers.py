import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from providers import lookup


@pytest.fixture
def crossref_work():
    return {
        'DOI': '10.5555/Paper', 'title': ['A study of examples'],
        'author': [{'given': 'Ada', 'family': 'Lovelace'}, {'family': 'García'}],
        'type': 'journal-article', 'published': {'date-parts': [[2021, 2]]},
        'container-title': ['Journal of Examples'], 'URL': 'https://doi.org/10.5555/Paper',
        'updated-by': [{'DOI': '10.5555/Retraction', 'type': 'retraction', 'source': 'retraction-watch'},
                       {'DOI': '10.5555/Correction', 'type': 'correction', 'source': 'publisher'},
                       {'DOI': '10.5555/Concern', 'type': 'expression-of-concern'}],
        'link': [{'URL': 'https://publisher.example/paper.pdf', 'content-type': 'application/pdf'}],
    }


@pytest.fixture
def openalex_work():
    return {
        'id': 'https://openalex.org/W123', 'doi': 'https://doi.org/10.5555/paper',
        'title': 'A study of examples', 'type': 'article', 'publication_year': 2021,
        'authorships': [{'author': {'display_name': 'Ada Lovelace'}},
                        {'author': {'display_name': 'A García'}}],
        'is_retracted': True,
        'primary_location': {'landing_page_url': 'https://publisher.example/paper',
                             'source': {'display_name': 'Journal of Examples'},
                             'is_oa': False, 'pdf_url': 'https://publisher.example/closed.pdf'},
        'locations': [
            {'is_oa': True, 'pdf_url': 'https://repo.example/accepted.pdf',
             'version': 'acceptedVersion', 'license': 'cc-by'},
            {'is_oa': True, 'pdf_url': 'https://repo.example/preprint.pdf',
             'version': 'submittedVersion', 'license': None},
            {'is_oa': True, 'pdf_url': None, 'landing_page_url': 'https://repo.example/page'},
            {'is_oa': False, 'pdf_url': 'https://publisher.example/closed.pdf'},
            {'pdf_url': 'https://unknown.example/paper.pdf'},
        ],
    }


def test_crossref_direct_and_updates(crossref_work):
    urls = []
    def get(url):
        urls.append(url)
        return {'message': crossref_work}
    result = lookup('crossref', 'https://doi.org/10.5555/PAPER', '', get)
    assert urls == ['https://api.crossref.org/works/10.5555%2Fpaper']
    assert result == [{
        'doi': '10.5555/paper', 'title': 'A study of examples',
        'authors': ['Lovelace', 'García'], 'year': 2021, 'venue': 'Journal of Examples',
        'version': 'published', 'url': 'https://doi.org/10.5555/Paper',
        'notices': [{'kind': 'RETRACTED', 'url': 'https://doi.org/10.5555/retraction'},
                    {'kind': 'CORRECTED', 'url': 'https://doi.org/10.5555/correction'}],
        'pdfs': [],
    }]
    assert lookup('crossref', '10.5555/wrong', '', get)[0]['doi'] == '10.5555/paper'


def test_crossref_notice_is_not_retracted_paper(crossref_work):
    crossref_work.pop('updated-by')
    crossref_work['update-to'] = [{'DOI': '10.5555/original', 'type': 'retraction'}]
    crossref_work['type'] = 'posted-content'
    result = lookup('crossref', None, 'A study of examples Lovelace 2021',
                    lambda url: {'message': {'items': [crossref_work]}})
    assert result[0]['notices'] == []
    assert result[0]['version'] == 'preprint'


def test_openalex_locations_and_id_validation(openalex_work):
    urls = []
    def get(url):
        urls.append(url)
        return openalex_work
    result = lookup('openalex', '10.5555/paper', '', get)[0]
    assert urls == ['https://api.openalex.org/works/https://doi.org/10.5555%2Fpaper']
    assert result['notices'] == [{'kind': 'RETRACTED', 'url': None}]
    assert result['authors'] == ['Lovelace', 'García']
    assert result['venue'] == 'Journal of Examples'
    assert result['version'] == 'published'
    assert result['pdfs'] == [
        {'url': 'https://repo.example/accepted.pdf', 'version': 'accepted', 'license': 'cc-by'},
        {'url': 'https://repo.example/preprint.pdf', 'version': 'submitted', 'license': None},
    ]
    assert lookup('openalex', '10.5555/wrong', '', get)[0]['doi'] == '10.5555/paper'
    openalex_work['locations'].append({'doi': 'https://doi.org/10.5555/preprint'})
    assert lookup('openalex', '10.5555/preprint', '', get)[0]['doi'] == '10.5555/paper'


@pytest.mark.parametrize('provider,key,limit', [('crossref', 'query.bibliographic', 'rows'),
                                                ('openalex', 'search', 'per-page')])
def test_bounded_search(provider, key, limit, crossref_work, openalex_work):
    urls = []
    def get(url):
        urls.append(url)
        return ({'message': {'items': [crossref_work] * 20}} if provider == 'crossref'
                else {'results': [openalex_work] * 20})
    result = lookup(provider, None, 'A study & García 2021', get)
    params = parse_qs(urlsplit(urls[0]).query)
    assert params[key] == ['A study & García 2021']
    assert params[limit] == ['10']
    assert len(result) == 10


def test_openalex_preprint_and_published_pdf(openalex_work):
    openalex_work['type'] = 'preprint'
    openalex_work['is_retracted'] = False
    openalex_work['locations'] = [{'is_oa': True, 'pdf_url': 'https://repo.example/full',
                                   'version': 'publishedVersion', 'license': 'cc0'}]
    result = lookup('openalex', None, 'example', lambda url: {'results': [openalex_work]})[0]
    assert result['version'] == 'preprint'
    assert result['notices'] == []
    assert result['pdfs'] == [{'url': 'https://repo.example/full', 'version': 'published', 'license': 'cc0'}]


def test_errors_propagate_and_empty_queries_do_not_fetch():
    def fail(url):
        raise RuntimeError('network failed')
    assert lookup('openalex', None, ' ', fail) == []
    with pytest.raises(RuntimeError, match='network failed'):
        lookup('crossref', None, 'example', fail)
    with pytest.raises(ValueError, match='Unknown provider'):
        lookup('other', None, '', fail)
