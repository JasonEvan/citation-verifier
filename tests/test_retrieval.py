import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import retrieval


class Response:
    def __init__(self, status=200, headers=None, body=b''):
        self.status = status
        self.headers = headers or {}
        self.body = body

    def getheader(self, name):
        return self.headers.get(name)

    def read1(self, size):
        part, self.body = self.body[:size], self.body[size:]
        return part

    def close(self):
        pass


@pytest.fixture
def transport(monkeypatch):
    responses = []
    connections = []
    addresses = {'example.org': ['8.8.8.8'], 'other.example': ['1.1.1.1']}

    def resolve(host, port, type):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port)) for ip in addresses[host]]

    class Connection:
        sock = None

        def __init__(self, host, address, timeout):
            self.host, self.address = host, address
            connections.append(self)

        def request(self, method, path, headers):
            self.method, self.path, self.headers = method, path, headers

        def getresponse(self):
            return responses.pop(0)

        def close(self):
            pass

    monkeypatch.setattr(retrieval.socket, 'getaddrinfo', resolve)
    monkeypatch.setattr(retrieval, '_PinnedHTTPSConnection', Connection)
    return responses, connections, addresses


def test_fetch_pins_and_follows_valid_redirect(transport):
    responses, connections, _ = transport
    responses.extend([Response(302, {'Location': 'https://other.example/file'}), Response(body=b'abc')])
    assert retrieval.fetch('https://example.org/start', limit=3, timeout=5) == (b'abc', 'https://other.example/file')
    assert [(c.host, c.address, c.path) for c in connections] == [
        ('example.org', '8.8.8.8', '/start'), ('other.example', '1.1.1.1', '/file')]


@pytest.mark.parametrize('url', [
    'http://example.org/', 'https://user:secret@example.org/',
    'https://example.org:444/', 'https://example.org:/',
    'https://example.org\\@evil.example/', 'https://example.org/\nsecret',
])
def test_rejects_unsafe_url_without_exposing_it(transport, url):
    with pytest.raises(retrieval.FetchError) as error:
        retrieval.fetch(url, limit=10, timeout=5)
    assert url not in str(error.value)
    assert not transport[1]


@pytest.mark.parametrize('ip', ['127.0.0.1', '10.0.0.1', '169.254.169.254', '224.0.0.1'])
def test_rejects_any_nonpublic_dns_answer(transport, ip):
    transport[2]['example.org'].append(ip)
    with pytest.raises(retrieval.FetchError):
        retrieval.fetch('https://example.org/', limit=10, timeout=5)
    assert not transport[1]


def test_redirect_is_revalidated(transport):
    transport[0].append(Response(302, {'Location': 'http://127.0.0.1/'}))
    with pytest.raises(retrieval.FetchError):
        retrieval.fetch('https://example.org/', limit=10, timeout=5)
    assert len(transport[1]) == 1


def test_api_key_never_redirects_or_leaks(transport):
    transport[0].append(Response(302, {'Location': 'https://other.example/'}))
    with pytest.raises(retrieval.FetchError) as error:
        retrieval.fetch('https://example.org/?api_key=secret', limit=10, timeout=5)
    assert error.value.status == 302
    assert 'secret' not in str(error.value)
    assert len(transport[1]) == 1


def test_streamed_size_limit_and_http_status(transport):
    transport[0].extend([Response(body=b'abcd'), Response(404)])
    with pytest.raises(retrieval.FetchError, match='size'):
        retrieval.fetch('https://example.org/', limit=3, timeout=5)
    with pytest.raises(retrieval.FetchError) as error:
        retrieval.fetch('https://example.org/', limit=3, timeout=5)
    assert error.value.status == 404


def test_declared_length_and_truncated_response(transport):
    transport[0].extend([Response(headers={'Content-Length': '11'}),
                         Response(headers={'Content-Length': '3'}, body=b'ab')])
    with pytest.raises(retrieval.FetchError, match='size'):
        retrieval.fetch('https://example.org/', limit=10, timeout=5)
    with pytest.raises(retrieval.FetchError, match='Incomplete'):
        retrieval.fetch('https://example.org/', limit=10, timeout=5)
