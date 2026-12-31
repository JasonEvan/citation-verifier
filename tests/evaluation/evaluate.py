"""Offline evaluation: score independent predictions, never derive verdicts from gold."""
import argparse
import json
import random
import sqlite3
import sys
import time
import tracemalloc
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from audit import SCHEMA, digest, initialize
from evidence import anchor, search
from manuscript import extract_inventory, _load
from resolution import resolve
from verify import parser

LABELS = SCHEMA['$defs']['assessment']['properties']['verdict']['enum']
ABSTAIN = {'AMBIGUOUS', 'UNVERIFIABLE'}
FILES = ('observations.json', 'adversarial.json', 'access.json')


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def corpus():
    cases = [case for name in FILES for case in load(HERE / name)]
    if len({c['id'] for c in cases}) != len(cases):
        raise ValueError('Duplicate annotation')
    for case in cases:
        if case['verdict'] not in LABELS or not case['rationale'].strip() or not case['sources']:
            raise ValueError(f"Incomplete annotation: {case['id']}")
        for source in case['sources']:
            if source['issues']:
                valid = source['evidence'] is None
            else:
                valid = source['evidence'] and source['evidence'] in source['text']
            if not valid:
                raise ValueError(f"Invalid annotation evidence: {case['id']}")
    return cases


def marker(case):
    return '[' + ','.join(str(i + 1) for i in range(len(case['sources']))) + ']'


def packet(case):
    sources = []
    for s in case['sources']:
        body = s['text']
        document = f"DOI: {s.get('observed_doi', s['doi'])}\n\n{body}" if body else None
        sources.append(dict(bibliography=s.get('bibliography', s['doi']), document=document))
    statement = case.get('statement', case['claim'].rstrip('.') + ' ' + marker(case) + '.')
    return dict(id=case['id'], statement=statement, claim=case['claim'], sources=sources)


def export(cases, directory):
    directory.mkdir(parents=True, exist_ok=False)
    rubric = (ROOT / 'references/verification-rubric.md').read_text(encoding='utf-8').split('## Required')[0]
    prompt = (HERE / 'prompt.txt').read_text(encoding='utf-8') + rubric
    (directory / 'system.txt').write_text(prompt, encoding='utf-8')
    packets = list(map(packet, cases))
    random.Random(7).shuffle(packets)
    for i in range(0, len(packets), 8):
        (directory / f'{i // 8:02}.json').write_text(json.dumps(packets[i:i+8], ensure_ascii=False), encoding='utf-8')


def ratio(n, d):
    return n / d if d else None


def prf(tp, predicted, actual):
    return dict(precision=ratio(tp, predicted), recall=ratio(tp, actual),
                f1=ratio(2 * tp, actual + predicted), actual=actual, predicted=predicted)


def index_predictions(cases, predictions):
    allowed = {c['id'] for c in cases}
    rows = {}
    for p in predictions:
        key = p['id']
        if key not in allowed or key in rows:
            raise ValueError(f'Duplicate or unknown prediction: {key}')
        if p['verdict'] not in [*LABELS, 'SKIPPED'] or not p['reason'].strip() or not isinstance(p['quotes'], list):
            raise ValueError(f'Invalid prediction: {key}')
        rows[key] = p
    return rows


def score(cases, rows):
    matrix = {label: Counter() for label in LABELS}
    actual, predicted = Counter(), Counter()
    errors, false_support = [], []
    for case in cases:
        key, gold = case['id'], case['verdict']
        guess = rows[key]['verdict'] if key in rows else 'MISSING'
        actual[gold] += 1
        predicted[guess] += 1
        matrix[gold][guess] += 1
        if gold != guess:
            errors.append(dict(id=key, expected=gold, predicted=guess))
            if guess == 'SUPPORTED':
                false_support.append(key)
    by_class = {k: prf(matrix[k][k], predicted[k], actual[k]) for k in LABELS}
    total = len(cases)
    audited = sum(predicted[k] for k in LABELS)
    abstained = sum(predicted[k] for k in ABSTAIN)
    correct = sum(matrix[k][k] for k in LABELS if k not in ABSTAIN)
    f1s = [v['f1'] for v in by_class.values() if v['f1'] is not None]
    return dict(cases=total, accuracy=ratio(total - len(errors), total), per_class=by_class,
                macro_f1=ratio(sum(f1s), len(f1s)), confusion=matrix, errors=errors,
                false_supported_ids=false_support, non_supported=total - actual['SUPPORTED'],
                false_supported_rate=ratio(len(false_support), total - actual['SUPPORTED']),
                supported_false_discovery_rate=ratio(len(false_support), predicted['SUPPORTED']),
                silent_skips=predicted['MISSING'], skipped=predicted['SKIPPED'],
                accounting_coverage=ratio(total - predicted['MISSING'], total), audit_coverage=ratio(audited, total),
                abstention_rate=ratio(abstained, audited), non_abstained_accuracy=ratio(correct, audited - abstained))


