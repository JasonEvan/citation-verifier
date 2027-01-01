"""Inventory checkpoints. The pair database, not an exported verdict, is authoritative."""
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from tempfile import mkdtemp
from types import SimpleNamespace

from pypdf.errors import PyPdfError

from audit import SCHEMA, digest, initialize
from collective import check_link, combine, index_claims
from manuscript import _load, bind_pair
from resolution import stored
from reviews import checkpoint
from source_cache import parser_key
from workspace import create

ROOT = Path(__file__).resolve().parents[1]


def prepare(db):
    db.execute('''CREATE TABLE IF NOT EXISTS jobs (
        cid TEXT, rid TEXT, folder TEXT, policy TEXT, error TEXT, skipped TEXT,
        PRIMARY KEY(cid,rid))''')
    db.execute('CREATE TABLE IF NOT EXISTS syntheses (cid TEXT PRIMARY KEY, submission TEXT)')


def _policy():
    files = ('references/verification-rubric.md', 'references/independent-review.md',
             'schemas/audit-result.schema.json', 'scripts/semantics.py', 'scripts/reviews.py')
    return hashlib.sha256(''.join(digest(ROOT / f) for f in files).encode()).hexdigest()


def _fingerprint(policy, mode, language):
    return policy + ':' + (parser_key(mode, language if mode != 'off' else 'eng') or parser_key('off', 'eng'))


def _register(db, args, policy):
    key = args.claim_id, args.reference_id
    db.execute('INSERT OR REPLACE INTO jobs(cid,rid,folder,policy) VALUES (?,?,?,?)',
               (*key, str(args.workdir.resolve()), policy))
    db.execute('DELETE FROM syntheses WHERE cid=?', (args.claim_id,))


def start_pair(args):
    from manuscript import select_pair

    path = args.inventory.resolve() / 'audit.sqlite3'
    if path.is_symlink():
        raise ValueError('Refusing a symlinked inventory database')
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        prepare(db)
        select_pair(args)
        existing = db.execute('SELECT folder FROM jobs WHERE cid=? AND rid=?',
                              (args.claim_id, args.reference_id)).fetchone()
        if existing:
            raise ValueError('Pair already tracked; resume it or explicitly retry a stale or failed item')
        info = create(args.workdir.resolve(), initialize, args)
        _register(db, args, _fingerprint(_policy(), args.ocr, args.ocr_language))
        return info


def save_synthesis(db, combined, folders):
    prepare(db)
    cid = combined['claim_id']
    for report, folder in zip(combined['reports'], folders):
        rid = report['claim']['origin']['reference_id']
        row = db.execute('SELECT folder,policy,skipped FROM jobs WHERE cid=? AND rid=?', (cid, rid)).fetchone()
        settings = report['reference'].get('ocr', {})
        policy = _fingerprint(_policy(), settings.get('mode', 'off'), settings.get('language', 'eng'))
        if not row or row[0] != str(folder.resolve()) or row[1] != policy or row[2]:
            raise ValueError('Collective input is not the current active pair')
    db.execute('INSERT OR REPLACE INTO syntheses VALUES (?,?)', (cid, json.dumps(combined['synthesis'])))


def _item(status, reason=None, report=None, **details):
    return dict(status=status, reason=reason, report=report, **details)


