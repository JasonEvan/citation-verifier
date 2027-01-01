"""Bibliographic comparisons; a candidate is not a reviewer attestation."""
import re
import unicodedata
from urllib.parse import unquote


_DOI = re.compile(r'(?<![\w.])10\.\d{4,9}/[^\s<>"{}]+', re.I)
_YEAR = re.compile(r'\b(?:18|19|20)\d{2}[a-z]?\b')


def doi(value):
    if not isinstance(value, str):
        return None
    match = _DOI.search(unquote(value))
    if not match:
        return None
    token = match.group().split('#')[0].split('?')[0].rstrip('.,;:')
    for left, right in [('(', ')'), ('[', ']')]:
        while token.endswith(right) and token.count(right) > token.count(left):
            token = token[:-1]
    return token.casefold() if token.split('/', 1)[1] else None


def words(value):
    return ' '.join(re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', value).casefold()))


def _contains(text, phrase):
    return bool(phrase) and f' {words(phrase)} ' in f' {words(text)} '


def profile(ref):
    raw = ref['bibliography']
    fields = ref.get('fields', {})
    identifier = ref.get('identifier') or ''
    key = doi(identifier) or doi(raw)
    citation = re.sub(r'^\s*(?:\[\d+\]|\d+[.)]|\\bibitem\{[^}]+\})\s*', '', raw)
    citation = re.split(r'https?://|\bdoi\s*:|\b10\.\d{4,9}/', citation, flags=re.I)[0].strip()
    year = _YEAR.search(fields.get('year') or citation)
    title = fields.get('title', '')
    if not fields:
        quoted = re.search(r'[“"]([^”"]+)[”"]', citation)
        dated = re.search(r'\((?:18|19|20)\d{2}[a-z]?\)\s*\.?\s*([^.!?]+)', citation)
        title = (quoted or dated).group(1).strip(' ,') if quoted or dated else ''
    author = fields.get('author', '').split(' and ')[0].strip()
    if not author and year and not fields:
        author = citation[:year.start()].rstrip(' (.,').split(' et al')[0]
        if quoted and quoted.start() < year.start():
            author = citation[:quoted.start()].strip(' ,')
        if len(author.split()) > 6 and ',' not in author:
            author = ''
    surname = author.split(',')[0] if ',' in author else author.split()[-1] if author else ''
    venue = fields.get('journal') or fields.get('booktitle') or ''
    if fields.get('eprint') or re.search(r'\b(?:preprint|arxiv|biorxiv|medrxiv)\b', raw, re.I):
        version = 'preprint'
    elif venue or fields.get('type') == 'article':
        version = 'published'
    else:
        version = 'unknown'
    return dict(doi=key, title=title, author=surname.strip(), year=int(year.group()[:4]) if year else None,
                venue=venue, version=version, citation=citation)


def compare(expected, candidate):
    """Return mismatched fields. Missing data is not proof of agreement."""
    conflicts = []
    if expected['doi'] and expected['doi'] != doi(candidate['doi']):
        conflicts.append('doi')
    for field in ('title', 'venue'):
        if expected[field] and candidate[field] and words(expected[field]) != words(candidate[field]):
            conflicts.append(field)
    if expected['year'] and candidate['year'] and expected['year'] != candidate['year']:
        conflicts.append('year')
    if expected['author'] and candidate['authors'] and words(expected['author']) != words(candidate['authors'][0]):
        conflicts.append('author')
    if 'unknown' not in (expected['version'], candidate['version']) and expected['version'] != candidate['version']:
        conflicts.append('version')
    return conflicts


def plausible(expected, candidate):
    if expected['doi']:
        return expected['doi'] == doi(candidate['doi'])
    return (bool(doi(candidate['doi'])) and bool(expected['year']) and expected['year'] == candidate['year']
            and bool(expected['author'] and candidate['authors'])
            and _contains(expected['title'] or expected['citation'], candidate['title']))


def header(text):
    # Never take a DOI from a paper's bibliography as its own identifier.
    return re.split(r'(?im)^\s*(?:references|bibliography|works cited|daftar pustaka)\s*:?\s*$', text[:4000])[0]


def document_keys(text):
    """Index every possible DOI and normalized title token in a document header."""
    front = header(text)
    return ({doi(m.group()) for m in _DOI.finditer(front)} - {None},
            set(words(front).split()))


def inspect_document(expected, text):
    """Classify a header independently of filenames, search rank and origin URL."""
    front = header(text)
    identifiers = {doi(m.group()) for m in _DOI.finditer(front)} - {None}
    title = expected['title']
    title_match = bool(title and _contains(front, title))
    id_match = bool(expected['doi'] and expected['doi'] in identifiers)
    conflicts = []
    if expected['doi'] and identifiers and (not id_match or len(identifiers) > 1):
        conflicts.append('doi')
    if title and not title_match:
        conflicts.append('title')
    if expected['author'] and not _contains(front, expected['author']):
        conflicts.append('author')
    years = {int(m.group()[:4]) for m in _YEAR.finditer(front[:600])}
    if expected['year'] and years and expected['year'] not in years:
        conflicts.append('year')
    if expected['version'] == 'published' and re.search(r'(?i)\b(?:preprint|arxiv:)\b', front):
        conflicts.append('version')
    # A title-only substring (e.g. an incidental mention) is insufficient.
    has_author = bool(expected['author'] and _contains(front, expected['author']))
    matched = (id_match or (title_match and has_author)) and not conflicts
    return dict(matched=matched, related=id_match or title_match, conflicts=conflicts,
                doi=next(iter(identifiers)) if len(identifiers) == 1 else None)
