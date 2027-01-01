"""Run from any workspace with the interpreter configured for this skill."""
import argparse
from copy import copy
from uuid import uuid4
import cleanup
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from pypdf.errors import PyPdfError

from audit import SCHEMA, initialize, inspect_audit
from evidence import history, prepare, search
from manuscript import collective_review, extract_inventory, review_inventory
from workspace import create
from reviews import handle


def parser():
    cli = argparse.ArgumentParser(description='Inventory manuscript citations or check a claim against a local paper')
    commands = cli.add_subparsers(dest='command', required=True)
    for name in ('extract', 'inventory', 'add-citation', 'claims', 'resolve', 'init-claim',
                 'init', 'status', 'search', 'history', 'render', 'submit', 'validate', 'report',
                 'review-packet', 'review', 'reconcile', 'collective', 'next', 'batch', 'skip-pair',
                 'scratch', 'finalize'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--workdir', type=Path, required=True)
        if name == 'finalize':
            cmd.add_argument('--retention', choices=['results-only', 'keep-sources', 'keep-all'], default='results-only')
            cmd.add_argument('--dry-run', action='store_true', help='Preview cleanup without exporting or deleting')
        elif name == 'scratch':
            cmd.add_argument('--name', required=True, help='New temporary filename; content is read from stdin')
        elif name == 'extract':
            cmd.add_argument('--manuscript', type=Path, required=True)
            cmd.add_argument('--bib', type=Path, help='Optional external BibTeX file')
        elif name == 'next':
            cmd.add_argument('--limit', type=int, default=5)
            cmd.add_argument('--offset', type=int, default=0)
            cmd.add_argument('--max-chars', type=int, default=12000)
            cmd.add_argument('--action', choices=['MAP', 'RESOLVE', 'ATTEST', 'ASSESS', 'REVIEW', 'CONFLICT',
                                                  'SYNTHESIZE', 'ERROR', 'STALE'])
        elif name == 'batch':
            cmd.add_argument('--input', type=Path, required=True, help='SHA-bound per-reference attestations')
            cmd.add_argument('--limit', type=int, default=5)
            cmd.add_argument('--max-mb', type=int, default=50)
            cmd.add_argument('--retry', action='store_true', help='Include failed and stale pairs')
            cmd.add_argument('--ocr', choices=['off', 'auto', 'force'], default='off')
            cmd.add_argument('--ocr-language', default='eng')
        elif name == 'skip-pair':
            cmd.add_argument('--claim-id', required=True)
            cmd.add_argument('--reference-id', required=True)
            action = cmd.add_mutually_exclusive_group(required=True)
            action.add_argument('--reason')
            action.add_argument('--restore', action='store_true')
        elif name == 'resolve':
            cmd.add_argument('--papers', type=Path, help='Directory of local PDF or text sources')
            cmd.add_argument('--reference-id', help='Resolve only this bibliography entry')
            mode = cmd.add_mutually_exclusive_group()
            mode.add_argument('--online', action='store_true', help='Allow external bibliographic lookup')
            mode.add_argument('--offline', action='store_true', help='Local files and cached responses only (default)')
            cmd.add_argument('--download', action='store_true', help='Allow OA downloads with --online')
            cmd.add_argument('--refresh', action='store_true', help='Refresh cached responses with --online')
            cmd.add_argument('--max-mb', type=int, default=50)
            cmd.add_argument('--timeout', type=float, default=20)
            cmd.add_argument('--summary-only', action='store_true', help='Store full records, return counts only')
            cmd.add_argument('--limit', type=int)
            cmd.add_argument('--offset', type=int, default=0)
        elif name == 'inventory':
            cmd.add_argument('--section', choices=['all', 'blocks', 'references', 'occurrences'], default='all')
            cmd.add_argument('--offset', type=int, default=0)
            cmd.add_argument('--limit', type=int)
        elif name == 'add-citation':
            cmd.add_argument('--block', type=int, required=True)
            cmd.add_argument('--start', type=int, required=True)
            cmd.add_argument('--citation', required=True)
            cmd.add_argument('--reference-id', action='append')
        elif name in ('init', 'init-claim'):
            if name == 'init':
                for field in ('claim', 'statement', 'citation', 'location', 'reference'):
                    cmd.add_argument('--' + field, required=True)
                cmd.add_argument('--identifier', help='Known DOI or canonical URL')
            else:
                cmd.add_argument('--inventory', type=Path, required=True)
                for field in ('occurrence-id', 'claim-id', 'reference-id'):
                    cmd.add_argument('--' + field, required=True)
            cmd.add_argument('--source', type=Path, required=name == 'init')
            cmd.add_argument('--ocr', choices=['off', 'auto', 'force'], default='off')
            cmd.add_argument('--ocr-language', default='eng')
            for field, default in [('identity', 'UNCONFIRMED'), ('access', 'PARTIAL_TEXT')]:
                choices = SCHEMA['$defs']['reference']['properties'][field]['enum']
                cmd.add_argument('--' + field, choices=choices, default=default)
        elif name == 'render':
            cmd.add_argument('--page-index', type=int, required=True, help='Zero-based PDF index')
            cmd.add_argument('--dpi', type=int, default=150)
        elif name in ('search', 'history'):
            cmd.add_argument('--limit', type=int, default=8)
            cmd.add_argument('--offset', type=int, default=0)
            if name == 'search':
                cmd.add_argument('--query', help='Match any token; omit to browse in document order')
                cmd.add_argument('--max-chars', type=int, help='Bound JSON output without cutting excerpts')
                cmd.add_argument('--phrase', action='store_true')
                cmd.add_argument('--section', help='Heading substring')
                cmd.add_argument('--table', nargs='?', const='', help='Any table or an exact label')
                cmd.add_argument('--figure', nargs='?', const='', help='Any figure or an exact label')
                cmd.add_argument('--page-index', type=int)
                cmd.add_argument('--passage-id', type=int)
                cmd.add_argument('--number', help='Exact signed value, e.g. --number=-2.5%%')
                cmd.add_argument('--context', type=int, default=0, help='Include up to 10 blocks on either side')
                cmd.add_argument('--contradictions', action='store_true', help='Require a potential contradiction cue')
        elif name == 'review-packet':
            cmd.add_argument('--output', type=Path, help='Fresh review directory; defaults to a managed packet')
        elif name == 'review':
            cmd.add_argument('--packet', type=Path, required=True)
            cmd.add_argument('--mode', choices=['INDEPENDENT', 'ISOLATED', 'NON_ISOLATED'], required=True)
        elif name == 'reconcile':
            cmd.add_argument('--choice', choices=['first', 'second', 'human'], required=True)
            cmd.add_argument('--reason', required=True)
        elif name == 'collective':
            cmd.add_argument('--claim-id', required=True)
            cmd.add_argument('--pair', type=Path, action='append', required=True)
            cmd.add_argument('--input', type=Path, required=True)
        elif name in ('submit', 'claims'):
            cmd.add_argument('--input', type=Path, required=True)
    return cli


def markdown(report):
    claim, source, assessment = (report[k] for k in ('claim', 'reference', 'assessment'))
    lines = [f"# Citation audit — {claim['id']}", '', '**Scope:** one claim, one local reference. Not a manuscript audit.',
             '', '## ' + assessment['verdict']]

    def field(label, value):
        # Render untrusted document content as literal blocks, never active Markdown.
        lines.extend(['', f'**{label}**', ''])
        text = 'Not provided' if value is None else str(value)
        lines.extend('    ' + line for line in text.splitlines())

    for key in ('statement', 'atomic', 'location', 'citation'):
        field('Atomic claim' if key == 'atomic' else key.title(), claim[key])
    for key, value in claim.get('origin', {}).items():
        field(key.replace('_', ' ').title(), value)
    lines.extend(['', '## Local reference'])
    for key, value in source.items():
        if key == 'resolution':
            for name, detail in value.items():
                field(name.replace('_', ' ').title(), json.dumps(detail, ensure_ascii=False, indent=2))
        else:
            field(key.replace('_', ' ').title(), value)
    lines.extend(['', '## Evidence'])
    if not report['anchors']:
        lines.extend(['', 'No excerpt submitted.'])
    for item in report['anchors']:
        page = item['pdf_page_index']
        label = f"{item['relation']} — passage {item['passage_id']}, block {item['paragraph']}, offset {item['character_offset']}"
        if page is not None:
            label += f', PDF index {page} (viewer page {page + 1}, not printed page)'
        field(label, item['quote'])
        for kind in ('section', 'table', 'figure'):
            if item[kind]:
                field('Detected ' + kind, item[kind])
        if item['ocr']:
            field('Extraction', 'OCR')
        if 'visual' in item:
            field('Visual check', item['visual']['note'])
            field('Page image SHA-256', item['visual']['image_sha256'])
    lines.extend(['', '## Review'])
    for key in ('explanation', 'limitations', 'revision', 'search_notes', 'human_review'):
        field(key.replace('_', ' ').title(), assessment[key])
    for key, value in assessment['checks'].items():
        field(key.replace('_', ' ').title(), value)
    review = report['review']
    for key in ('status', 'reasons', 'mode', 'choice', 'rationale'):
        if key in review:
            field('Review ' + key, review[key])
    for role in ('primary', 'secondary'):
        if role in review:
            lines.extend(['', '### ' + role.title() + ' reading'])
            reading = review[role]
            for key in ('verdict', 'explanation', 'limitations', 'revision', 'search_notes', 'checks'):
                field(key.replace('_', ' ').title(), reading[key])
            for item in review[role + '_anchors']:
                field(f"{item['relation']} — passage {item['passage_id']}, block {item['paragraph']}", item['quote'])
    lines.extend(['', 'Text anchors checked against local extraction. Identity, access and semantic judgment are reviewer assessments.',
                  'Notice checks are provider-limited.' if 'resolution' in source else 'Retraction status not checked.', ''])
    if 'finalization' in report:
        from finalization import metadata_lines
        lines.extend(metadata_lines(report))
    return '\n'.join(lines)


def export(workdir, report, *, name='audit', renderer=markdown):
    folder = workdir / 'reports'
    cleanup.mkdir(folder)
    paths = {}
    with TemporaryDirectory(dir=folder) as temporary:
        stage = Path(temporary)
        files = {'json': stage / f'{name}-result.json', 'md': stage / f'{name}-report.md'}
        if any(path.parent != stage for path in files.values()):
            raise ValueError('Unsafe report destination')
        files['json'].write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        files['md'].write_text(renderer(report), encoding='utf-8')
        if name == 'manuscript':
            from matrix_sheets import write_sheets
            sheets = write_sheets(stage, report['citation_matrix'])
            if 'xlsx_warning' in sheets:
                paths['xlsx_warning'] = sheets.pop('xlsx_warning')
            files.update({key: Path(value) for key, value in sheets.items()})
        if 'finalization' in report:
            from finalization import validate_files
            validate_files(report, files)
        for key, path in files.items():
            dest = folder / path.name
            if dest.is_symlink() or dest.is_dir():
                raise ValueError('Unsafe report destination')
            cleanup.check_output(dest)
            paths[key] = str(dest)
        for key, path in files.items():
            path.chmod(0o600)
            path.replace(paths[key])
            cleanup.published(Path(paths[key]))
        if name == 'manuscript' and 'xlsx' not in files and (folder / 'citation-matrix.xlsx').exists():
            paths['xlsx_warning'] = paths.get('xlsx_warning', '') + ' Existing XLSX is stale; use the current CSV.'
    return paths


def render_page(db, args, source):
    from page_images import render

    path = Path(source['path'])
    if path.suffix.lower() != '.pdf':
        raise ValueError('Page rendering requires a PDF source')
    image = render(path, args.page_index, args.dpi)
    sha = hashlib.sha256(image).hexdigest()
    output = args.workdir.resolve() / f'page-{args.page_index}-{sha}.png'
    if not cleanup.can_write(output):
        raise ValueError('Refusing to replace a changed or unowned rendering')
    with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        stream.write(image)
    Path(stream.name).replace(output)
    cleanup.register(output, 'render')
    db.execute('INSERT OR IGNORE INTO page_views VALUES (?,?,?)', (args.page_index, sha, args.dpi))
    return dict(path=str(output), pdf_page_index=args.page_index, image_sha256=sha, dpi=args.dpi)


def run(args):
    args = copy(args)
    with cleanup.session(args) as registry:
        if args.command == 'finalize':
            from finalize import finish
            return finish(args, registry, export, markdown)
        if args.command == 'scratch':
            if not registry:
                raise ValueError('Scratch files require a managed workspace')
            folder = registry.folder / 'temporary'
            cleanup.mkdir(folder)
            name = args.name
            if not name or name in ('.', '..') or Path(name).name != name or ':' in name or '\\' in name:
                raise ValueError('Expected a single temporary filename')
            path = folder / name
            with path.open('x', encoding='utf-8') as stream:
                stream.write(sys.stdin.read())
            cleanup.register(path, 'temporary')
            return dict(path=str(path))
        if args.command == 'review-packet':
            if args.output is None:
                if not registry:
                    raise ValueError('Supply --output outside managed audits')
                args.output = registry.folder / 'reviews' / uuid4().hex
            elif '..' in args.output.parts or args.output.is_symlink():
                raise ValueError('Unsafe packet directory')
            args.output = args.output.resolve()
        if args.command == 'review' and (args.packet / '.workspace' / 'audit.sqlite3').is_file():
            args.packet = args.packet / '.workspace'
        return _run(args)


def _run(args):
    workdir = args.workdir.resolve()
    path = workdir / 'audit.sqlite3'
    if path.is_symlink():
        raise ValueError('Refusing a symlinked database')
    if args.command == 'init-claim':
        from schedule import start_pair
        return start_pair(args)
    if args.command in ('init', 'extract'):
        return create(workdir, extract_inventory if args.command == 'extract' else initialize, args)
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manuscript'").fetchone():
            if args.command in ('next', 'batch', 'skip-pair', 'report'):
                from schedule import run_inventory
                output = run_inventory(db, args)
                if args.command == 'report':
                    from manuscript_report import markdown as render_manuscript
                    paths = export(args.results_root, output, name='manuscript', renderer=render_manuscript)
                    return dict(paths, summary=output['summary'])
                return output
            if args.command == 'collective':
                from collective import markdown as render_collective
                from schedule import save_synthesis
                db.execute('BEGIN IMMEDIATE')
                combined = collective_review(db, args)
                save_synthesis(db, combined, args.pair)
                paths = export(args.results_root, combined, name=f'collective-{args.claim_id}', renderer=render_collective)
                return dict(paths, verdict=combined['verdict'], human_review=combined['human_review'])
            if args.command not in ('inventory', 'claims', 'add-citation', 'status', 'validate', 'resolve'):
                raise ValueError('Use init-claim in a separate workdir before verifying evidence')
            return review_inventory(db, args)
        if args.command in ('inventory', 'claims', 'add-citation', 'resolve', 'collective', 'next', 'batch', 'skip-pair'):
            raise ValueError('Expected an inventory workdir created with extract')
        if args.command in ('submit', 'review-packet', 'review', 'reconcile'):
            db.execute('BEGIN IMMEDIATE')
        claim, source, assessment = inspect_audit(db)
        prepare(db)
        if args.command == 'search':
            return search(db, args)
        if args.command == 'history':
            return history(db, args)
        if args.command == 'render':
            return render_page(db, args, source)
        output = handle(db, args, claim, source, assessment)
        if args.command == 'report':
            return export(args.results_root, output)
        if args.command == 'validate':
            return dict(valid=True, verdict=output['assessment']['verdict'], anchors=len(output['anchors']))
        return output


if __name__ == '__main__':
    try:
        print(json.dumps(run(parser().parse_args()), ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error, PyPdfError, OverflowError) as exc:
        print(json.dumps({'error': str(exc)}), file=sys.stderr)
        sys.exit(1)
