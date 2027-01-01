"""Persistent per-inventory cache for public metadata and opt-in OA downloads."""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode, urlsplit

import cleanup
from audit import digest
from retrieval import FetchError, fetch


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class Cache:
    def __init__(self, db, args):
        self.db = db
        self.folder = args.workdir.resolve() / 'papers'
        self.online = args.online
        self.refresh = args.refresh
        self.limit = args.max_mb * 1024 * 1024
        self.timeout = args.timeout
        self.history = []
        db.execute('CREATE TABLE IF NOT EXISTS metadata (url TEXT PRIMARY KEY, fetched TEXT, body TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS downloads (url TEXT PRIMARY KEY, record TEXT)')

    def get_json(self, url):
        row = self.db.execute('SELECT fetched, body FROM metadata WHERE url=?', (url,)).fetchone()
        if row and not self.refresh:
            fetched, body = row
            self.history.append(dict(cached=True, fetched=fetched))
            if body is None:
                raise FetchError('Not found', 404)
            return json.loads(body)
        if not self.online:
            raise FetchError('offline cache miss')
        endpoint = url
        key = None
        if urlsplit(url).hostname == 'api.openalex.org':
            key = os.environ.get('OPENALEX_API_KEY')
            if not key:
                raise FetchError('OPENALEX_API_KEY unavailable')
            endpoint += ('&' if '?' in url else '?') + urlencode({'api_key': key})
        fetched = timestamp()
        try:
            body, _ = fetch(endpoint, limit=4 * 1024 * 1024, timeout=self.timeout)
        except FetchError as exc:
            if exc.status == 404:
                self.db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?,NULL)', (url, fetched))
            raise
        if key and (key.encode() in body or urlencode({'api_key': key}).encode() in body):
            raise FetchError('Credential echoed by provider')
        data = json.loads(body)
        if not isinstance(data, dict):
            raise FetchError('Invalid metadata response')
        self.db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?,?)', (url, fetched, json.dumps(data)))
        self.history.append(dict(cached=False, fetched=fetched))
        return data

    def pdf(self, location, download):
        url = location['url']
        row = self.db.execute('SELECT record FROM downloads WHERE url=?', (url,)).fetchone()
        if row and not (download and self.refresh):
            record = json.loads(row[0])
            path = Path(record['path'])
            if path.is_file() and digest(path) == record['sha256']:
                return record
            raise FetchError('Cached PDF missing or changed; refresh explicitly')
        if not download or not self.online:
            return None
        body, final_url = fetch(url, limit=self.limit, timeout=self.timeout)
        if not body.startswith(b'%PDF-'):
            raise FetchError('OA endpoint did not return PDF data')
        sha = hashlib.sha256(body).hexdigest()
        cleanup.mkdir(self.folder)
        path = self.folder / f'{sha}.pdf'
        if not cleanup.can_write(path):
            raise FetchError('Refusing to overwrite an unowned or changed PDF')
        with NamedTemporaryFile(dir=self.folder, delete=False) as file:
            file.write(body)
        Path(file.name).replace(path)
        cleanup.register(path, 'download')
        record = dict(path=str(path), sha256=sha, origin='open_access', url=url,
                      final_url=final_url, fetched=timestamp(), version=location['version'],
                      license=location['license'])
        self.db.execute('INSERT OR REPLACE INTO downloads VALUES (?,?)', (url, json.dumps(record)))
        return record
