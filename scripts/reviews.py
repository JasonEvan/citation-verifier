"""Review state belongs to the pair, never to the reviewer's JSON input."""
import json
import secrets
import sqlite3
from contextlib import closing

import cleanup
from audit import check, inspect_audit, result
from evidence import prepare


def _state(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_state'").fetchone():
        return {}
    return json.loads(db.execute('SELECT data FROM review_state').fetchone()[0])


def _save(db, state):
    db.execute('CREATE TABLE IF NOT EXISTS review_state (data TEXT)')
    db.execute('INSERT OR REPLACE INTO review_state(rowid,data) VALUES (1,?)', (json.dumps(state),))


def _packet(db, output, claim, source, token):
    # Never clone the database: deleted rows, the first verdict and search terms must not leak.
    cleanup.mkdir(output, fresh=True)
    path = output / 'audit.sqlite3'
    path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path)) as target, target:
        target.execute('BEGIN')
        target.execute('CREATE TABLE audit (claim TEXT, reference TEXT, assessment TEXT)')
        target.execute('INSERT INTO audit VALUES (?,?,NULL)', (json.dumps(claim), json.dumps(source)))
        target.execute('CREATE VIRTUAL TABLE passages USING fts5(text, pdf_page_index UNINDEXED, paragraph UNINDEXED)')
        prepare(target)
        target.executemany('INSERT INTO passages(rowid,text,pdf_page_index,paragraph) VALUES (?,?,?,?)',
                           db.execute('SELECT rowid,* FROM passages'))
        target.executemany('INSERT INTO locations VALUES (?,?,?,?,?)', db.execute('SELECT * FROM locations'))
        _save(target, dict(packet=True, token=token))
    cleanup.register(path, 'database')


def _import(db, args, state, claim, source):
    path = args.packet.resolve() / 'audit.sqlite3'
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as other:
        other.row_factory = sqlite3.Row
        other.execute('BEGIN')
        if _state(other) != dict(packet=True, token=state.get('token')):
            raise ValueError('Review packet does not belong to this audit')
        other_claim, other_source, secondary = inspect_audit(other)
        if other_claim != claim or other_source != source or not secondary:
            raise ValueError('Incomplete review or different claim/source')
        result(other, claim, source, secondary, reviewer=True)
        db.executemany('INSERT OR IGNORE INTO page_views VALUES (?,?,?)', other.execute('SELECT * FROM page_views'))
    # Re-anchor to the primary index even if the packet was modified.
    result(db, claim, source, secondary, check_search=False)
    state.update(secondary=secondary, mode=args.mode)


def _status(state, primary, reasons):
    if state.get('packet'):
        return 'REVIEW_SUBMITTED' if primary else 'BLIND_PACKET'
    if not primary:
        return 'AWAITING_ASSESSMENT'
    if 'choice' in state:
        return 'HUMAN_REVIEW_REQUIRED' if state['choice'] == 'human' else 'RESOLVED'
    if 'secondary' in state:
        other = state['secondary']
        if primary['verdict'] != other['verdict'] or primary['checks'] != other['checks']:
            return 'DISAGREEMENT'
        return 'AGREED'
    return 'PENDING' if reasons or state.get('token') else 'NOT_REQUIRED'


def _details(state, primary, reasons):
    info = dict(status=_status(state, primary, reasons), reasons=reasons)
    for key in ('mode', 'choice', 'rationale', 'secondary', 'packet_path'):
        if key in state:
            info[key] = state[key]
    return info


def checkpoint(db, hashes):
    """Read the live pair transaction, not an old exported report."""
    claim, source, primary = inspect_audit(db, hashes)
    state = _state(db)
    if state.get('packet'):
        raise ValueError('A blind review packet cannot replace the primary audit')
    if not primary:
        return claim, source, 'PENDING', None, None
    if state.get('secondary') and _status(state, primary, []) == 'DISAGREEMENT':
        return claim, source, 'CONFLICT', None, None
    first = None
    if not state.get('secondary') and 'choice' not in state:
        first = result(db, claim, source, primary)
        if first['review']['reasons'] or state.get('token'):
            return claim, source, 'REVIEW', state.get('packet_path'), None
    return claim, source, 'FINAL', None, _final(db, claim, source, primary, state, first)


