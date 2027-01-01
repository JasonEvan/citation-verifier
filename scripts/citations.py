"""Extract citation markers and conservatively link them to supplied references."""
import re
from collections import defaultdict
from pathlib import Path

import bibtexparser
from identity import doi


_YEAR = r'(?:18|19|20)\d{2}[a-z]?'
_NAME = r"[A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ'’.-]*"
_AUTHORS = rf'{_NAME}(?:\s+(?:et\s+al\.|and\s+{_NAME}|&\s*{_NAME}))*'
_AUTHOR_YEAR = re.compile(rf'\b({_AUTHORS})\s*,?\s*({_YEAR})\b')
_NARRATIVE = re.compile(rf'\b({_AUTHORS})\s*\(\s*({_YEAR})(?:\s*[,;][^)]*)?\s*\)')
_PAREN = re.compile(r'\([^()\n]*\)')
_BRACKET = re.compile(r'\[([^\[\]\n]+)\]')
_NUMBERS = re.compile(r'\s*\d+(?:\s*[-–—,;]\s*\d+)*\s*')
_LATEX = re.compile(r'\\(?:cite|citet|citep|citealt|citealp|citeauthor|citeyear|autocite|parencite|textcite|footcite|supercite)\*?(?:\s*\[[^\]\n]*\]){0,2}\s*\{([^{}\n]+)\}')
_SUPER = re.compile(r'[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁽⁾,–—-]*[⁰¹²³⁴⁵⁶⁷⁸⁹])?')
_SUPER_TRANS = str.maketrans('⁰¹²³⁴⁵⁶⁷⁸⁹⁻', '0123456789-')
_HEADING = re.compile(r'^[ \t]*(?:#{1,6}[ \t]+|\\(?:section|chapter)\*?\{)?(?:references|bibliography|works cited|literature cited|daftar pustaka)[.:}# \t]*$', re.I | re.M)
_NUMBERED_REF = re.compile(r'^\s*(?:\[(\d+)\]|(\d+)[.)])\s+(.+)')
_BIBITEM = re.compile(r'^\s*\\bibitem(?:\[[^]]*\])?\{([^{}]+)\}\s*(.*)')


def _author_year(text):
    """Return a normalized first-author/year pair, when explicitly present."""
    match = re.match(rf'\s*({_NAME})\b[^\n]*?\b({_YEAR})\b', text)
    if not match:
        return None
    return match.group(1).casefold(), match.group(2).casefold()


def _year_targets(text, first_author=None):
    """Carry an author across consecutive years, never across an unknown author."""
    authors = {m.start(2): m[1].split()[0].casefold() for m in _AUTHOR_YEAR.finditer(text)}
    author = first_author
    previous = 0
    keys = []
    for year in re.finditer(rf'\b{_YEAR}\b', text):
        if year.start() in authors:
            author = authors[year.start()]
        elif not re.fullmatch(r'\s*(?:[,;]|\band\b)?\s*', text[previous:year.start()]):
            author = None
        keys.append((author or '', year[0].casefold()))
        previous = year.end()
    return keys


def _numeric_keys(value):
    """Expand only small, ascending ranges; never allocate for huge ranges."""
    keys = []
    for part in re.split(r'\s*[,;]\s*', value.strip()):
        ends = re.split(r'\s*[-–—]\s*', part)
        if any(len(end) > 9 for end in ends):
            return None
        if len(ends) == 1:
            keys.append(str(int(ends[0])))
        elif len(ends) == 2:
            first, last = map(int, ends)
            if last < first or last - first > 100:
                return None
            keys.extend(str(n) for n in range(first, last + 1))
        else:
            return None
        if len(keys) > 100:
            return None
    return keys


