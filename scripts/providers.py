"""Crossref and OpenAlex metadata adapters; network access is supplied by the caller."""
from urllib.parse import quote, urlencode
from identity import doi as _doi


_SEARCH_LIMIT = 10
_VERSIONS = {
    'publishedVersion': 'published',
    'acceptedVersion': 'accepted',
    'submittedVersion': 'submitted',
}




def _doi_url(value):
    doi = _doi(value)
    return 'https://doi.org/' + quote(doi, safe='/') if doi else None


def _first(value):
    return next((item for item in value or [] if isinstance(item, str) and item), '')


def _crossref(work):
    doi = _doi(work.get('DOI'))
    kind = work.get('type', '')
    version = ('preprint' if kind == 'posted-content' else
               'published' if kind in {'journal-article', 'proceedings-article', 'book',
                                       'book-chapter', 'book-section', 'monograph'} else 'unknown')
    year = None
    for field in ('published', 'published-print', 'published-online', 'issued'):
        parts = (work.get(field) or {}).get('date-parts') or []
        if parts and parts[0] and isinstance(parts[0][0], int):
            year = parts[0][0]
            break
    notices = []
    # update-to is on the notice and points to the article, not vice versa.
    for update in work.get('updated-by') or []:
        update_type = (update.get('type') or '').lower()
        notice_kind = {'retraction': 'RETRACTED', 'correction': 'CORRECTED',
                       'erratum': 'CORRECTED', 'corrigendum': 'CORRECTED'}.get(update_type)
        if notice_kind:
            notice = {'kind': notice_kind, 'url': _doi_url(update.get('DOI'))}
            if notice not in notices:
                notices.append(notice)
    return {
        'doi': doi,
        'title': _first(work.get('title')),
        'authors': [a['family'] for a in work.get('author') or [] if a.get('family')],
        'year': year,
        'venue': _first(work.get('container-title')),
        'version': version,
        'url': work.get('URL') or _doi_url(doi),
        'notices': notices,
        # Crossref full-text links alone do not establish open access.
        'pdfs': [],
    }


def _openalex(work):
    doi = _doi(work.get('doi'))
    primary = work.get('primary_location') or {}
    source = primary.get('source') or {}
    kind = work.get('type')
    version = ('preprint' if kind == 'preprint' else
               'published' if kind in {'article', 'book', 'book-chapter', 'proceedings-article'} else 'unknown')
    authors = []
    for authorship in work.get('authorships') or []:
        name = (authorship.get('author') or {}).get('display_name') or ''
        if name.strip():
            authors.append(name.strip().split()[-1])
    pdfs = []
    for location in [*(work.get('locations') or []), primary, work.get('best_oa_location') or {}]:
        url = location.get('pdf_url')
        if location.get('is_oa') is not True or not isinstance(url, str) or not url:
            continue
        pdf = {'url': url, 'version': _VERSIONS.get(location.get('version'), 'unknown'),
               'license': location.get('license') or None}
        if not any(item['url'] == url for item in pdfs):
            pdfs.append(pdf)
    return {
        'doi': doi,
        'title': work.get('title') or work.get('display_name') or '',
        'authors': authors,
        'year': work.get('publication_year') if isinstance(work.get('publication_year'), int) else None,
        'venue': source.get('display_name') or primary.get('raw_source_name') or '',
        'version': version,
        'url': primary.get('landing_page_url') or _doi_url(doi) or work.get('id'),
        'notices': [{'kind': 'RETRACTED', 'url': None}] if work.get('is_retracted') is True else [],
        'pdfs': pdfs,
    }


def lookup(provider: str, doi: str | None, query: str, get_json) -> list[dict]:
    """Look up one DOI or search a bounded set of bibliographic candidates."""
    if provider not in {'crossref', 'openalex'}:
        raise ValueError(f'Unknown provider: {provider}')
    doi = _doi(doi)
    if not doi and not query.strip():
        return []
    if provider == 'crossref':
        base = 'https://api.crossref.org/works'
        if doi:
            response = get_json(base + '/' + quote(doi, safe=''))
            work = response['message']
            return [_crossref(work)]
        response = get_json(base + '?' + urlencode({'query.bibliographic': query, 'rows': _SEARCH_LIMIT}))
        return [_crossref(work) for work in response['message']['items'][:_SEARCH_LIMIT]]
    base = 'https://api.openalex.org/works'
    if doi:
        work = get_json(base + '/https://doi.org/' + quote(doi, safe=''))
        return [_openalex(work)]
    response = get_json(base + '?' + urlencode({'search': query, 'per-page': _SEARCH_LIMIT}))
    return [_openalex(work) for work in response['results'][:_SEARCH_LIMIT]]