def finalized(db):
    claim, source, primary = inspect_audit(db)
    return _final(db, claim, source, primary, _state(db))


def _final(db, claim, source, primary, state, first=None):
    if not primary:
        raise ValueError('No assessment submitted')
    first = first or result(db, claim, source, primary)
    info = _details(state, primary, first['review']['reasons'])
    if info['status'] not in ('NOT_REQUIRED', 'AGREED', 'RESOLVED', 'HUMAN_REVIEW_REQUIRED'):
        raise ValueError(f"Review {info['status']}: complete the review or escalate before finalization")
    report = first
    if 'secondary' in state:
        second = result(db, claim, source, state['secondary'], check_search=False)
        info['secondary_anchors'] = second['anchors']
        if state.get('choice') == 'second':
            report = second
    if state:
        info.pop('packet_path', None)
        info.update(primary=primary, primary_anchors=first['anchors'])
    effective = dict(report['assessment'])
    if state.get('choice') == 'human':
        effective.update(verdict='UNVERIFIABLE' if 'secondary' not in state else 'AMBIGUOUS',
                         explanation=state['rationale'], revision=None, human_review=True,
                         evidence=[], checks=dict(primary['checks'], scope='UNCLEAR', counterevidence='UNRESOLVED'))
        report['anchors'] = []
    elif state.get('secondary'):
        effective['human_review'] = (primary['human_review'] or state['secondary']['human_review']
                                     or state['mode'] == 'NON_ISOLATED' or info['status'] == 'RESOLVED')
    report.update(review=info, assessment=effective)
    check(report)
    return report


def handle(db, args, claim, source, primary):
    state = _state(db)
    if args.command == 'submit':
        if primary is not None:
            raise ValueError('Already assessed; use a fresh workdir for a new review')
        primary = json.loads(args.input.read_text(encoding='utf-8'))
        first = result(db, claim, source, primary, reviewer=bool(state.get('packet')))
        db.execute('UPDATE audit SET assessment=?', (json.dumps(primary),))
    elif args.command in ('report', 'validate'):
        return _final(db, claim, source, primary, state)
    else:
        first = result(db, claim, source, primary) if primary is not None else None
    reasons = first['review']['reasons'] if first else []
    status = _status(state, primary, reasons)
    if args.command == 'status':
        effective = primary
        if 'choice' in state:
            effective = _final(db, claim, source, primary, state, first)['assessment']
        return dict(claim=claim, reference=source, assessment=effective, review=_details(state, primary, reasons))
    if args.command == 'review-packet':
        if state or status != 'PENDING':
            raise ValueError('Expected a pending primary assessment without an existing packet')
        state['token'] = secrets.token_hex(16)
        state['packet_path'] = str(args.output.resolve())
        _packet(db, args.output, claim, source, state['token'])
        _save(db, state)
        return dict(packet=str(args.output.resolve()))
    if args.command == 'review':
        if not state.get('token') or status != 'PENDING':
            raise ValueError('Expected outstanding review packet')
        _import(db, args, state, claim, source)
        _save(db, state)
    if args.command == 'reconcile':
        if status != 'DISAGREEMENT' and not (status == 'PENDING' and args.choice == 'human'):
            raise ValueError('Reconcile a disagreement, or escalate a pending review to a human')
        if not args.reason.strip():
            raise ValueError('Explain the reconciliation or escalation')
        state.update(choice=args.choice, rationale=args.reason)
        _save(db, state)
    return dict(primary_verdict=primary['verdict'], review=_details(state, primary, reasons))
