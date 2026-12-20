"""Direct HTTP, with no environment proxies, cookies or implicit redirects."""
import gzip
import http.client
import io
import ipaddress
import signal
import socket
import threading
from contextlib import contextmanager
from urllib.parse import urljoin, urlsplit, urlunsplit

from .sources import PUBLIC_HOSTS

MAX_BYTES = 1536 * 1024
MAX_UNPACKED = 3 * 1024 * 1024
LOCAL = {"127.0.0.1", "::1", "localhost"}


def validate_url(url, *, local=False):
    if any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url):
        raise ValueError("URL inválida")
    p = urlsplit(url)
    host = p.hostname
    if not host or p.username is not None or p.fragment or p.port == 0:
        raise ValueError("URL inválida")
    if local:
        if host not in LOCAL or p.scheme not in ("http", "https"):
            raise ValueError("solo loopback")
    elif p.scheme != "https" or any(
            host.rstrip(".") == s or host.rstrip(".").endswith("." + s)
            for s in ("twitter.com", "x.com")):
        raise ValueError("destino no permitido")
    return p


def resolve(host, port, local):
    if local and host == "localhost":
        host = "127.0.0.1"
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for *_, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if local:
            valid = str(ip) in LOCAL
        else:
            valid = ip.is_global and not ip.is_multicast and not ip.is_reserved
        if not valid:
            raise ValueError("dirección no permitida")
    if not addresses:
        raise OSError("sin dirección")
    return addresses


def unpack(data, encoding, limit=MAX_UNPACKED):
    if encoding == "gzip":
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            data = stream.read(limit + 1)
    elif encoding not in ("", "identity"):
        raise ValueError("codificación desconocida")
    if len(data) > limit:
        raise ValueError("respuesta demasiado grande")
    return data


@contextmanager
def deadline(seconds):
    # The single-threaded CLI also bounds DNS and slow streaming responses.
    def expired(*_):
        raise TimeoutError("tiempo agotado")

    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("se requiere el hilo principal")
    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def fetch(url, *, timeout=8, local=False, payload=None, max_bytes=None, follow_redirects=True):
    limit = 256 * 1024 if local else MAX_BYTES
    unpacked_limit = limit if local else MAX_UNPACKED
    if max_bytes is not None:
        if max_bytes <= 0:
            raise ValueError("límite inválido")
        limit = min(limit, max_bytes)
        unpacked_limit = min(unpacked_limit, max_bytes)
    public = not local and payload is None
    redirects = 2 if public and follow_redirects else 0
    headers = {"User-Agent": "ai-reset-sentinel/0.1 (+read-only)", "Accept-Encoding": "gzip"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    with deadline(timeout):
        for hop in range(redirects + 1):
            p = validate_url(url, local=local)
            if public and (p.port not in (None, 443) or not any(
                    p.hostname == host or p.hostname.endswith("." + host)
                    for host in PUBLIC_HOSTS)):
                raise ValueError("fuente o puerto no permitido")
            cls = http.client.HTTPSConnection if p.scheme == "https" else http.client.HTTPConnection
            port = p.port or (443 if p.scheme == "https" else 80)
            addresses = resolve(p.hostname, port, local)
            conn = cls(p.hostname, port, timeout=timeout)

            # Pin the validated sockaddr while retaining the original TLS name.
            def connect(*args, **kwargs):
                for family, kind, proto, _, addr in addresses:
                    sock = socket.socket(family, kind, proto)
                    try:
                        sock.settimeout(timeout)
                        sock.connect(addr)
                        return sock
                    except TimeoutError:
                        sock.close()
                        raise
                    except OSError:
                        sock.close()
                raise OSError("conexión fallida")

            conn._create_connection = connect
            try:
                path = urlunsplit(("", "", p.path or "/", p.query, ""))
                conn.request("POST" if payload is not None else "GET", path, payload, headers)
                with conn.getresponse() as response:
                    if response.status in (301, 302, 303, 307, 308) and hop < redirects:
                        url = urljoin(url, response.getheader("Location") or "")
                        continue
                    if not 200 <= response.status < 300:
                        raise OSError(f"HTTP {response.status}")
                    data = response.read(limit + 1)
                    if len(data) > limit:
                        raise ValueError("descarga demasiado grande")
                    return unpack(data, response.getheader("Content-Encoding", "").lower(),
                                  unpacked_limit)
            finally:
                conn.close()