class Ledger:
    def __init__(self, db):
        self.db = db
        prepare(db)
        self.version = db.execute('PRAGMA data_version').fetchone()[0]
        self.data, self.decisions = _load(db)
        self.index = index_claims(self.data, self.decisions)
        self.occurrences, self.references, self.claims = self.index
        self.resolutions = stored(db)
        self.jobs = {(r['cid'], r['rid']): r for r in db.execute('SELECT * FROM jobs')}
        self.keys = sorted(((cid, rid) for cid, c in self.claims.items() for rid in c['mappings']),
                           key=lambda k: (k[1], k[0]))
        self.hashes = {}
        self.policy = _policy()
        self.fingerprint = lru_cache(maxsize=32)(lambda mode, lang: _fingerprint(self.policy, mode, lang))

    def read_pair(self, key):
        cid, rid = key
        job = self.jobs.get(key)
        if not job:
            resolution = self.resolutions.get(rid)
            if resolution and not resolution['source']:
                return _item('BLOCKED', 'No selected paper: ' + ', '.join(resolution['issues']))
            return _item('PENDING', 'Not initialized')
        if job['skipped']:
            return _item('SKIPPED', job['skipped'])
        if job['error']:
            return _item('ERROR', job['error'])
        folder = Path(job['folder'])
        path = folder / 'audit.sqlite3'
        try:
            if folder.is_symlink() or path.is_symlink():
                raise ValueError('Refusing symlinked pair')
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute('BEGIN')
                claim, source, status, packet, report = checkpoint(db, self.hashes)
            check_link(self.index, self.data['inputs']['manuscript']['sha256'], self.resolutions,
                       cid, rid, claim, source)
            settings = source.get('ocr', {})
            if job['policy'] != self.fingerprint(settings.get('mode', 'off'), settings.get('language', 'eng')):
                raise ValueError('Parser, model or review policy changed')
            return _item(status, report=report, folder=str(folder), packet=packet)
        except (ValueError, OSError, sqlite3.Error, KeyError, TypeError, OverflowError) as exc:
            return _item('STALE', str(exc), folder=str(folder))

    def snapshot(self):
        pairs = {key: self.read_pair(key) for key in self.keys}
        syntheses = {}
        for cid, raw in self.db.execute('SELECT * FROM syntheses'):
            reports = [pairs[cid, rid]['report'] for rid in self.claims[cid]['mappings']]
            if all(reports):
                try:
                    syntheses[cid] = combine(self.data, self.decisions, cid, reports, json.loads(raw),
                                              self.resolutions, index=self.index)
                except ValueError as exc:
                    self.data['warnings'].append(f'{cid}: synthesis needs review: {exc}')
        return pairs, syntheses

    def tasks(self, pairs, syntheses):
        for oid, occurrence in self.occurrences.items():
            if oid not in self.decisions:
                yield dict(action='MAP', occurrence_id=oid, detail=occurrence)
        seen = set()
        for (cid, rid), pair in pairs.items():
            status = pair['status']
            if status in ('FINAL', 'SKIPPED'):
                continue
            if not pair.get('folder') and status in ('BLOCKED', 'PENDING'):
                if rid in seen:
                    continue
                seen.add(rid)
                record = self.resolutions.get(rid) or {}
                source = record.get('source')
                yield dict(action='ATTEST' if source else 'RESOLVE', reference_id=rid,
                           detail=dict(reference=self.references[rid], source=source, issues=record.get('issues', [])))
                continue
            task = dict(action='ASSESS' if status == 'PENDING' else status, claim_id=cid, reference_id=rid,
                        folder=pair.get('folder'), packet=pair.get('packet'), reason=pair['reason'])
            yield task
        for cid, claim in self.claims.items():
            refs = claim['mappings']
            if len(refs) > 1 and cid not in syntheses and all(pairs[cid, r]['report'] for r in refs):
                yield dict(action='SYNTHESIZE', claim_id=cid, detail=[pairs[cid, r]['folder'] for r in refs])

    def skip(self, args):
        key = args.claim_id, args.reference_id
        if key not in self.keys:
            raise ValueError('Unknown pair')
        if args.restore:
            if key not in self.jobs or not self.jobs[key]['skipped']:
                raise ValueError('Pair is not skipped')
            self.db.execute('DELETE FROM jobs WHERE cid=? AND rid=? AND folder IS NULL AND error IS NULL', key)
            self.db.execute('UPDATE jobs SET skipped=NULL WHERE cid=? AND rid=?', key)
        else:
            if not args.reason.strip() or self.read_pair(key)['status'] in ('FINAL', 'SKIPPED'):
                raise ValueError('Skip requires a reason and an unfinished pair')
            self.db.execute('''INSERT INTO jobs(cid,rid,skipped) VALUES (?,?,?)
                ON CONFLICT(cid,rid) DO UPDATE SET skipped=excluded.skipped''', (*key, args.reason))
        self.db.execute('DELETE FROM syntheses WHERE cid=?', (key[0],))
        return dict(claim_id=key[0], reference_id=key[1], skipped=not args.restore)

    def batch(self, args):
        if not 1 <= args.limit <= 100 or not 1 <= args.max_mb <= 200:
            raise ValueError('Use limit 1..100 and max-mb 1..200')
        approvals = json.loads(args.input.read_text(encoding='utf-8'))
        if not isinstance(approvals, dict) or not approvals or not approvals.keys() <= self.references.keys():
            raise ValueError('Expected attestations keyed by inventory reference IDs')
        root = args.workdir.resolve() / 'pairs'
        root.mkdir(mode=0o700, exist_ok=True)
        if root.is_symlink():
            raise ValueError('Refusing symlinked pairs directory')
        items = []
        for key in self.keys:
            cid, rid = key
            if rid not in approvals:
                continue
            if key in self.jobs:
                if not args.retry or self.read_pair(key)['status'] not in ('ERROR', 'STALE'):
                    continue
            if len(items) == args.limit:
                break
            self.db.execute('BEGIN IMMEDIATE')
            if self.db.execute('PRAGMA data_version').fetchone()[0] != self.version:
                raise ValueError('Inventory changed during batch; resume from saved checkpoints')
            self.db.execute('SAVEPOINT item')
            try:
                item = self._create(args, root, key, approvals[rid])
            except (OSError, ValueError, PyPdfError, sqlite3.Error, OverflowError) as exc:
                self.db.execute('ROLLBACK TO item')
                self.db.execute('INSERT OR REPLACE INTO jobs(cid,rid,error) VALUES (?,?,?)', (*key, str(exc)))
                item = dict(status='ERROR', reason=str(exc))
            self.db.commit()
            items.append(dict(claim_id=cid, reference_id=rid, **item))
        return dict(items=items, initialized=sum(x['status'] == 'READY' for x in items),
                    errors=sum(x['status'] == 'ERROR' for x in items))

    def _create(self, args, root, key, attestation):
        cid, rid = key
        resolution = self.resolutions.get(rid)
        if not resolution or not resolution['source']:
            raise ValueError('Resolve a local source first')
        source = resolution['source']
        if not isinstance(attestation, dict) or attestation.get('sha256') != source['sha256']:
            raise ValueError('Attestation must match the resolved file SHA-256')
        for field in ('access', 'identity'):
            if attestation.get(field) not in SCHEMA['$defs']['reference']['properties'][field]['enum']:
                raise ValueError(f'Expected reviewer attestation: {field}')
        if Path(source['path']).stat().st_size > args.max_mb * 1024 * 1024:
            raise ValueError('Source exceeds --max-mb')
        claim = self.claims[cid]
        oid = claim['mappings'][rid][0]
        pair = SimpleNamespace(inventory=args.workdir, claim_id=cid, occurrence_id=oid, reference_id=rid,
                               identity=attestation['identity'], access=attestation['access'], source=None,
                               ocr=args.ocr, ocr_language=args.ocr_language)
        bind_pair(pair, self.data, claim, self.occurrences[oid], self.references[rid], resolution)
        if pair.ocr == 'auto' and pair.source.suffix.lower() == '.txt':
            pair.ocr = 'off'
        pair.workdir = Path(mkdtemp(dir=root, prefix=f'{cid}-{rid}-'))
        info = create(pair.workdir, initialize, pair)
        _register(self.db, pair, self.fingerprint(pair.ocr, pair.ocr_language))
        return dict(status='READY', folder=str(pair.workdir), cache_hit=info.get('cache_hit', False))


