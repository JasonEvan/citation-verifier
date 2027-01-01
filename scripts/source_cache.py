"""Bounded, best-effort cache for source-derived extraction data."""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import secrets
import stat
import sys

import pypdf
import cleanup

_LIMIT = 32 * 1024 * 1024


def _hash_file(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def parser_key(ocr, language):
    """Fingerprint the parser and any known local OCR model."""
    identity = [pypdf.__version__]
    for name in ('audit.py', 'passages.py', 'page_images.py', 'source_cache.py'):
        identity.append(_hash_file(Path(__file__).with_name(name)))
    identity.extend((ocr, language))
    if ocr != 'off':
        # Tesseract's implicit system data search cannot be fingerprinted reliably.
        prefix = os.environ.get('TESSDATA_PREFIX')
        if not prefix:
            local = Path(sys.prefix) / 'tessdata'
            if not local.is_dir():
                return None
            prefix = str(local)
        try:
            import tesserocr
            identity.extend((importlib.metadata.version('pypdfium2'),
                             importlib.metadata.version('Pillow'),
                             importlib.metadata.version('tesserocr'),
                             tesserocr.tesseract_version()))
            for lang in language.split('+'):
                if not lang or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in lang):
                    return None
                identity.append(_hash_file(Path(prefix) / (lang + '.traineddata')))
        except (ImportError, OSError, ValueError, importlib.metadata.PackageNotFoundError):
            return None
    return hashlib.sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()


def key(source_hash, suffix, mode, language):
    parser = parser_key(mode, language)
    if parser is None or not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'O_DIRECTORY'):
        return None
    identity = [source_hash, suffix, parser]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()


def _directory(inventory):
    root = os.open(inventory.resolve(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            os.mkdir('cache', 0o700, dir_fd=root)
            cleanup.register(inventory / 'cache', 'directory')
        except FileExistsError:
            pass
        return os.open('cache', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
    finally:
        os.close(root)


def load(inventory, cache_key):
    if cache_key is None:
        return None
    try:
        directory = _directory(inventory)
        try:
            fd = os.open(cache_key + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size > _LIMIT:
                    return None
                with os.fdopen(fd, 'rb', closefd=False) as stream:
                    raw = stream.read(_LIMIT + 1)
                if len(raw) > _LIMIT:
                    return None
            finally:
                os.close(fd)
        finally:
            os.close(directory)
        envelope = json.loads(raw)
        payload = envelope['payload']
        encoded = json.dumps(payload, ensure_ascii=True, separators=(',', ':')).encode()
        if envelope['sha256'] != _checksum(cache_key, encoded):
            return None
        if not isinstance(payload, dict) or set(payload) != {'header', 'empty_pages', 'ocr', 'passages'}:
            return None
        if not isinstance(payload['header'], str) or not isinstance(payload['empty_pages'], list):
            return None
        if any(type(p) is not int or p < 0 for p in payload['empty_pages']):
            return None
        ocr = payload['ocr']
        if ocr is not None and (not isinstance(ocr, dict) or set(ocr) != {'mode', 'language', 'pages', 'warnings'}
                                or not isinstance(ocr['mode'], str) or not isinstance(ocr['language'], str)
                                or not isinstance(ocr['pages'], list) or not isinstance(ocr['warnings'], list)
                                or any(type(p) is not int or p < 0 for p in ocr['pages'])
                                or any(not isinstance(w, str) for w in ocr['warnings'])):
            return None
        if not isinstance(payload['passages'], list):
            return None
        for row in payload['passages']:
            if (not isinstance(row, list) or len(row) != 7 or not isinstance(row[0], str)
                    or (row[1] is not None and (type(row[1]) is not int or row[1] < 0))
                    or type(row[2]) is not int or row[2] < 1
                    or any(value is not None and not isinstance(value, str) for value in row[3:6])
                    or type(row[6]) is not bool):
                return None
            # OCR passages must retain their page provenance so that anchoring
            # cannot bypass visual verification after a cache hit.
            if row[6] != (ocr is not None and row[1] in ocr['pages']):
                return None
        return payload
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def _checksum(cache_key, encoded):
    fingerprint = hashlib.sha256(cache_key.encode())
    fingerprint.update(encoded)
    return fingerprint.hexdigest()


def store(inventory, cache_key, payload):
    if cache_key is None:
        return
    try:
        path = inventory / 'cache' / (cache_key + '.json')
        if not cleanup.can_write(path):
            return
        encoded = json.dumps(payload, ensure_ascii=True, separators=(',', ':')).encode()
        if len(encoded) > _LIMIT - 128:
            return
        data = b'{"sha256":"' + _checksum(cache_key, encoded).encode() + b'","payload":' + encoded + b'}'
        directory = _directory(inventory)
        name = '.tmp-' + secrets.token_hex(16)
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, cache_key + '.json', src_dir_fd=directory, dst_dir_fd=directory)
                cleanup.register(path, 'cache')
            finally:
                try:
                    os.unlink(name, dir_fd=directory)
                except FileNotFoundError:
                    pass
        finally:
            os.close(directory)
    except (OSError, ValueError, TypeError, RecursionError):
        pass
