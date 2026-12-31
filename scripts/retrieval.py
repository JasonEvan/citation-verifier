"""Bounded HTTPS retrieval with DNS validation and pinned connections."""

import http.client
import ipaddress
import queue
import socket
import ssl
import threading
import time
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit


class FetchError(ValueError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _target(url):
    try:
        if any(ord(c) <= 32 or ord(c) == 127 for c in url) or '\\' in url:
            raise ValueError
        parts = urlsplit(url)
        if parts.scheme.lower() != 'https' or not parts.hostname or parts.username is not None or parts.password is not None:
            raise ValueError
        if parts.port not in (None, 443):
            raise ValueError
        host = parts.hostname.encode('idna').decode('ascii')
        if '%' in host or not host or host == '.':
            raise ValueError
        # Force parsing of bracketed literals and reject ambiguous authority syntax.
        if parts.netloc.endswith(':'):
            raise ValueError
        path = urlunsplit(('', '', parts.path or '/', parts.query, ''))
        path.encode('ascii')
        return host, path
    except (ValueError, UnicodeError):
        raise FetchError('Invalid or unsafe HTTPS URL') from None


def _resolve(host, deadline):
    result = queue.Queue(maxsize=1)

    def resolve():
        try:
            result.put((socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM), None))
        except OSError as exc:
            result.put((None, exc))

    threading.Thread(target=resolve, daemon=True).start()
    try:
        addresses, error = result.get(timeout=max(0, deadline - time.monotonic()))
    except queue.Empty:
        raise FetchError('HTTPS request timed out') from None
    if error or not addresses:
        raise FetchError('Unable to resolve HTTPS host') from None
    ips = []
    try:
        for family, _, _, _, sockaddr in addresses:
            if family not in (socket.AF_INET, socket.AF_INET6):
                raise ValueError
            ip = ipaddress.ip_address(sockaddr[0])
            if (not ip.is_global or ip.is_multicast or ip.is_reserved or
                    (ip.version == 6 and ip.ipv4_mapped and not ip.ipv4_mapped.is_global)):
                raise ValueError
            ips.append(str(ip))
    except ValueError:
        raise FetchError('HTTPS host resolves to an unsafe address') from None
    return ips[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._address = address
        self._pinned_sock = None

    def connect(self):
        self.sock = socket.create_connection((self._address, 443), self.timeout)
        self._pinned_sock = self.sock
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)
        self._pinned_sock = self.sock


def fetch(url: str, *, limit: int, timeout: float) -> tuple[bytes, str]:
    if limit < 0 or timeout <= 0:
        raise FetchError('Invalid retrieval limits')
    deadline = time.monotonic() + timeout
    current = url
    for redirects in range(6):
        host, path = _target(current)
        address = _resolve(host, deadline)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError('HTTPS request timed out')
        conn = _PinnedHTTPSConnection(host, address, remaining)
        expired = threading.Event()

        def abort():
            expired.set()
            sock = getattr(conn, '_pinned_sock', None) or conn.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()

        timer = threading.Timer(remaining, abort)
        timer.daemon = True
        timer.start()
        response = None
        try:
            conn.request('GET', path, headers={'Accept-Encoding': 'identity', 'User-Agent': 'citation-verifier/0.3'})
            response = conn.getresponse()
            status = response.status
            if status in (301, 302, 303, 307, 308):
                if any(key.lower() == 'api_key' for key, _ in parse_qsl(urlsplit(current).query, keep_blank_values=True)):
                    raise FetchError('Redirect refused for authenticated HTTPS request', status)
                location = response.getheader('Location')
                if (not location or redirects == 5 or
                        any(ord(c) <= 32 or ord(c) == 127 for c in location) or '\\' in location):
                    raise FetchError('Invalid or excessive HTTPS redirects', status)
                current = urljoin(current, location)
                continue
            if not 200 <= status < 300:
                raise FetchError('HTTPS request failed', status)
            length = response.getheader('Content-Length')
            if length is not None:
                try:
                    size = int(length)
                    if size < 0:
                        raise ValueError
                except ValueError:
                    raise FetchError('Invalid HTTPS response length') from None
                if size > limit:
                    raise FetchError('HTTPS response exceeds size limit')
            chunks = []
            total = 0
            while True:
                if expired.is_set() or time.monotonic() >= deadline:
                    raise FetchError('HTTPS request timed out')
                chunk = response.read1(min(65536, limit - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise FetchError('HTTPS response exceeds size limit')
                chunks.append(chunk)
            if expired.is_set() or time.monotonic() >= deadline:
                raise FetchError('HTTPS request timed out')
            if length is not None and total != size:
                raise FetchError('Incomplete HTTPS response')
            return b''.join(chunks), current
        except FetchError:
            raise
        except (OSError, ssl.SSLError, http.client.HTTPException, ValueError):
            raise FetchError('HTTPS request timed out' if expired.is_set() else 'HTTPS request failed') from None
        finally:
            timer.cancel()
            if response is not None:
                response.close()
            conn.close()
    raise FetchError('Invalid or excessive HTTPS redirects')
