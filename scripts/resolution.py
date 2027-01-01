"""Resolve inventory entries without rewriting the cited bibliography."""
import json
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from pypdf.errors import PyPdfError

from acquisition import Cache, timestamp
from audit import digest, extract
from identity import compare, document_keys, doi, header, inspect_document, plausible, profile, words
from providers import lookup
from retrieval import FetchError


def _front(path):
    if path.suffix.lower() == '.txt':
        with path.open(encoding='utf-8-sig') as stream:
            return header(stream.read(4000))
    with closing(extract(path)) as pages:
        return header(next(pages, (None, ''))[1])


def _local_files(folder, limit, warnings):
    if not folder:
        return []
    results = []
    for path in sorted(folder.resolve().iterdir()):
        if path.is_symlink() or path.suffix.lower() not in ('.txt', '.pdf') or not path.is_file():
            continue
        try:
            if path.stat().st_size > limit:
                warnings.append(f'{path.name}: exceeds size limit')
                continue
            results.append((path, _front(path)))
        except (PyPdfError, ValueError, OSError) as exc:
            warnings.append(f'{path.name}: {type(exc).__name__}')
    return results


def _local_index(local):
    identifiers, tokens = defaultdict(set), defaultdict(set)
    for index, (_, text) in enumerate(local):
        ids, terms = document_keys(text)
        for key in ids:
            identifiers[key].add(index)
        for term in terms:
            tokens[term].add(index)
    return identifiers, tokens


def _local_hits(expected, local, index):
    identifiers, tokens = index
    candidates = set(identifiers.get(expected['doi'], ()))
    title = expected['title']
    normalized = words(title)
    if title and not normalized:
        candidates.update(range(len(local)))
    elif normalized:
        candidates.update(tokens.get(normalized.split()[0], ()))
    return [(local[i][0], local[i][1], inspect_document(expected, local[i][1]))
            for i in sorted(candidates)]


def _duplicates(profiles):
    groups = defaultdict(list)
    for rid, p in profiles.items():
        if p['doi']:
            groups[p['doi']].append(rid)
        label = words(p['title'] or p['citation'])
        if label:
            groups[(label, words(p['author']), p['year'])].append(rid)
    duplicates = defaultdict(set)
    for group in groups.values():
        for rid in group:
            duplicates[rid].update(other for other in group if other != rid)
    return duplicates


def _metadata(cache, expected, record):
    query = (expected['title'] or expected['citation'])[:500]
    if not expected['doi'] and not query:
        return []
    matches = []
    for provider in ('crossref', 'openalex'):
        cache.history.clear()
        try:
            candidates = lookup(provider, expected['doi'], query, cache.get_json)
        except FetchError as exc:
            state = 'NOT_FOUND' if exc.status == 404 else 'UNAVAILABLE'
            record['checks'][provider] = dict(status=state, error=str(exc), requests=list(cache.history))
            continue
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            record['checks'][provider] = dict(status='INVALID_RESPONSE')
            continue
        checked = []
        for candidate in candidates:
            if not all(isinstance(candidate.get(k), str) for k in ('title', 'venue')) or not all(
                    isinstance(a, str) for a in candidate['authors']):
                record['checks'][provider] = dict(status='INVALID_RESPONSE')
                break
            conflicts = compare(expected, candidate)
            eligible = plausible(expected, candidate)
            checked.append(dict(metadata=candidate, conflicts=conflicts, eligible=eligible))
            if eligible:
                matches.append(candidate)
            if expected['doi'] or eligible:
                _issues(record, conflicts)
        else:
            record['checks'][provider] = dict(status='FOUND' if checked else 'NOT_FOUND',
                                              candidates=checked, requests=list(cache.history))
    return matches


def _issues(record, conflicts):
    for field in conflicts:
        issue = {'doi': 'DOI_MISMATCH', 'version': 'VERSION_MISMATCH'}.get(field, 'METADATA_MISMATCH')
        record['issues'].add(issue)


