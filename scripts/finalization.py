"""Prepare and validate durable report exports without modifying source material."""
import copy
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import tomllib
from zipfile import BadZipFile

from jsonschema import Draft202012Validator, FormatChecker

_ROOT = Path(__file__).resolve().parents[1]
_RETENTIONS = {'results-only', 'keep-sources', 'keep-all'}


def _schema(report):
    name = 'manuscript-report.schema.json' if 'citation_matrix' in report else 'audit-result.schema.json'
    with (_ROOT / 'schemas' / name).open(encoding='utf-8') as stream:
        return Draft202012Validator(json.load(stream), format_checker=FormatChecker())


def _validate(report):
    errors = list(_schema(report).iter_errors(report))
    if errors:
        raise ValueError(f'Invalid final report: {errors[0].message}')


def prepare_final(report, workspace: Path, retention: str) -> dict:
    """Copy a report, attach finalization metadata, and remove transient source paths."""
    if retention not in _RETENTIONS:
        raise ValueError(f'Invalid retention: {retention}')
    result = copy.deepcopy(report)
    with (_ROOT / 'pyproject.toml').open('rb') as stream:
        version = tomllib.load(stream)['project']['version']
    result['finalization'] = {'retention': retention,
                              'timestamp': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
                              'skill_version': version}
    if retention == 'results-only':
        root = Path(workspace).resolve()
        internal = root if root.name == '.workspace' else root / '.workspace'

        def visit(value):
            if isinstance(value, list):
                for item in value:
                    visit(item)
            elif isinstance(value, dict):
                for key, child in value.items():
                    # Inputs and free text are user provenance, not disposable source records.
                    if key == 'inputs':
                        continue
                    if key in ('source', 'reference') and isinstance(child, dict):
                        path = child.get('path')
                        if isinstance(path, str):
                            candidate = Path(path).expanduser()
                            if not candidate.is_absolute():
                                candidate = (internal.parent if root == internal else root) / candidate
                            if candidate.resolve().is_relative_to(internal):
                                child['path'] = None
                    visit(child)
        visit(result)
    _validate(result)
    return result


def metadata_lines(report):
    """Return safe Markdown lines for optional finalization metadata."""
    metadata = report.get('finalization')
    if not metadata:
        return []
    lines = ['', '## Finalization']
    for key, label in (('retention', 'Retention'), ('timestamp', 'Finalized at (UTC)'),
                       ('skill_version', 'Skill version')):
        lines.extend(['', f'**{label}**', '', '    ' + str(metadata[key])])
    return lines


def validate_files(report, paths):
    """Verify exported files against the final report and its canonical renderers."""
    _validate(report)
    try:
        with Path(paths['json']).open(encoding='utf-8') as stream:
            if json.load(stream) != report:
                raise ValueError('JSON export differs from final report')
        if 'citation_matrix' in report:
            from manuscript_report import markdown
        else:
            from verify import markdown
        if Path(paths['md']).read_text(encoding='utf-8') != markdown(report):
            raise ValueError('Markdown export differs from final report')
        if 'citation_matrix' in report:
            from matrix_sheets import _COLUMNS, _values
            headers = [header for _, header in _COLUMNS]
            rows = [_values(row) for row in report['citation_matrix']]
            with Path(paths['csv']).open(encoding='utf-8-sig', newline='') as stream:
                actual = list(csv.reader(stream))
            expected = [headers] + [[str(value) for value in row] for row in rows]
            if actual != expected:
                raise ValueError('CSV export differs from final report')
            if 'xlsx' in paths:
                from openpyxl import load_workbook
                workbook = load_workbook(paths['xlsx'], read_only=True, data_only=False)
                try:
                    sheet = workbook['Citation matrix']
                    actual_rows = [[cell if cell is not None else '' for cell in row]
                                   for row in sheet.iter_rows(values_only=True)]
                finally:
                    workbook.close()
                if actual_rows != [headers] + rows:
                    raise ValueError('XLSX export differs from final report')
    except ValueError:
        raise
    except (OSError, KeyError, TypeError, ImportError, BadZipFile) as exc:
        raise ValueError(f'Cannot validate report exports: {exc}') from exc