def inventory(blocks: list[dict], bib: Path | None = None) -> dict:
    occurrences, references, warnings = [], [], []
    body = []
    in_references = False

    def add_reference(text, location, key=None, identifier=None, author_year=None):
        ref = {'id': f'REF-{len(references) + 1:03d}', 'bibliography': text,
               'location': location, 'key': key, 'identifier': identifier or doi(text)}
        references.append(ref)
        ref['_author_year'] = author_year or _author_year(text)

    for block in blocks:
        text = block['text']
        scan = block.get('scan', text)
        heading = _HEADING.search(scan)
        if heading:
            # A PDF page or compact TXT paragraph may contain both prose and references.
            if scan[:heading.start()].strip():
                body.append(dict(block, scan=scan[:heading.start()]))
            text = text[heading.end():].strip()
            in_references = True
        elif block.get('heading') or re.match(r'^\s*(?:Appendix|Lampiran)\b', scan, re.I):
            in_references = False
        start = scan.find(r'\begin{thebibliography}')
        if start >= 0:
            if scan[:start].strip() and not in_references:
                body.append(dict(block, scan=scan[:start]))
            text = re.sub(r'^\\begin\{thebibliography\}\s*\{[^}]*\}', '', block['text'][start:])
            in_references = True
        if _BIBITEM.match(text):
            in_references = True
        if not in_references:
            body.append(block)
            continue
        entries = []
        end = r'\end{thebibliography}'
        if end in scan:
            in_references = False
            after = scan.index(end) + len(end)
            if scan[after:].strip():
                body.append(dict(block, scan=' ' * after + scan[after:]))
            text = text.partition(end)[0]
        for line in text.splitlines():
            line = line.strip()
            if not line or re.fullmatch(r'[-=]+', line) or line.startswith(r'\begin{thebibliography}'):
                continue
            if not entries or _BIBITEM.match(line) or _NUMBERED_REF.match(line) or re.match(rf'{_NAME},', line):
                entries.append(line)
            else:
                entries[-1] += ' ' + line
        for entry in entries:
            item = _BIBITEM.match(entry)
            numbered = _NUMBERED_REF.match(entry)
            key = None
            if item:
                key = item.group(1)
            elif numbered:
                key = numbered.group(1) or numbered.group(2)
            content = entry if not (item or numbered) else (item or numbered).groups()[-1]
            add_reference(entry, block['location'], key, author_year=_author_year(content))

    if bib is not None:
        with Path(bib).open(encoding='utf-8') as stream:
            database = bibtexparser.load(stream)
        for entry in database.entries:
            key = entry.get('ID')
            author = entry.get('author', '').split(' and ')[0].strip()
            surname = author.split(',')[0].strip() if ',' in author else author.split()[-1] if author else ''
            year = entry.get('year', '').strip().lower()
            ay = (surname.casefold(), year) if surname and re.fullmatch(_YEAR, year) else None
            # Preserve venue, version, pages and custom fields, not only the matching fields.
            fields = ', '.join(f'{field}={{{value}}}' for field, value in entry.items()
                               if field not in ('ID', 'ENTRYTYPE'))
            full = f"@{entry['ENTRYTYPE']}{{{key}, {fields}}}"
            add_reference(full, f'{bib}:{key}', key, entry.get('doi') or entry.get('url'), ay)
            references[-1]['fields'] = {field: entry[field] for field in
                                        ('author', 'title', 'year', 'journal', 'booktitle', 'eprint') if field in entry}
            references[-1]['fields']['type'] = entry['ENTRYTYPE']
        if not database.entries or database.comments:
            warnings.append('BibTeX may contain unparsed entries or comments; inspect the original file.')

    by_key, by_author = defaultdict(list), defaultdict(list)
    for ref in references:
        by_key[ref['key']].append(ref['id'])
        by_author[ref.pop('_author_year')].append(ref['id'])

    def targets(keys, kind):
        result = []
        for key in keys:
            if kind == 'author-year':
                candidates = by_author.get(key, [])
                label = f'{key[0]}, {key[1]}'
            else:
                candidates = by_key.get(key, [])
                label = key
            result.append({'key': label, 'candidates': candidates})
        return result

    for block in body:
        text = block['text']
        scan = block.get('scan', text)
        found = []

        def add(start, end, style, keys, kind, ambiguous=False):
            if any(start < old[1] and end > old[0] for old in found):
                return
            found.append((start, end, style, keys, kind, ambiguous))

        for match in _LATEX.finditer(scan):
            keys = [key.strip() for key in match.group(1).split(',') if key.strip()]
            if keys:
                add(match.start(), match.end(), 'latex', keys, 'key')
        for match in _NARRATIVE.finditer(scan):
            keys = _year_targets(scan[match.start(2):match.end()-1], match[1].split()[0].casefold())
            add(match.start(), match.end(), 'author-year-narrative', keys, 'author-year', len(keys) > 1)
        for match in _PAREN.finditer(scan):
            inner = match.group()[1:-1]
            if _AUTHOR_YEAR.search(inner):
                keys = _year_targets(inner)
                add(match.start(), match.end(), 'author-year-parenthetical', keys, 'author-year',
                    len(keys) > 1 or
                    bool(re.search(r'\b(?:see|cf|e\.g\.|cited in)\b', inner, re.I)))
            elif _NUMBERS.fullmatch(inner):
                keys = _numeric_keys(inner)
                if keys is None:
                    warnings.append(f"Unexpanded numeric citation at {block['location']}: {text[match.start():match.end()]}")
                    keys = [inner.strip()]
                add(match.start(), match.end(), 'vancouver', keys, 'key', True)
        for match in _BRACKET.finditer(scan):
            inner = match.group(1)
            if _NUMBERS.fullmatch(inner):
                keys = _numeric_keys(inner)
                if keys is None:
                    warnings.append(f"Unexpanded numeric citation at {block['location']}: {text[match.start():match.end()]}")
                    keys = [inner.strip()]
                add(match.start(), match.end(), 'ieee', keys, 'key')
        for start, end in block.get('superscripts', []):
            value = scan[start:end].translate(_SUPER_TRANS)
            if not _NUMBERS.fullmatch(value):
                continue
            keys = _numeric_keys(value)
            if keys is None:
                warnings.append(f"Unexpanded numeric citation at {block['location']}: {text[start:end]}")
                keys = [value]
            add(start, end, 'vancouver-superscript', keys, 'key', True)
        for match in _SUPER.finditer(scan):
            value = match.group().translate(_SUPER_TRANS)
            if not _NUMBERS.fullmatch(value):
                continue
            keys = _numeric_keys(value)
            if keys is None:
                warnings.append(f"Unexpanded numeric citation at {block['location']}: {text[match.start():match.end()]}")
                keys = [value]
            add(match.start(), match.end(), 'vancouver-superscript', keys, 'key', True)
        for start, end, style, keys, kind, ambiguous in sorted(found):
            resolved = targets(keys, kind)
            # Structural hints only: the reviewer still determines the actual scope.
            before = scan[:start].rstrip()
            scope_unclear = bool(re.search(r'[.!?]\s+\S|[;:]|\b(?:and|but|whereas|while)\b', before, re.I))
            ambiguous = ambiguous or scope_unclear or any(len(t['candidates']) != 1 for t in resolved)
            occurrences.append({'id': f'CIT-{len(occurrences) + 1:03d}',
                                'citation': text[start:end], 'statement': text,
                                'location': block['location'], 'style': style,
                                'start': start, 'end': end, 'targets': resolved,
                                'ambiguous': ambiguous})
    return {'occurrences': occurrences, 'references': references, 'warnings': warnings}
