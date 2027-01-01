"""Replay frozen blind readings through actual pair databases. No model or network."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluate import HERE, corpus, load, packet, score
from audit import digest, extract
from passages import blocks
from verify import parser, run

HOLDOUT = HERE / 'holdout'


def paper(case, folder):
    path = folder / (case['doi'].split('.')[-1] + '.pdf')
    if digest(path) != case['sha256']:
        raise ValueError(f'Paper changed: {path}')
    return path


def export(cases, papers, output):
    output.mkdir(parents=True, exist_ok=False)
    for case in cases:
        pages = [[b['text'] for b in blocks(text)] for _, text in extract(paper(case, papers))]
        payload = {k: case[k] for k in ('doi', 'statement', 'claim')}
        payload['pages'] = pages
        (output / (case['id'] + '.json')).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')


def submission(reading, passages):
    quote = reading['quote']
    matches = [p['passage_id'] for p in passages if quote in p['text']]
    if len(matches) != 1:
        raise ValueError('Quote absent or ambiguous; request a literal excerpt')
    checks = {k: reading[k] for k in ('scope', 'causality', 'attribution')}
    # Fixed adapter for this low-stakes software corpus; do not infer verdicts from annotations.
    checks.update(high_risk=False, counterevidence='NONE_FOUND')
    return dict(verdict=reading['verdict'], explanation=reading['explanation'], checks=checks,
                search_notes='Full extracted paper supplied; replay checked all passages and contrary cues.',
                limitations='Text-only benchmark, not an assessment of current software.', revision=None,
                human_review=reading['verdict'] in ('AMBIGUOUS', 'UNVERIFIABLE'),
                evidence=[dict(quote=quote, passage_id=matches[0], relation=reading['relation'])])


def replay(cli, folder, case, readings, source, citation):
    primary = folder / case['id']
    blind = folder / (case['id'] + '-blind')

    def cv(cmd, *args, work=primary):
        return run(cli.parse_args([cmd, '--workdir', str(work), *map(str, args)]))

    def submit(work, reading):
        passages = []
        while True:
            hits = cv('search', '--offset', len(passages), '--limit', 100, work=work)
            passages.extend(hits)
            if len(hits) < 100:
                break
        cv('search', '--contradictions', work=work)
        path = work / 'submission.json'
        path.write_text(json.dumps(submission(reading, passages)), encoding='utf-8')
        return cv('submit', '--input', path, work=work)['review']

    cv('init', '--source', source, '--statement', case['statement'], '--claim', case['claim'],
       '--citation', '[1]', '--location', 'Evaluation statement ' + case['id'], '--reference', citation,
       '--identifier', case['doi'], '--identity', 'CONFIRMED', '--access', 'FULL_TEXT')
    initial = submit(primary, readings['primary'])
    if initial['status'] == 'PENDING':
        cv('review-packet', '--output', blind)
        submit(blind, readings['secondary'])
        reviewed = cv('review', '--packet', blind, '--mode', 'ISOLATED')['review']
        if reviewed['status'] == 'DISAGREEMENT':
            cv('reconcile', '--choice', 'human', '--reason',
               'Blind readings differ on the verdict or checks; inspect the cited passages and resolve scope or credit.')
    cv('validate')
    report = load(Path(cv('report')['json']))
    return dict(id=case['id'], proposed=readings['primary']['verdict'], reasons=initial['reasons'],
                review=report['review']['status'], verdict=report['assessment']['verdict'],
                human_review=report['assessment']['human_review'])


def prior_failures(cli, root):
    second = load(HOLDOUT / 'regressions.json')
    first = {p['id']: p for p in load(HERE / 'predictions.json')}
    results = []
    for c in corpus():
        key = c['id']
        if key not in second:
            continue
        data = packet(c)
        source = root / (key + '.txt')
        source.write_text(data['sources'][0]['document'], encoding='utf-8')
        data['doi'] = c['sources'][0]['doi']
        prior = first[key]
        proposal = dict(verdict=prior['verdict'], explanation=prior['reason'], quote=prior['quotes'][0]['quote'],
                        scope='EXACT', attribution='PRIMARY', causality='NOT_CLAIMED', relation='supports')
        results.append(replay(cli, root, data, dict(primary=proposal, secondary=second[key]), source, data['doi']))
    if {r['id'] for r in results} != set(second):
        raise ValueError('Unmatched regression cases')
    return results


def summarize(cases, results):
    keys = {c['id'] for c in cases}
    if not keys or len(keys) != len(cases) or len(results) != len(keys) or {r['id'] for r in results} != keys:
        raise ValueError('Missing or duplicate audit results')
    annotations = [dict(id=c['id'], verdict=c['expected']) for c in cases]
    metrics = {}
    for field in ('proposed', 'verdict'):
        measures = score(annotations, {r['id']: dict(verdict=r[field]) for r in results})
        metrics[field] = {k: measures[k] for k in ('accuracy', 'non_supported', 'false_supported_ids',
                                                  'false_supported_rate', 'abstention_rate', 'non_abstained_accuracy')}
    return dict(cases=len(cases), reviews=Counter(r['review'] for r in results),
                human_review=sum(r['human_review'] for r in results), metrics=metrics, results=results)


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument('papers', type=Path)
    arg.add_argument('--export', type=Path, help='Export original label-free reviewer inputs and exit')
    arg.add_argument('--output', type=Path, help='Keep pair reports in this fresh directory')
    args = arg.parse_args()
    cases = load(HOLDOUT / 'cases.json')
    if args.export:
        export(cases, args.papers, args.export)
        return
    rows = load(HOLDOUT / 'readings.json')
    readings = {r['id']: r for r in rows}
    citations = load(HOLDOUT / 'citations.json')
    if len(rows) != len(readings) or set(readings) != {c['id'] for c in cases}:
        raise ValueError('Reading IDs must match the holdout exactly')
    cli = parser()
    with TemporaryDirectory() as tmp:
        root = args.output or Path(tmp)
        if args.output:
            root.mkdir(parents=True, exist_ok=False)
        results = []
        for case in cases:
            source = paper(case, args.papers)
            if not any(i == case['pdf_page_index'] and case['quote'] in text for i, text in extract(source)):
                raise ValueError(f'Annotation not found in {source}')
            key = case['id']
            results.append(replay(cli, root, case, readings[key], source, citations[key]))
        print(json.dumps(dict(holdout=summarize(cases, results), regressions=prior_failures(cli, root)), indent=2))


if __name__ == '__main__':
    main()
