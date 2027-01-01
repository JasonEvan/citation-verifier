"""Local manuscript inventory. A decision accounts for one marker, not one paper."""
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from jsonschema import Draft202012Validator

from audit import digest
from resolution import resolve, stored


DECISIONS = Draft202012Validator(json.loads(
    (Path(__file__).resolve().parents[1] / 'schemas/claims.schema.json').read_text(encoding='utf-8')))


def _inputs(args):
    paths = {'manuscript': args.manuscript}
    if args.bib:
        paths['bib'] = args.bib
    return {name: {'path': str(path.resolve()), 'sha256': digest(path)} for name, path in paths.items()}


def extract_inventory(db, args):
    from documents import read_blocks
    from citations import inventory

    inputs = _inputs(args)
    blocks = read_blocks(args.manuscript)
    if not any(block['text'].strip() for block in blocks):
        raise ValueError('No readable manuscript text; inspect the original or use OCR')
    data = inventory(blocks, args.bib)
    data['inputs'] = inputs
    data['warnings'].extend(block['warning'] for block in blocks if block.get('warning'))
    if not data['occurrences']:
        data['warnings'].append('No candidates detected. Check the original before concluding there are no citations.')
    db.execute('BEGIN IMMEDIATE')
    db.execute('CREATE TABLE manuscript (snapshot TEXT NOT NULL)')
    db.execute('CREATE TABLE blocks (data TEXT NOT NULL)')
    db.execute('CREATE TABLE decisions (occurrence_id TEXT PRIMARY KEY, data TEXT NOT NULL)')
    db.executemany('INSERT INTO blocks VALUES (?)', ((json.dumps({'text': b['text'], 'location': b['location']}),)
                                                     for b in blocks))
    _save_snapshot(db, data)
    return _summary(data, {})


def _save_snapshot(db, data):
    db.execute('INSERT OR REPLACE INTO manuscript(rowid,snapshot) VALUES (1,?)', (json.dumps(data),))


def _load(db):
    data = json.loads(db.execute('SELECT snapshot FROM manuscript').fetchone()[0])
    for name, info in data['inputs'].items():
        if digest(Path(info['path'])) != info['sha256']:
            raise ValueError(f'{name} changed since extraction; use a new workdir')
    decisions = {key: json.loads(value) for key, value in db.execute('SELECT * FROM decisions')}
    return data, decisions


def _summary(data, decisions):
    occurrences = data['occurrences']
    pending = [o['id'] for o in occurrences if o['id'] not in decisions]
    counts = Counter(d['status'] for d in decisions.values())
    claims = [c for d in decisions.values() for c in d.get('claims', [])]
    return dict(scope='manuscript inventory only; evidence not verified',
                bibliography_entries=len(data['references']), candidates=len(occurrences),
                citation_occurrences=len(decisions) - counts['NOT_CITATION'],
                styles=dict(Counter(o['style'] for o in occurrences)),
                dispositions=dict(counts), pending=pending,
                atomic_claims=len({c['id'] for c in claims}),
                claim_reference_pairs=len({(c['id'], ref) for c in claims for ref in c['reference_ids']}),
                cited_references=len({ref for c in claims for ref in c['reference_ids']}),
                accounted=bool(occurrences) and not pending,
                unresolved=counts['AMBIGUOUS'] + counts['UNRESOLVED'] + counts['SKIPPED'],
                warnings=data['warnings'])


def _validate(data, decisions):
    occurrences = {o['id']: o for o in data['occurrences']}
    refs = {r['id'] for r in data['references']}
    atomic = {}
    for key, decision in decisions.items():
        if key not in occurrences:
            raise ValueError(f'Unknown occurrence {key}')
        if decision['status'] != 'MAPPED':
            continue
        occurrence = occurrences[key]
        groups = [set(target['candidates']) for target in occurrence['targets']]
        if not groups or not all(groups):
            raise ValueError(f'{key}: missing mapping; mark UNRESOLVED or AMBIGUOUS')
        if (occurrence['ambiguous'] or any(len(group) > 1 for group in groups)) and not decision.get('reason'):
            raise ValueError(f'{key}: explain how ambiguity was resolved or mark AMBIGUOUS')
        used = set()
        local_ids = set()
        for claim in decision['claims']:
            cid = claim['id']
            if cid in local_ids or atomic.setdefault(cid, claim['atomic']) != claim['atomic']:
                raise ValueError(f'{key}: duplicate or inconsistent claim {cid}')
            local_ids.add(cid)
            used.update(claim['reference_ids'])
        if not used <= refs or not used <= set.union(*groups) or any(len(group & used) != 1 for group in groups):
            raise ValueError(f'{key}: select exactly one candidate per cited target across its claims')


def _submit(db, data, decisions, path):
    batch = json.loads(path.read_text(encoding='utf-8'))
    error = next(DECISIONS.iter_errors(batch), None)
    if error:
        raise ValueError(f'{error.json_path}: {error.message}')
    changes = {d['occurrence_id']: d for d in batch}
    if len(changes) != len(batch):
        raise ValueError('Duplicate occurrence in batch')
    for key, decision in changes.items():
        if key in decisions and decisions[key]['status'] == 'MAPPED' and decisions[key] != decision:
            raise ValueError(f'{key}: cannot replace mapped claims; use a fresh inventory')
    decisions.update(changes)
    _validate(data, decisions)
    db.executemany('INSERT OR REPLACE INTO decisions VALUES (?,?)',
                   ((key, json.dumps(d)) for key, d in changes.items()))


