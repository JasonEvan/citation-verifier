import io
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import cleanup
from verify import parser, run


@pytest.fixture
def audit(tmp_path, monkeypatch):
    root = tmp_path / 'private audit'
    cli = parser()

    def cv(name, *args, content=None, folder=root):
        if content is not None:
            monkeypatch.setattr(sys, 'stdin', io.StringIO(content))
        return run(cli.parse_args([name, '--workdir', str(folder), *map(str, args)]))

    manuscript = tmp_path / 'input.txt'
    manuscript.write_text('One finding [1].\nReferences\n[1] Local study.')
    cv('extract', '--manuscript', manuscript)
    decisions = [dict(occurrence_id='CIT-001', status='AMBIGUOUS', reason='Unclear scope')]
    path = cv('scratch', '--name', 'decisions.json', content=json.dumps(decisions))['path']
    cv('claims', '--input', path)
    return cv, root, Path(path)


def test_dry_run_and_repeat_do_not_mutate_results(audit, tmp_path):
    cv, root, scratch = audit
    private = root / '.workspace'
    before = {p: p.read_bytes() for p in private.rglob('*') if p.is_file()}
    preview = cv('finalize', '--dry-run')['cleanup']
    assert preview['dry_run'] and preview['eligible'] == 2 and 'temporary/decisions.json' in preview['would_remove']
    assert not (root / 'reports').exists() and all(p.read_bytes() == v for p, v in before.items())
    result = cv('finalize')
    assert result['cleanup']['removed'] == 2 and not scratch.exists() and not private.exists()
    assert (tmp_path / 'input.txt').read_text().startswith('One finding')
    original = Path(result['json']).read_bytes()
    assert cv('finalize')['cleanup']['already_finalized']
    assert original == Path(result['json']).read_bytes()
    with pytest.raises(ValueError):
        cv('finalize', '--retention', 'keep-all')


def test_unowned_changed_and_read_only_survive(audit):
    cv, root, scratch = audit
    foreign = scratch.parent / 'user.py'
    foreign.write_text('personal work')
    scratch.write_text('changed by researcher')
    readonly = Path(cv('scratch', '--name', 'notes.txt', content='protected')['path'])
    readonly.chmod(0o400)
    try:
        result = cv('finalize')
        assert result['cleanup']['warnings']
        assert readonly.read_text() == 'protected'
        assert foreign.read_text() == 'personal work' and scratch.read_text() == 'changed by researcher'
        assert not (root / '.workspace/audit.sqlite3').exists()
    finally:
        readonly.chmod(0o600)


def test_refuses_unknown_result_and_changed_checkpoint(audit):
    cv, root, scratch = audit
    folder = root / 'reports'
    folder.mkdir()
    collision = folder / 'manuscript-result.json'
    collision.write_text('user data')
    with pytest.raises(ValueError, match='overwrite'):
        cv('finalize')
    assert collision.read_text() == 'user data' and scratch.exists()
    collision.rename(folder / 'user.json')
    cv('report')
    collision.write_text('annotated')
    with pytest.raises(ValueError, match='overwrite'):
        cv('finalize')
    assert collision.read_text() == 'annotated' and scratch.exists()


def test_symlinked_artifact_and_alias_refused(audit, tmp_path):
    cv, root, scratch = audit
    outside = tmp_path / 'outside'
    outside.write_text('never delete')
    scratch.unlink()
    scratch.symlink_to(outside)
    with pytest.raises(ValueError, match='symlink'):
        cv('finalize')
    alias = tmp_path / 'alias'
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        cv('finalize', folder=alias)
    assert outside.read_text() == 'never delete' and (root / '.workspace/audit.sqlite3').is_file()


def test_missing_or_traversing_marker_is_never_authority(audit):
    cv, root, scratch = audit
    marker = root / '.workspace' / cleanup.MARKER
    data = json.loads(marker.read_text())
    marker.rename(marker.with_suffix('.old'))
    with pytest.raises(ValueError, match='ownership'):
        cv('finalize')
    outside = root / 'notes'
    outside.write_text('original')
    data['artifacts']['../notes'] = ['temporary', cleanup._stamp(outside)]
    marker.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='Unsafe'):
        cv('finalize')
    with pytest.raises(ValueError):
        cv('scratch', '--name', '../notes', content='replacement')
    assert outside.read_text() == 'original' and scratch.exists()


def test_locked_workspace_cannot_finalize(audit):
    cv, root, scratch = audit
    with cleanup._lock(root):
        with pytest.raises(ValueError, match='busy'):
            cv('finalize')
    assert scratch.exists() and cv('finalize')['cleanup']['removed'] == 2


def test_interrupted_cleanup_rechecks_sealed_results(audit, monkeypatch):
    cv, root, scratch = audit
    db = root / '.workspace/audit.sqlite3'
    unlink = Path.unlink
    def interrupt(path, *args, **kwargs):
        if path == db:
            raise KeyboardInterrupt
        return unlink(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', interrupt)
        with pytest.raises(KeyboardInterrupt):
            cv('finalize')
    assert not scratch.exists() and db.exists()
    report = root / 'reports/manuscript-report.md'
    original = report.read_bytes()
    report.write_text('replacement')
    with pytest.raises(ValueError, match='report changed'):
        cv('finalize')
    assert db.exists()
    report.write_bytes(original)
    assert cv('finalize')['cleanup']['removed'] == 1
    assert not db.parent.exists() and report.read_bytes() == original


def test_legacy_keeps_unregistered_files(audit):
    cv, root, scratch = audit
    legacy = root.parent / 'legacy'
    legacy.mkdir()
    (root / '.workspace/audit.sqlite3').rename(legacy / 'audit.sqlite3')
    foreign = legacy / 'agent.json'
    foreign.write_text('unknown')
    assert cv('status', folder=legacy)['candidates'] == 1
    result = cv('finalize', folder=legacy)
    assert result['cleanup']['retention'] == 'keep-all' and result['cleanup']['warnings']
    assert foreign.read_text() == 'unknown' and (legacy / 'audit.sqlite3').exists()
