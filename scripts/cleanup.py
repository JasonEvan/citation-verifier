"""Private audit workspace. Never infer ownership from names or a directory walk."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from uuid import uuid4

MARKER = '.citation-verifier-workspace.json'
DATABASE = 'audit.sqlite3'
_active = ContextVar('managed_audit', default=None)


def _hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _stamp(path):
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode):
        return [info.st_dev, info.st_ino]
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f'Not a private regular file: {path}')
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, _hash(path)]


def _safe(base, name):
    path = base / name
    if not name or '..' in Path(name).parts or Path(name).is_absolute() or path == base or not path.is_relative_to(base):
        raise ValueError('Unsafe artifact path')
    if path.resolve() != path or path.is_symlink() or path.parent.resolve() != path.parent:
        raise ValueError(f'Refusing symlink in workspace: {name}')
    return path


@contextmanager
def _lock(root):
    # Lock the parent, not a database that is about to be deleted. All CLI
    # writers (including batch children and blind packets) share this lock.
    if os.name == 'nt':
        try:
            fd = os.open(root / '.citation-verifier.lock', os.O_CREAT | os.O_EXCL | os.O_TEMPORARY | os.O_RDWR)
        except FileExistsError as exc:
            raise ValueError('Audit workspace is busy') from exc
    else:
        import fcntl
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.name != 'nt':
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError('Audit workspace is busy') from exc
        yield
    finally:
        os.close(fd)


class Registry:
    def __init__(self, folder, new=False):
        self.folder = folder
        self.marker = folder / MARKER
        self.dirty = False
        if new:
            self.data = dict(owner='citation-verifier', schema_version='1.0', workspace_id=uuid4().hex,
                             created_at=datetime.now(timezone.utc).isoformat(), root=str(folder),
                             identity=_stamp(folder), artifacts={}, reports={})
            self.dirty = True
            self.save()
        else:
            if self.marker.is_symlink() or not self.marker.is_file():
                raise ValueError('Missing or unsafe workspace ownership marker')
            self.data = json.loads(self.marker.read_text(encoding='utf-8'))
            if (self.data.get('owner') != 'citation-verifier' or self.data.get('schema_version') != '1.0'
                    or not self.data.get('workspace_id') or self.data.get('root') != str(folder)
                    or self.data.get('identity') != _stamp(folder)):
                raise ValueError('Workspace ownership mismatch')
            self.marker_stamp = _stamp(self.marker)
        self.artifacts = self.data['artifacts']

    def save(self):
        if not self.dirty:
            return
        if hasattr(self, 'marker_stamp') and _stamp(self.marker) != self.marker_stamp:
            raise ValueError('Ownership marker changed')
        with NamedTemporaryFile('w', encoding='utf-8', dir=self.folder, delete=False) as stream:
            json.dump(self.data, stream, separators=(',', ':'))
        Path(stream.name).replace(self.marker)
        self.marker_stamp = _stamp(self.marker)
        self.dirty = False

    def record(self, path, kind):
        name = path.relative_to(self.folder).as_posix()
        stamp = _stamp(_safe(self.folder, name))
        if self.artifacts.get(name) != [kind, stamp]:
            self.artifacts[name] = [kind, stamp]
            self.dirty = True

    def owned(self, path):
        entry = self.artifacts.get(path.relative_to(self.folder).as_posix())
        return bool(entry and _stamp(path) == entry[1])

    def seal(self, paths, retention):
        self.data['sealed'] = dict(retention=retention, paths=paths,
                                   hashes={k: _hash(Path(v)) for k, v in paths.items() if k in ('md', 'json', 'csv', 'xlsx')})
        self.dirty = True
        self.save()

    def resume(self, retention):
        seal = self.data['sealed']
        if seal['retention'] != retention:
            raise ValueError('Resume cleanup with the original retention mode')
        for key, expected in seal['hashes'].items():
            path = Path(seal['paths'][key])
            if (path.parent != self.folder.parent / 'reports' or path.resolve() != path or _hash(path) != expected):
                raise ValueError('Final report changed; refusing cleanup')
        return seal['paths']

    def clean(self, retention, dry_run=False):
        result = dict(retention=retention, dry_run=dry_run, removed=0, eligible=0, warnings=[])
        if retention == 'keep-all':
            return result
        if _stamp(self.marker) != self.marker_stamp or _stamp(self.folder) != self.data['identity']:
            raise ValueError('Workspace changed before cleanup')
        # Validate every name before deleting anything. Keep the root database
        # until last and leave the sealed marker on any interrupted unlink.
        pending = []
        for name, (kind, stamp) in self.artifacts.items():
            path = _safe(self.folder, name)
            if name == MARKER or kind not in ('database', 'cache', 'download', 'render', 'temporary', 'directory'):
                raise ValueError('Invalid cleanup registry')
            if not path.exists():
                continue
            try:
                if _stamp(path) != stamp or (kind == 'directory') != path.is_dir():
                    raise ValueError('changed')
            except (ValueError, OSError):
                result['warnings'].append(f'Preserved changed artifact: {name}')
                continue
            if kind == 'download' and retention == 'keep-sources':
                continue
            if not path.stat().st_mode & stat.S_IWUSR:
                result['warnings'].append(f'Preserved read-only artifact: {name}')
                continue
            pending.append((kind == 'directory', name == DATABASE, -len(path.parts), name, stamp))
        result['eligible'] = sum(not row[0] for row in pending)
        if dry_run:
            result['would_remove'] = [row[3] for row in pending if not row[0]]
            return result
        for directory, _, _, name, stamp in sorted(pending):
            path = _safe(self.folder, name)
            if _stamp(path) != stamp:
                raise ValueError(f'Artifact changed during cleanup: {name}')
            if directory:
                if not any(path.iterdir()):
                    path.rmdir()
            else:
                path.unlink()
                result['removed'] += 1
        for path in self.folder.iterdir():
            if path == self.marker:
                continue
            if path.name == 'papers' and retention == 'keep-sources' and not path.is_symlink() and path.is_dir():
                if all(self.artifacts.get(p.relative_to(self.folder).as_posix(), [None])[0] == 'download'
                       for p in path.iterdir()):
                    continue
            result['warnings'].append(f'Preserved remaining entry: {path.name}')
        self.marker.unlink()
        if not any(self.folder.iterdir()):
            self.folder.rmdir()
        return result


def register(path, kind):
    registry = _active.get()
    if registry and path.is_relative_to(registry.folder):
        registry.record(path, kind)


def can_write(path):
    """An existing unowned or modified cache entry is never ours to replace."""
    registry = _active.get()
    return (not registry or not path.is_relative_to(registry.folder)
            or (not path.is_symlink() and (not path.exists() or registry.owned(path))))


def mkdir(folder, *, fresh=False):
    if folder.is_symlink():
        raise ValueError('Refusing symlinked workspace directory')
    if not folder.parent.exists():
        mkdir(folder.parent)
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        if fresh or not folder.is_dir():
            raise
    else:
        register(folder, 'directory')


def check_output(path):
    registry = _active.get()
    if not registry or not path.exists():
        return
    if path.parent == registry.folder.parent / 'reports':
        if registry.data['reports'].get(path.name) != _stamp(path):
            raise ValueError(f'Refusing to overwrite an unknown or changed result: {path.name}')
    elif not can_write(path):
        raise ValueError('Refusing to overwrite a changed or unowned intermediate report')


def published(path):
    registry = _active.get()
    if registry and path.parent == registry.folder.parent / 'reports':
        registry.data['reports'][path.name] = _stamp(path)
        registry.dirty = True
    elif registry and path.is_relative_to(registry.folder):
        registry.record(path, 'temporary')


@contextmanager
def session(args):
    """Translate the public --workdir to managed storage; preserve legacy layouts."""
    target = args.inventory if args.command == 'init-claim' else args.workdir
    if target.is_symlink() or '..' in target.parts:
        raise ValueError('Unsafe workspace path: symlink or traversal')
    target = target.absolute()
    internal = next((p for p in (target, *target.parents) if p.name == '.workspace'), None)
    if internal and (internal.is_symlink() or internal.resolve() != internal.parent.resolve() / '.workspace'
                     or target.resolve() != internal.resolve() / target.relative_to(internal)):
        raise ValueError('Refusing symlinked workspace path')
    root = (internal.parent if internal else target).resolve()
    if internal and args.command in ('finalize', 'extract', 'init'):
        raise ValueError('Use the top-level audit directory')
    new = args.command in ('init', 'extract')
    if new:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = root / '.workspace'
    with _lock(root):
        if folder.is_symlink():
            raise ValueError('Refusing symlinked workspace')
        if new:
            if (root / DATABASE).exists() or (root / DATABASE).is_symlink():
                raise FileExistsError('Legacy workspace already exists')
            if any((root / 'reports' / filename).exists() for filename in ('manuscript-result.json', 'audit-result.json')):
                raise FileExistsError('Results already exist; use a fresh audit directory')
            folder.mkdir(mode=0o700)
        registry = None
        if new or (folder / MARKER).exists() or (folder / MARKER).is_symlink():
            registry = Registry(folder, new)
            if 'sealed' in registry.data and args.command != 'finalize':
                raise ValueError('Cleanup interrupted; rerun finalize')
        elif internal or (folder / DATABASE).exists():
            raise ValueError('Missing workspace ownership marker')
        store = folder if registry else root
        if args.command == 'init-claim':
            args.inventory = store
            if args.workdir.is_symlink() or '..' in args.workdir.parts:
                raise ValueError('Unsafe pair path')
            if registry and args.workdir.resolve() == store:
                raise ValueError('Pair cannot share the inventory database')
        elif not internal:
            args.workdir = store
        if args.command in ('finalize', 'report', 'collective'):
            args.results_root = args.workdir.resolve() if internal else root
        database = (args.workdir.resolve() if internal else store) / DATABASE
        if database.is_symlink():
            raise ValueError('Refusing symlinked database')
        if registry and not new and database.exists() and not registry.owned(database):
            raise ValueError('Unowned or changed audit database; preserve it for inspection')
        token = _active.set(registry)
        try:
            refresh = registry and args.command != 'finalize' and not new and database.exists()
            try:
                yield registry
            finally:
                if refresh and database.is_file():
                    registry.record(database, 'database')
                if registry:
                    registry.save()
        except BaseException:
            if new and not database.exists() and list(folder.iterdir()) == [registry.marker]:
                registry.marker.unlink()
                folder.rmdir()
            raise
        finally:
            _active.reset(token)
