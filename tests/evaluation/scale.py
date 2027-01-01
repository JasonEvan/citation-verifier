"""Exercise the real inventory CLI on reproducible local-only manuscripts."""
import argparse
import csv
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from verify import parser, run


def measure(size, batch_limit, budget):
    with TemporaryDirectory(prefix='citation-scale-') as tmp:
        root = Path(tmp).resolve()
        papers = root / 'papers'
        papers.mkdir()
        manuscript = root / 'manuscript.txt'
        manuscript.write_text(
            '\n\n'.join(f'Finding {i} was observed [{i}].' for i in range(1, size + 1))
            + '\n\nReferences\n'
            + '\n'.join(f'[{i}] 10.5555/scale{i}' for i in range(1, size + 1)), encoding='utf-8')
        for i in range(1, size + 1):
            (papers / f'{i:04}.txt').write_text(
                f'DOI: 10.5555/scale{i}\n\nFinding {i} was observed.', encoding='utf-8')
        cli = parser()
        timings, contexts = {}, {}

        def invoke(command, *args):
            start = time.perf_counter()
            result = run(cli.parse_args([command, '--workdir', str(root / 'inventory'), *map(str, args)]))
            timings[command] = timings.get(command, 0) + time.perf_counter() - start
            contexts[command] = max(contexts.get(command, 0), len(json.dumps(result, ensure_ascii=False)))
            return result

        invoke('extract', '--manuscript', manuscript)
        decisions = [dict(occurrence_id=f'CIT-{i:03}', status='MAPPED', claims=[
            dict(id=f'CLM-{i:03}', atomic=f'Finding {i} was observed.', reference_ids=[f'REF-{i:03}'])])
            for i in range(1, size + 1)]
        submission = root / 'submission.json'
        submission.write_text(json.dumps(decisions), encoding='utf-8')
        invoke('claims', '--input', submission)
        approvals = {}
        for offset in range(0, size, 100):
            result = invoke('resolve', '--offline', '--papers', papers, '--offset', offset, '--limit', 100)
            for record in result['resolutions']:
                i = int(record['reference_id'].split('-')[1])
                assert record['doi'] == f'10.5555/scale{i}'
                assert Path(record['source']['path']) == papers / f'{i:04}.txt'
                approvals[record['reference_id']] = dict(sha256=record['source']['sha256'],
                                                         identity='CONFIRMED', access='FULL_TEXT')
        assert len(approvals) == size
        submission.write_text(json.dumps(approvals), encoding='utf-8')
        initialized = set()
        while len(initialized) < size:
            batch = invoke('batch', '--input', submission, '--limit', batch_limit)
            assert batch['initialized'] == min(batch_limit, size - len(initialized)) and not batch['errors']
            keys = {(x['claim_id'], x['reference_id']) for x in batch['items']}
            assert len(keys) == batch['initialized'] and not initialized & keys
            assert all(cid.replace('CLM-', '') == rid.replace('REF-', '') for cid, rid in keys)
            initialized.update(keys)
        assert not invoke('batch', '--input', submission, '--limit', batch_limit)['items']
        seen, offset = [], 0
        while True:
            page = invoke('next', '--limit', 100, '--max-chars', budget, '--offset', offset)
            assert len(json.dumps(page, ensure_ascii=False)) <= budget
            seen.extend(page['items'])
            if page['next_offset'] is None:
                break
            assert page['next_offset'] > offset
            offset = page['next_offset']
        assert len(seen) == size
        assert {item['reference_id'] for item in seen} == set(approvals)
        for item in seen:
            assert item['action'] == 'ASSESS' and (item['claim_id'], item['reference_id']) in initialized
        report = invoke('report')
        assert report['summary']['status'] == 'INCOMPLETE'
        assert report['summary']['coverage'] == 0
        rows = json.loads(Path(report['json']).read_text(encoding='utf-8'))['citation_matrix']
        assert len(rows) == size and all(r['status'] == 'NOT AUDITED' and not r['evidence'] for r in rows)
        with Path(report['csv']).open(encoding='utf-8-sig', newline='') as stream:
            assert [r['Reference ID'] for r in csv.DictReader(stream)] == [f'REF-{i:03}' for i in range(1, size + 1)]
        if 'xlsx' in report:
            from openpyxl import load_workbook
            workbook = load_workbook(report['xlsx'], read_only=True)
            try:
                assert workbook.active.max_row == size + 1
                assert workbook.active.cell(size + 1, 4).value == f'REF-{size:03}'
            finally:
                workbook.close()
        # Exercise terminal missing sources separately, without fabricating 200 assessments.
        missing_root = root / 'missing'
        def invoke_missing(command, *args):
            start = time.perf_counter()
            result = run(cli.parse_args([command, '--workdir', str(missing_root), *map(str, args)]))
            timings[command] = timings.get(command, 0) + time.perf_counter() - start
            contexts[command] = max(contexts.get(command, 0), len(json.dumps(result, ensure_ascii=False)))
            return result
        invoke_missing('extract', '--manuscript', manuscript)
        submission.write_text(json.dumps(decisions), encoding='utf-8')
        invoke_missing('claims', '--input', submission)
        for offset in range(0, size, 100):
            page = invoke_missing('resolve', '--offline', '--offset', offset, '--limit', 100)
            assert all(not record['source'] for record in page['resolutions'])
        final = invoke_missing('finalize', '--retention', 'results-only')
        assert final['summary']['status'] == 'INCOMPLETE'
        final_rows = json.loads(Path(final['json']).read_text(encoding='utf-8'))['citation_matrix']
        assert len(final_rows) == size and all(not row['evidence'] for row in final_rows)
        assert not (missing_root / '.workspace').exists()
        return dict(references=size, initialized=len(initialized), queue_items=len(seen),
                    seconds={k: round(v, 4) for k, v in timings.items()}, max_context_chars=contexts)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--sizes', type=int, nargs='+', default=[50, 100, 200])
    cli.add_argument('--batch-limit', type=int, default=25, choices=range(1, 101))
    cli.add_argument('--budget', type=int, default=12000)
    args = cli.parse_args()
    if any(n < 1 for n in args.sizes) or args.budget < 512:
        cli.error('sizes must be positive and budget at least 512')
    for size in args.sizes:
        print(json.dumps(measure(size, args.batch_limit, args.budget), sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