def run_inventory(db, args):
    if args.command != 'batch':
        db.execute('BEGIN IMMEDIATE' if args.command == 'skip-pair' else 'BEGIN')
    ledger = Ledger(db)
    if args.command == 'batch':
        return ledger.batch(args)
    if args.command == 'skip-pair':
        return ledger.skip(args)
    pairs, syntheses = ledger.snapshot()
    if args.command == 'report':
        from manuscript_report import build
        blocks = (json.loads(row[0]) for row in db.execute('SELECT data FROM blocks ORDER BY rowid'))
        return build(ledger.data, ledger.decisions, ledger.resolutions, pairs, syntheses, blocks=blocks)
    if not 1 <= args.limit <= 100 or args.offset < 0 or args.max_chars < 512:
        raise ValueError('Use limit 1..100, nonnegative offset and at least 512 characters')
    items = []
    result = dict(items=items, total=0, next_offset=None,
                  pair_counts=dict(Counter(p['status'] for p in pairs.values())))
    budget = args.max_chars - 320
    for task in ledger.tasks(pairs, syntheses):
        if args.action and task['action'] != args.action:
            continue
        result['total'] += 1
        if result['total'] <= args.offset or len(items) == args.limit or result['next_offset'] is not None:
            continue
        size = len(json.dumps(task, ensure_ascii=False)) + 2
        if size > budget and not items:
            task = {k: v for k, v in task.items() if k in ('action', 'claim_id', 'reference_id', 'occurrence_id')}
            task['detail_omitted'] = True
            size = len(json.dumps(task)) + 2
        if size > budget:
            result['next_offset'] = args.offset + len(items)
            continue
        items.append(task)
        budget -= size
    if args.offset + len(items) < result['total']:
        result['next_offset'] = args.offset + len(items)
    return result