def _block(db, block_id):
    row = db.execute('SELECT data FROM blocks WHERE rowid=?', (block_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown block')
    return json.loads(row[0])


def _add_candidate(db, data, args):
    block = _block(db, args.block)
    text = block['text']
    start, end = args.start, args.start + len(args.citation)
    if start < 0 or not args.citation.strip() or text[start:end] != args.citation:
        raise ValueError('Marker must exactly match the block at the supplied offset')
    if any(o['location'] == block['location'] and o['statement'] == text and o['start'] < end and start < o['end']
           for o in data['occurrences']):
        raise ValueError('Overlapping candidate already inventoried')
    refs = args.reference_id or []
    if not set(refs) <= {r['id'] for r in data['references']}:
        raise ValueError('Unknown reference')
    occurrence = dict(id=f"CIT-{len(data['occurrences']) + 1:03d}", citation=args.citation,
                      statement=text, location=block['location'], style='manual', start=start, end=end,
                      ambiguous=True, targets=[dict(key=r, candidates=[r]) for r in refs])
    data['occurrences'].append(occurrence)
    _save_snapshot(db, data)
    return occurrence


def collective_review(db, args):
    from collective import combine
    from reviews import finalized

    data, decisions = _load(db)
    _validate(data, decisions)
    reports = []
    for folder in args.pair:
        uri = (folder.resolve() / 'audit.sqlite3').as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as pair:
            pair.row_factory = sqlite3.Row
            pair.execute('BEGIN')
            reports.append(finalized(pair))
    synthesis = json.loads(args.input.read_text(encoding='utf-8'))
    return combine(data, decisions, args.claim_id, reports, synthesis, stored(db))


def review_inventory(db, args):
    if args.command in ('claims', 'add-citation'):
        db.execute('BEGIN IMMEDIATE')
    data, decisions = _load(db)
    if args.command == 'resolve':
        result = resolve(db, data['references'], args)
        if not args.summary_only:
            return result
        records = result['resolutions']
        return dict(processed=len(records), statuses=dict(Counter(r['status'] for r in records)),
                    issues=dict(Counter(issue for r in records for issue in r['issues'])),
                    warnings=result['warnings'])
    if args.command == 'add-citation':
        return _add_candidate(db, data, args)
    if args.command == 'claims':
        _submit(db, data, decisions, args.input)
    summary = _summary(data, decisions)
    if args.command == 'validate':
        _validate(data, decisions)
        if not summary['accounted']:
            raise ValueError(f"Incomplete inventory: {len(summary['pending'])} pending or no candidates detected")
    if args.command != 'inventory':
        return summary
    if args.offset < 0 or args.limit is not None and args.limit < 1:
        raise ValueError('Expected nonnegative offset and positive limit')
    output = {'inputs': data['inputs'], 'summary': summary}
    if args.section == 'blocks':
        rows = db.execute('SELECT rowid, data FROM blocks ORDER BY rowid LIMIT ? OFFSET ?',
                          (args.limit or 20, args.offset))
        output['blocks'] = [dict(block_id=i, **json.loads(text)) for i, text in rows]
    else:
        for section in ('occurrences', 'references'):
            if args.section in (section, 'all'):
                end = args.offset + args.limit if args.limit else None
                output[section] = data[section][args.offset:end]
        if output.get('references'):
            records = stored(db)
            for ref in output['references']:
                ref['resolution'] = records.get(ref['id'])
        for occurrence in output.get('occurrences', []):
            occurrence['decision'] = decisions.get(occurrence['id'])
    return output


def select_pair(args):
    path = args.inventory.resolve() / 'audit.sqlite3'
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        data, decisions = _load(db)
        resolution = stored(db).get(args.reference_id)
    _validate(data, decisions)
    claims = decisions.get(args.occurrence_id, {}).get('claims', [])
    selected = next((c for c in claims if c['id'] == args.claim_id and args.reference_id in c['reference_ids']), None)
    if not selected:
        raise ValueError('No mapped claim/reference pair for this occurrence')
    occurrence = next(o for o in data['occurrences'] if o['id'] == args.occurrence_id)
    ref = next(r for r in data['references'] if r['id'] == args.reference_id)
    bind_pair(args, data, selected, occurrence, ref, resolution)


def bind_pair(args, data, selected, occurrence, ref, resolution):
    args.claim = selected['atomic']
    args.statement, args.citation, args.location = (occurrence[k] for k in ('statement', 'citation', 'location'))
    args.reference, args.identifier = ref['bibliography'], ref['identifier']
    if resolution:
        if resolution['status'] in ('CONFLICT', 'AMBIGUOUS'):
            raise ValueError('Resolve reference conflict before auditing this pair')
        selected_source = resolution['source']
        if selected_source:
            args.source = args.source or Path(selected_source['path'])
            if digest(args.source) != selected_source['sha256']:
                raise ValueError('Source differs from resolved paper; resolve again')
        elif args.source:
            raise ValueError('No matching paper; rerun resolve with --papers before auditing')
        args.identifier = resolution['doi'] or args.identifier
        args.resolution = resolution
    if not args.source:
        raise ValueError('No local paper; specify --source or resolve with --papers')
    args.origin = dict(manuscript_sha256=data['inputs']['manuscript']['sha256'],
                       occurrence_id=args.occurrence_id, reference_id=args.reference_id)
