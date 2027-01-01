"""Package the skill from a source checkout, never an installed environment or audit."""
import hashlib
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def files():
    tracked = subprocess.check_output([
        'git', 'ls-files', '-z', '--', 'scripts/*.py', 'schemas/*.json', 'references/*.md',
        'examples/*.py', 'examples/*.txt', 'examples/*.md', 'examples/*.json',
        'tests/*.py', 'tests/evaluation/*.md', 'tests/evaluation/*.json', 'tests/evaluation/*.txt',
    ], cwd=ROOT).decode('utf-8').split('\0')
    paths = set(filter(None, tracked))
    required = {'scripts/verify.py', 'schemas/audit-result.schema.json',
                'references/verification-rubric.md', 'examples/single-claim/source.txt',
                'tests/evaluation/evaluate.py', 'tests/evaluation/holdout/citations.json',
                'scripts/citation_matrix.py', 'scripts/citation_sentences.py', 'scripts/matrix_sheets.py',
                'scripts/cleanup.py', 'scripts/finalization.py', 'scripts/finalize.py',
                'tests/test_cleanup.py', 'tests/test_finalize.py', 'tests/test_finalization.py',
                'tests/test_citation_sentences.py', 'tests/test_matrix_sheets.py', 'examples/manuscript-audit/matrix.md',
                'LICENSE', 'README.md', 'SKILL.md', 'pyproject.toml'}
    return sorted(paths | required)


def main():
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
    name = project['name']
    filename = f"{name}-{project['version']}.zip"
    output = ROOT / 'dist'
    output.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=output) as temporary:
        archive = Path(temporary) / filename
        with ZipFile(archive, 'w') as bundle:
            for relative in files():
                source = ROOT / relative
                if source.resolve(strict=True) != source or not source.is_file():
                    raise ValueError(f'Expected regular file: {relative}')
                entry = ZipInfo(f'{name}/{relative}')
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                bundle.writestr(entry, source.read_text(encoding='utf-8'), compress_type=ZIP_DEFLATED)
        with archive.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        line = f'{digest}  {filename}'
        checksum = archive.with_suffix('.zip.sha256')
        checksum.write_text(line + '\n', encoding='ascii', newline='\n')
        archive.replace(output / filename)
        checksum.replace(output / checksum.name)
    print(line)


if __name__ == '__main__':
    main()