def _resolve(ref, expected, local, local_index, duplicates, cache, args):
    record = dict(reference_id=ref['id'], checked_at=timestamp(), doi=expected['doi'],
                  version=expected['version'], status='UNRESOLVED', notice_status='NOT_CHECKED',
                  notices=[], checks={}, issues=set(), duplicates=sorted(duplicates),
                  source=None, rejected=[], warnings=[])
    issues = record['issues']
    if duplicates:
        issues.add('DUPLICATE_REFERENCE')
    # Inspect local candidates before contacting any registry. No local text is transmitted.
    local_hits = _local_hits(expected, local, local_index)
    matches = _metadata(cache, expected, record)
    identifiers = {doi(m['doi']) for m in matches}
    if len(identifiers) > 1:
        issues.add('IDENTITY_UNCONFIRMED')
        record['status'] = 'AMBIGUOUS'
    elif matches:
        record['doi'] = identifiers.pop()
        for candidate in matches:
            for notice in candidate['notices']:
                if notice not in record['notices']:
                    record['notices'].append(notice)
                    issues.add(notice['kind'])
        record['notice_status'] = 'FOUND' if record['notices'] else 'NONE_REPORTED_BY_MATCHED_PROVIDERS'
        versions = {m['version'] for m in matches} - {'unknown'}
        if len(versions) > 1:
            issues.add('VERSION_MISMATCH')
        elif versions:
            record['version'] = versions.pop()
        for field in ('title', 'year'):
            if len({words(str(m[field])) for m in matches if m[field]}) > 1:
                issues.add('METADATA_MISMATCH')
        record['status'] = 'MATCHED'
    elif record['checks'] and all(c['status'] == 'NOT_FOUND' for c in record['checks'].values()):
        issues.add('REFERENCE_NOT_FOUND')
    if not matches and any(c['status'] in ('UNAVAILABLE', 'INVALID_RESPONSE') for c in record['checks'].values()):
        record['notice_status'] = 'UNAVAILABLE'
    target = dict(expected, doi=record['doi'], version=record['version'])
    if matches:
        target['title'] = target['title'] or matches[0]['title']
        if matches[0]['authors']:
            target['author'] = target['author'] or matches[0]['authors'][0]
        # A DOI-only bibliography can be matched by the newly resolved title.
        if target != expected:
            local_hits = _local_hits(target, local, local_index)
    sources = {}
    for path, text, check in local_hits:
        if check['matched']:
            sha = digest(path)
            sources[sha] = dict(path=str(path), sha256=sha, origin='local', version='unknown', doi=check['doi'])
        elif check['related']:
            record['rejected'].append(dict(path=str(path), conflicts=check['conflicts']))
    if len(sources) > 1:
        issues.add('IDENTITY_UNCONFIRMED')
        record['status'] = 'AMBIGUOUS'
        record['warnings'].append('Multiple matching local files; isolate the intended version')
    elif sources:
        record['source'] = next(iter(sources.values()))
        if not matches:
            record['status'] = 'LOCAL_CANDIDATE'
    elif record['rejected']:
        for rejected in record['rejected']:
            _issues(record, rejected['conflicts'])
    if record['source'] and not record['doi']:
        record['doi'] = record['source']['doi']
    if issues & {'METADATA_MISMATCH', 'DOI_MISMATCH', 'VERSION_MISMATCH'}:
        record['status'] = 'CONFLICT'
    if record['status'] in ('CONFLICT', 'AMBIGUOUS'):
        record['source'] = None
    elif not record['source'] and matches:
        _acquire(record, matches, target, cache, args.download)
    if not record['source']:
        issues.add('FULL_TEXT_UNAVAILABLE')
    if record['status'] == 'UNRESOLVED':
        issues.add('IDENTITY_UNCONFIRMED')
    record['issues'] = sorted(issues)
    return record


def _acquire(record, matches, target, cache, download):
    locations = {pdf['url']: pdf for m in matches for pdf in m['pdfs']}
    for location in list(locations.values())[:3]:
        if (location['version'] in ('accepted', 'submitted') and target['version'] != 'preprint'
                or target['version'] == 'preprint' and location['version'] == 'published'):
            record['warnings'].append('Alternate manuscript version not substituted for cited publication')
            continue
        try:
            source = cache.pdf(location, download)
            if not source:
                continue
            check = inspect_document(target, _front(Path(source['path'])))
        except (ValueError, OSError, PyPdfError) as exc:
            record['warnings'].append(str(exc) if isinstance(exc, FetchError) else type(exc).__name__)
            continue
        if check['matched']:
            record['source'] = source
            return
        record['rejected'].append(dict(url=location['url'], conflicts=check['conflicts']))
    if record['rejected']:
        record['issues'].add('IDENTITY_UNCONFIRMED')
        record['status'] = 'CONFLICT'
        for rejected in record['rejected']:
            _issues(record, rejected['conflicts'])


def resolve(db, references, args):
    if (args.download or args.refresh) and not args.online:
        raise ValueError('--download and --refresh require --online')
    if not (1 <= args.max_mb <= 200 and 0 < args.timeout <= 120):
        raise ValueError('Use 1..200 MB and timeout (0,120] seconds')
    profiles = {ref['id']: profile(ref) for ref in references}
    if args.reference_id and args.reference_id not in profiles:
        raise ValueError('Unknown reference')
    if args.offset < 0 or args.limit is not None and not 1 <= args.limit <= 100:
        raise ValueError('Expected nonnegative offset and limit 1..100')
    if args.reference_id and (args.offset or args.limit):
        raise ValueError('Use either --reference-id or pagination')
    duplicates = _duplicates(profiles)
    warnings = []
    cache = Cache(db, args)
    local = _local_files(args.papers, cache.limit, warnings)
    local_index = _local_index(local)
    db.execute('CREATE TABLE IF NOT EXISTS resolutions (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
    records = []
    end = args.offset + args.limit if args.limit else None
    for ref in references[args.offset:end]:
        rid = ref['id']
        if args.reference_id and rid != args.reference_id:
            continue
        try:
            record = _resolve(ref, profiles[rid], local, local_index, duplicates[rid], cache, args)
        except (OSError, ValueError, PyPdfError) as exc:
            db.rollback()
            record = dict(reference_id=rid, checked_at=timestamp(), doi=profiles[rid]['doi'],
                          status='ERROR', notice_status='UNAVAILABLE', notices=[], checks={},
                          issues=['IDENTITY_UNCONFIRMED', 'FULL_TEXT_UNAVAILABLE'], source=None,
                          warnings=[str(exc)])
        db.execute('INSERT OR REPLACE INTO resolutions VALUES (?,?)', (rid, json.dumps(record)))
        db.commit()
        records.append(record)
    return dict(resolutions=records, warnings=warnings)


def stored(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resolutions'").fetchone():
        return {}
    return {key: json.loads(value) for key, value in db.execute('SELECT id,data FROM resolutions')}
