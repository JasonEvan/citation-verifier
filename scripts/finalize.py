"""Final delivery is distinct from a progress report and from academic completeness."""
from contextlib import closing
from types import SimpleNamespace
import json
from pathlib import Path
import sqlite3

from cleanup import DATABASE
from finalization import prepare_final, validate_files
from reviews import finalized


def _terminal(report):
    if report['summary']['dispositions'].get('PENDING'):
        raise ValueError('Pending citation mappings; use report for a checkpoint')
    for claim in report['claims']:
        for pair in claim['references']:
            if pair['status'] not in ('FINAL', 'BLOCKED', 'SKIPPED'):
                raise ValueError(f"Unfinished {claim['id']}/{pair['reference_id']}: {pair['status']}")
            if pair['status'] != 'FINAL' and not pair['reason']:
                raise ValueError('Unexplained incomplete pair')
        if claim['audited'] and not claim['processed']:
            raise ValueError(f"Pending collective assessment: {claim['id']}")


def _snapshot(path):
    from schedule import run_inventory
    if path.is_symlink():
        raise ValueError('Refusing symlinked database')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'manuscript' not in tables:
            db.execute('BEGIN')
            report = finalized(db)
            if report['claim'].get('origin'):
                raise ValueError('Finalize the parent manuscript, not a linked pair')
            return report
        args = SimpleNamespace(command='report')
        # A never-scheduled inventory may lack the ledger tables. Initialize
        # them only in memory, including on dry runs and legacy databases.
        if {'jobs', 'syntheses'} <= tables:
            report = run_inventory(db, args)
        else:
            with closing(sqlite3.connect(':memory:')) as memory:
                db.backup(memory)
                memory.row_factory = sqlite3.Row
                report = run_inventory(memory, args)
        _terminal(report)
        return report


def _existing(root, retention, dry_run):
    folder = root / 'reports'
    candidates = [folder / f'{name}-result.json' for name in ('audit', 'manuscript')]
    existing = [p for p in candidates if p.is_file() and p.resolve() == p]
    if len(existing) != 1:
        raise ValueError('No unambiguous completed audit at this location')
    path = existing[0]
    report = json.loads(path.read_text(encoding='utf-8'))
    if report.get('finalization', {}).get('retention') != retention:
        raise ValueError('No matching finalized report; cannot change retention after cleanup')
    paths = {'json': str(path), 'md': str(folder / path.name.replace('result.json', 'report.md'))}
    if 'citation_matrix' in report:
        paths['csv'] = str(folder / 'citation-matrix.csv')
        if (folder / 'citation-matrix.xlsx').exists():
            paths['xlsx'] = str(folder / 'citation-matrix.xlsx')
    if any(Path(value).resolve() != Path(value) for value in paths.values()):
        raise ValueError('Unsafe report path')
    validate_files(report, paths)
    return _result(report, paths, dict(retention=retention, dry_run=dry_run, removed=0,
                                       eligible=0, warnings=[], already_finalized=True))


def _result(report, paths, summary):
    result = dict(paths, cleanup=summary)
    if 'summary' in report:
        result['summary'] = report['summary']
    return result


def finish(args, registry, export, single_renderer):
    root = args.results_root
    path = args.workdir / DATABASE
    if registry and 'sealed' in registry.data:
        paths = registry.resume(args.retention)
        report = json.loads(Path(paths['json']).read_text(encoding='utf-8'))
        return _result(report, paths, registry.clean(args.retention, args.dry_run))
    if not registry and not path.exists():
        return _existing(root, args.retention, args.dry_run)
    report = _snapshot(path)
    retention = args.retention if registry else 'keep-all'
    final = prepare_final(report, root / '.workspace', retention)
    if registry:
        preview = registry.clean(retention, dry_run=True)
    else:
        preview = dict(retention=retention, dry_run=args.dry_run, removed=0, eligible=0,
                       warnings=['Legacy workspace: no verified ownership; retained all files'])
    if args.dry_run:
        return _result(final, {}, preview)
    if not registry:
        # Never overwrite pre-registry user files or earlier reports.
        from tempfile import mkdtemp
        root = Path(mkdtemp(prefix='final-', dir=root))
    if 'citation_matrix' in final:
        from manuscript_report import markdown
        paths = export(root, final, name='manuscript', renderer=markdown)
    else:
        paths = export(root, final, renderer=single_renderer)
    validate_files(final, paths)
    if registry and 'xlsx' not in paths and 'citation_matrix' in final and (root / 'reports/citation-matrix.xlsx').exists():
        raise ValueError('Stale XLSX present; preserve it elsewhere or restore spreadsheet support and retry')
    if registry and retention != 'keep-all':
        registry.seal(paths, retention)
        preview = registry.clean(retention)
    preview['dry_run'] = False
    return _result(final, paths, preview)