def inspect_source(cli, folder, file, case, source, quotes, counts, failures):
    args = cli.parse_args(['init', '--workdir', str(folder), '--source', str(file), '--claim', case['claim'],
                           '--statement', packet(case)['statement'], '--citation', marker(case), '--location', 'line 1',
                           '--reference', source['doi']])
    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory = sqlite3.Row
        initialize(db, args)
        query = cli.parse_args(['search', '--workdir', str(folder), '--limit', '10', '--query', case['claim']])
        hits = search(db, query)
        if not any(h['paragraph'] == 2 and source['evidence'] in h['text'] for h in hits):
            failures['retrieval'].append(case['id'])
        else:
            counts['retrieved'] += 1
        for q in quotes:
            if type(q['paragraph']) is not int or q['paragraph'] != 2 or not isinstance(q['quote'], str) or not q['quote'].strip() or len(q['quote']) > 600:
                continue
            item = dict(passage_id=q['paragraph'], quote=q['quote'], relation='context')
            try:
                located = anchor(db, item)
            except ValueError:
                continue
            counts['accepted'] += 1
            if located['paragraph'] == 2 and q['quote'] in source['text']:
                counts['intact'] += 1
            else:
                failures['fabricated_accepted'].append(case['id'])


def pipeline(cases, rows):
    cli = parser()
    counts = Counter()
    failures = {name: [] for name in ('extraction', 'resolution', 'retrieval', 'rejected_quotes',
                                      'fabricated_accepted', 'support_without_anchors')}
    for case in cases:
        key = case['id']
        p = packet(case)
        row = rows.get(key, {})
        quotes = row.get('quotes', [])
        counts['submitted'] += len(quotes)
        before = counts['accepted']
        with TemporaryDirectory() as directory, closing(sqlite3.connect(':memory:')) as db:
            folder = Path(directory)
            papers = folder / 'papers'
            papers.mkdir()
            manuscript = folder / 'study.txt'
            lines = [p['statement'], 'References']
            for i, source in enumerate(p['sources'], 1):
                lines.append(f"[{i}] {source['bibliography']}")
                if source['document']:
                    (papers / f'{i}.txt').write_text(source['document'], encoding='utf-8')
            manuscript.write_text('\n'.join(lines), encoding='utf-8')
            extract_inventory(db, cli.parse_args(['extract', '--workdir', directory, '--manuscript', str(manuscript)]))
            inventory, _ = _load(db)
            found = inventory['occurrences']
            counts['detected'] += len(found)
            if any(o['citation'] == marker(case) and o['start'] == p['statement'].index(marker(case)) for o in found):
                counts['matched'] += 1
            else:
                failures['extraction'].append(key)
            args = cli.parse_args(['resolve', '--workdir', directory, '--papers', str(papers), '--offline'])
            records = resolve(db, inventory['references'], args)['resolutions']
            counts['references'] += max(len(records), len(case['sources']))
            for i, source in enumerate(case['sources'], 1):
                rec = records[i-1] if i <= len(records) else {}
                path = papers / f'{i}.txt'
                expected = None if source['issues'] else digest(path)
                observed = (rec.get('source') or {}).get('sha256')
                if (observed == expected and rec.get('doi') == source['doi'] and
                        set(rec.get('issues', [])) == set(source['issues'])):
                    counts['resolved'] += 1
                else:
                    failures['resolution'].append(dict(id=key, source=i, issues=rec.get('issues')))
                if source['evidence']:
                    counts['targets'] += 1
                    if expected == observed:
                        selected = [q for q in quotes if type(q.get('source')) is int and q['source'] == i]
                        inspect_source(cli, folder, path, case, source, selected, counts, failures)
        accepted = counts['accepted'] - before
        if accepted != len(quotes):
            failures['rejected_quotes'].append(key)
        if row.get('verdict') == 'SUPPORTED' and not accepted:
            failures['support_without_anchors'].append(key)
    return dict(extraction=prf(counts['matched'], counts['detected'], len(cases)),
                reference_accuracy=ratio(counts['resolved'], counts['references']),
                recall_at_10=ratio(counts['retrieved'], counts['targets']),
                accepted_quote_integrity=ratio(counts['intact'], counts['accepted']),
                quote_acceptance=ratio(counts['accepted'], counts['submitted']), counts=counts, failures=failures)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument('--export', type=Path, help='Create label-free prompt packets in a new directory')
    group.add_argument('--predictions', type=Path, help='Score a JSON array of reviewer outputs')
    cli.add_argument('--strict', action='store_true', help='Exit 1 when a release target is missed')
    args = cli.parse_args()
    cases = corpus()
    if args.export:
        export(cases, args.export)
        return
    rows = index_predictions(cases, load(args.predictions))
    start = time.perf_counter()
    tracemalloc.start()
    semantic = score(cases, rows)
    deterministic = pipeline(cases, rows)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    resources = dict(seconds=time.perf_counter() - start, peak_python_bytes=peak, network_requests=0,
                     model_tokens=None, cache_hit_rate=None)
    failures = deterministic['failures']
    gates = dict(extraction=deterministic['extraction']['f1'] >= .95,
                 resolution=deterministic['reference_accuracy'] >= .95,
                 retrieval=deterministic['recall_at_10'] >= .90,
                 quotes=deterministic['accepted_quote_integrity'] == 1 and not failures['fabricated_accepted'],
                 support_anchored=not failures['support_without_anchors'],
                 macro_f1=semantic['macro_f1'] >= .85, false_support=semantic['false_supported_rate'] <= .02,
                 accounting=semantic['accounting_coverage'] == 1, full_run=semantic['audit_coverage'] == 1)
    print(json.dumps(dict(predictions_sha256=digest(args.predictions), semantic=semantic,
                          deterministic=deterministic, resources=resources, gates=gates), indent=2))
    if args.strict and not all(gates.values()):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
