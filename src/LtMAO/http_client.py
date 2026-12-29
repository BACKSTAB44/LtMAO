"""Small HTTP(S) client for the hash sync, the updater and the changelog.

requests (with urllib3, charset_normalizer and friends) costs ~15 MB of memory
and a noticeable part of the launch for the handful of requests LtMAO makes.
This keeps what those callers rely on: the same method and response names,
connection reuse, gzip, redirects, the system proxy and verified certificates.
"""
import json
import os
import socket
import ssl
import sys
import threading
import zlib
import http.client
from urllib.parse import unquote, urljoin, urlsplit

USER_AGENT = 'LtMAO'
MAX_REDIRECTS = 10
READ_BLOCK = 64 * 1024
_REDIRECTS = (301, 302, 303, 307, 308)


class RequestError(OSError):
    # Callers print only the class name of errors that have `request`.
    request = None


class ConnectionError(RequestError):
    pass


class SSLError(ConnectionError):
    pass


class Timeout(RequestError):
    pass


class HTTPError(RequestError):
    pass


def _translate(error):
    if isinstance(error, RequestError):
        return error
    if isinstance(error, socket.timeout):
        return Timeout(str(error))
    if isinstance(error, ssl.SSLError):
        return SSLError(str(error))
    return ConnectionError(str(error) or type(error).__name__)


# ------------------------------------------------------------- certificates

_context_lock = threading.Lock()
_context = None
_use_certifi = False


def _ssl_context():
    """The system's certificate store, plus certifi once that was not enough."""
    global _context
    with _context_lock:
        if _context is None:
            try:
                context = ssl.create_default_context()
                use_certifi = _use_certifi
            except ssl.SSLError:
                # One damaged certificate in the Windows store can fail all of it.
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                use_certifi = True
            # Python 3.13 turns on strict X.509 checks, which reject the
            # certificates of some antivirus and company proxies.
            context.verify_flags &= ~getattr(ssl, 'VERIFY_X509_STRICT', 0)
            bundle = os.environ.get('REQUESTS_CA_BUNDLE') or os.environ.get('CURL_CA_BUNDLE')
            if bundle and os.path.exists(bundle):
                if os.path.isdir(bundle):
                    context.load_verify_locations(capath=bundle)
                else:
                    context.load_verify_locations(cafile=bundle)
            if use_certifi:
                import certifi
                context.load_verify_locations(cafile=certifi.where())
            _context = context
        return _context


def _add_certifi():
    """Windows fetches some root certificates only when its own programs need
    them, so the store can be incomplete. Returns False if already added."""
    global _context, _use_certifi
    with _context_lock:
        if _use_certifi:
            return False
        _use_certifi = True
        _context = None
        return True


# ------------------------------------------------------------------ proxies

def _proxy_configured():
    if any(os.environ.get(name) for name in (
        'http_proxy', 'https_proxy', 'all_proxy',
        'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY',
    )):
        return True
    if sys.platform == 'win32':
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\CurrentVersion\Internet Settings',
            ) as key:
                return bool(winreg.QueryValueEx(key, 'ProxyEnable')[0])
        except OSError:
            return False
    return False


def _proxy_for(scheme, host):
    """(proxy host, proxy port, headers for the proxy) or None."""
    if not _proxy_configured():
        return None
    # Only people with a proxy pay for urllib.request.
    from urllib.request import getproxies, proxy_bypass
    if proxy_bypass(host):
        return None
    proxies = getproxies()
    url = proxies.get(scheme) or proxies.get('all')
    if not url:
        return None
    parts = urlsplit(url if '://' in url else 'http://' + url)
    headers = {}
    if parts.username:
        import base64
        credentials = f'{unquote(parts.username)}:{unquote(parts.password or "")}'
        headers['Proxy-Authorization'] = 'Basic ' + base64.b64encode(
            credentials.encode('utf-8')).decode('ascii')
    return parts.hostname, parts.port or 80, headers


def _merge(*headers):
    """Later headers win, whatever the capitalisation."""
    merged = {}
    for group in headers:
        for name, value in (group or {}).items():
            merged[name.lower()] = (name, value)
    return dict(merged.values())


# ----------------------------------------------------------------- response

class Response:
    def __init__(self, url, raw, connection, release):
        self.url = url
        self.status_code = raw.status
        self.reason = raw.reason
        self.headers = raw.headers    # case-insensitive .get()
        self.raw = self               # .raw.tell(): bytes received
        self._source = raw
        self._connection = connection
        self._release = release
        self._received = 0
        self._content = None

    def tell(self):
        return self._received

    def iter_content(self, chunk_size=READ_BLOCK):
        if self._content is not None:
            for start in range(0, len(self._content), chunk_size):
                yield self._content[start:start + chunk_size]
            return
        encoding = (self.headers.get('Content-Encoding') or '').strip().lower()
        if encoding in ('gzip', 'x-gzip'):
            wbits = 16 + zlib.MAX_WBITS
        elif encoding == 'deflate':
            wbits = zlib.MAX_WBITS
        else:
            wbits = None
        decoder = zlib.decompressobj(wbits) if wbits is not None else None
        source = self._source
        try:
            while True:
                if self._connection is None:
                    raise ConnectionError('The response was already closed.')
                data = source.read(chunk_size)
                if not data:
                    break
                first = not self._received
                self._received += len(data)
                if decoder is None:
                    yield data
                    continue
                try:
                    block = decoder.decompress(data)
                except zlib.error:
                    if not (first and encoding == 'deflate'):
                        raise
                    decoder = zlib.decompressobj(-zlib.MAX_WBITS)    # bare deflate
                    block = decoder.decompress(data)
                while decoder.eof and decoder.unused_data:    # several gzip members
                    rest = decoder.unused_data
                    decoder = zlib.decompressobj(wbits)
                    block += decoder.decompress(rest)
                if block:
                    yield block
            # http.client ends quietly when the server hangs up too early.
            if source.length or (decoder is not None and self._received and not decoder.eof):
                raise ConnectionError(f'The download was cut off: {self.url}')
        except (OSError, http.client.HTTPException, zlib.error) as error:
            self.close()
            raise _translate(error) from error
        self._finish()

    @property
    def content(self):
        if self._content is None:
            self._content = b''.join(self.iter_content())
        return self._content

    @property
    def text(self):
        charset = self.headers.get_content_charset() or 'utf-8'
        try:
            return self.content.decode(charset, 'replace')
        except LookupError:
            return self.content.decode('utf-8', 'replace')

    def json(self):
        return json.loads(self.content)

    def raise_for_status(self):
        if self.status_code >= 400:
            kind = 'Client' if self.status_code < 500 else 'Server'
            raise HTTPError(f'{self.status_code} {kind} Error: {self.reason} for url: {self.url}')

    def _finish(self):
        """The whole body was read: the connection can serve another request."""
        connection, self._connection = self._connection, None
        if connection is not None:
            self._release(connection, reusable=not self._source.will_close)

    def close(self):
        connection, self._connection = self._connection, None
        if connection is not None:
            done = self._source.isclosed() and not self._source.length
            self._release(connection, reusable=done and not self._source.will_close)
        self._source.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


# ------------------------------------------------------------------ session

class Session:
    """Keeps connections open between requests to the same server."""

    def __init__(self, keep_alive=True):
        self.headers = {
            'User-Agent': USER_AGENT,
            'Accept-Encoding': 'gzip, deflate',
            'Accept': '*/*',
        }
        self._keep_alive = keep_alive
        self._idle = {}
        self._lock = threading.Lock()

    def get(self, url, headers=None, stream=False, timeout=None, allow_redirects=True):
        return self.request('GET', url, None, headers, stream, timeout, allow_redirects)

    def head(self, url, headers=None, timeout=None, allow_redirects=False):
        return self.request('HEAD', url, None, headers, False, timeout, allow_redirects)

    def post(self, url, data=None, headers=None, stream=False, timeout=None):
        return self.request('POST', url, data, headers, stream, timeout, True)

    def request(self, method, url, data=None, headers=None, stream=False,
                timeout=None, allow_redirects=True):
        connect_timeout, read_timeout = (
            timeout if isinstance(timeout, tuple) else (timeout, timeout))
        headers = _merge(self.headers, headers)
        for _ in range(MAX_REDIRECTS + 1):
            response = self._send(method, url, data, headers, connect_timeout, read_timeout)
            location = response.headers.get('Location')
            if not (allow_redirects and location and response.status_code in _REDIRECTS):
                if not stream:
                    response.content    # read now, so the connection is free again
                return response
            response.content
            url = urljoin(url, location)
            if response.status_code == 303 or (
                    method == 'POST' and response.status_code in (301, 302)):
                method, data = 'GET', None
                headers = {name: value for name, value in headers.items()
                           if not name.lower().startswith('content-')}
        raise ConnectionError(f'Too many redirects: {url}')

    def _send(self, method, url, data, headers, connect_timeout, read_timeout):
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in ('http', 'https') or not parts.hostname:
            raise ConnectionError(f'Unsupported URL: {url}')
        host = parts.hostname
        port = parts.port or (443 if scheme == 'https' else 80)
        path = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
        proxy = _proxy_for(scheme, host)
        if proxy is not None and scheme == 'http':
            path = url
            headers = _merge(headers, proxy[2])
        key = (scheme, host, port, proxy[:2] if proxy else None)

        while True:
            with self._lock:
                idle = self._idle.get(key)
                connection = idle.pop() if idle else None
            reused = connection is not None
            try:
                if connection is None:
                    connection = self._connect(scheme, host, port, proxy, connect_timeout)
                connection.sock.settimeout(read_timeout)
                connection.request(method, path, body=data, headers=headers)
                raw = connection.getresponse()
            except (OSError, http.client.HTTPException) as error:
                if connection is not None:
                    connection.close()
                # A connection that sat idle may have been closed by the server.
                if reused and not isinstance(error, socket.timeout):
                    continue
                if isinstance(error, ssl.SSLCertVerificationError) and _add_certifi():
                    continue
                raise _translate(error) from error

            def release(finished, reusable, key=key):
                if reusable and self._keep_alive and finished.sock is not None:
                    with self._lock:
                        self._idle.setdefault(key, []).append(finished)
                else:
                    finished.close()

            return Response(url, raw, connection, release)

    def _connect(self, scheme, host, port, proxy, timeout):
        target = (proxy[0], proxy[1]) if proxy else (host, port)
        if scheme == 'https':
            connection = http.client.HTTPSConnection(
                *target, timeout=timeout, context=_ssl_context())
            if proxy:
                connection.set_tunnel(host, port, headers=proxy[2])
        else:
            connection = http.client.HTTPConnection(*target, timeout=timeout)
        connection.auto_open = 0    # one place opens connections: here
        try:
            connection.connect()
        except BaseException:
            connection.close()
            raise
        return connection

    def close(self):
        with self._lock:
            idle, self._idle = self._idle, {}
        for connections in idle.values():
            for connection in connections:
                connection.close()


def get(url, headers=None, stream=False, timeout=None):
    """A single request on its own connection."""
    return Session(keep_alive=False).get(url, headers=headers, stream=stream, timeout=timeout)
