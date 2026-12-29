"""Host-owned HTTP egress for macOS task sandboxes."""

import base64
import errno
import http.client
import http.server
import ipaddress
import json
import re
import select
import socket
import ssl
import subprocess
import threading
import time
from dataclasses import dataclass
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit


PROXY_ENV = frozenset(key for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")
                      for key in (name, name.upper()))
START_TIMEOUT = 8
IDLE_TIMEOUT = 300
_TRANSITION = tuple(ipaddress.ip_network(prefix) for prefix in (
    "64:ff9b::/96", "64:ff9b:1::/48", "2001::/32", "2002::/16",
))
_SYNTHETIC = ipaddress.ip_network("198.18.0.0/15")
_RESOLVER_HOST = "cloudflare-dns.com"
_RESOLVER_IP = ipaddress.ip_address("1.1.1.1")
_FALLBACK_RESOLVERS = (
    ("cloudflare-dns.com", ipaddress.ip_address("1.1.1.1"), "/dns-query"),
    ("dns.alidns.com", ipaddress.ip_address("223.5.5.5"), "/resolve"),
    ("dns.google", ipaddress.ip_address("8.8.8.8"), "/resolve"),
)
_LOCAL_NETS_LOCK = threading.Lock()
_LOCAL_NETS_CACHE = (0.0, ())
_LOCAL_NETS_TTL = 15.0


class DestinationDenied(ValueError):
    """The request cannot leave the task."""


class ProxyUnavailable(OSError):
    """The configured egress could not serve this request."""


def _environment_value(environment, name):
    return environment.get(name, environment.get(name.upper()))


def _authority(host, port):
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _socket_address(value):
    address = ipaddress.ip_address(value.split("%", 1)[0])
    return getattr(address, "ipv4_mapped", None) or address


def _system_settings():
    try:
        output = subprocess.run(["/usr/sbin/scutil", "--proxy"], capture_output=True, text=True,
                                timeout=2, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProxyUnavailable("macOS 系统代理设置不可读。") from exc
    return _parse_system_settings(output)


def _parse_system_settings(text):
    values, exceptions = {}, []
    in_exceptions = False
    for line in text.splitlines():
        if match := re.fullmatch(r"  ([A-Za-z0-9_]+) : (.+)", line):
            name, value = match.groups()
            values[name] = value
            in_exceptions = name == "ExceptionsList"
        elif in_exceptions and (match := re.fullmatch(r"    \d+ : (.+)", line)):
            exceptions.append(match[1])
        elif line == "  }":
            in_exceptions = False
    return values, exceptions


def _manual_proxy(settings, key, scheme):
    if settings.get(key + "Enable") != "1":
        return None
    host, port = settings.get(key + "Proxy"), settings.get(key + "Port")
    if not host or not port:
        return None
    return f"{scheme}://{_authority(host.strip('[]'), port)}"


def _canonical_host(name):
    if not name or "%" in name or name.endswith("..") or any(char.isspace() for char in name):
        raise DestinationDenied("Invalid destination")
    name = name.rstrip(".").lower()
    try:
        return str(ipaddress.ip_address(name))
    except ValueError:
        try:
            name = name.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise DestinationDenied("Invalid destination") from exc
    if not re.fullmatch(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*", name):
        raise DestinationDenied("Invalid destination")
    return name


def _local_networks():
    global _LOCAL_NETS_CACHE
    now = time.monotonic()
    with _LOCAL_NETS_LOCK:
        expires, cached = _LOCAL_NETS_CACHE
        if now < expires and cached:
            return list(cached)
    try:
        output = subprocess.run(["/sbin/ifconfig", "-a"], capture_output=True, text=True,
                                timeout=2, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProxyUnavailable("Could not identify local network interfaces") from exc
    networks = []
    for value, mask in re.findall(r"(?m)^\s+inet\s+(\S+)\s+netmask\s+(0x[0-9a-f]+)", output):
        prefix = int(mask, 16).bit_count()
        networks.append(ipaddress.ip_network((value, prefix or 32), strict=False))
    for value, prefix in re.findall(r"(?m)^\s+inet6\s+(\S+)\s+prefixlen\s+(\d+)", output):
        networks.append(ipaddress.ip_network((value.split("%", 1)[0], int(prefix) or 128), strict=False))
    with _LOCAL_NETS_LOCK:
        _LOCAL_NETS_CACHE = (time.monotonic() + _LOCAL_NETS_TTL, tuple(networks))
    return networks


def _public_addresses(host, port, fallback):
    if host == "localhost" or host.endswith((".localhost", ".local")) or "." not in host and ":" not in host:
        raise DestinationDenied("Local destination")
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        records = ()
    local = _local_networks()
    addresses = tuple(dict.fromkeys(_socket_address(sockaddr[0]) for *_, sockaddr in records))
    # A managed proxy can return one synthetic address per domain. A synthetic
    # result is never an outbound destination. Re-resolve the hostname via
    # verified DNS-over-HTTPS and apply exactly the same public-address checks.
    if not _is_address(host):
        addresses = tuple(address for address in addresses if address not in _SYNTHETIC)
        if not addresses:
            addresses = fallback(host)
    if not addresses or any(not address.is_global or address.is_multicast or address.is_reserved
                            or any(address in net for net in (*local, *_TRANSITION))
                            for address in addresses):
        raise DestinationDenied("Local or special-use destination")
    return addresses


def _is_address(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _bypass_proxy(rule, host, port, addresses):
    rule = rule.lstrip().rstrip(".").lower()
    if rule == "*":
        return True
    try:
        network = ipaddress.ip_network(rule, strict=False)
    except ValueError:
        network = None
    if network is not None:
        return all(address in network for address in addresses)
    try:
        parsed = urlsplit("//" + rule.removeprefix("*."))
        name = (parsed.hostname or "").lstrip(".").rstrip(".")
        return bool(name) and parsed.port in (None, port) and (host == name or host.endswith("." + name))
    except ValueError:
        return False


@dataclass(frozen=True)
class Route:
    http: str | None
    https: str | None
    bypass: tuple[str, ...]
    unsupported_auto: bool

    @classmethod
    def from_environment(cls, environment):
        settings, exceptions = _system_settings()
        fallback = _environment_value(environment, "all_proxy")
        socks = _manual_proxy(settings, "SOCKS", "socks5")
        http = _environment_value(environment, "http_proxy") or fallback or _manual_proxy(settings, "HTTP", "http") or socks
        https = _environment_value(environment, "https_proxy") or fallback or _manual_proxy(settings, "HTTPS", "http") or socks
        bypass = _environment_value(environment, "no_proxy")
        rules = exceptions if bypass is None else re.split(r"[,\s]+", bypass)
        automatic = settings.get("ProxyAutoConfigEnable") == "1"
        return cls(http, https, tuple(rule for rule in rules if rule), automatic)

    def upstream(self, scheme, host, port, addresses):
        if any(_bypass_proxy(rule, host, port, addresses) for rule in self.bypass):
            return None
        proxy = self.configured_upstream(scheme)
        if not proxy and self.unsupported_auto:
            raise ProxyUnavailable("PAC and automatic proxy discovery require an explicit proxy endpoint")
        return proxy

    def configured_upstream(self, scheme):
        return self.https if scheme == "https" else self.http


def _received(sock, count):
    result = bytearray()
    while len(result) < count:
        data = sock.recv(count - len(result))
        if not data:
            raise ProxyUnavailable("Upstream proxy ended the handshake")
        result.extend(data)
    return bytes(result)


def _connect_http(sock, target, port, username, password):
    authority = _authority(str(target), port)
    headers = f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n"
    if username is not None:
        userpass = f"{unquote(username)}:{unquote(password or '')}".encode()
        headers += f"Proxy-Authorization: Basic {base64.b64encode(userpass).decode()}\r\n"
    sock.sendall((headers + "\r\n").encode("ascii"))
    response = bytearray()
    while not response.endswith(b"\r\n\r\n"):
        if len(response) >= 16384:
            raise ProxyUnavailable("Upstream proxy response header exceeded its limit")
        response.extend(_received(sock, 1))
    if not re.match(rb"HTTP/1\.[01] 2\d\d(?: |\r\n)", response):
        raise ProxyUnavailable("Upstream proxy rejected the CONNECT request")


def _connect_socks(sock, target, port, username, password):
    method = b"\x02" if username is not None else b"\x00"
    sock.sendall(b"\x05\x01" + method)
    if _received(sock, 2) != b"\x05" + method:
        raise ProxyUnavailable("SOCKS5 upstream rejected authentication mode")
    if username is not None:
        user, secret = unquote(username).encode(), unquote(password or "").encode()
        if not (0 < len(user) < 256 and 0 < len(secret) < 256):
            raise ProxyUnavailable("Invalid SOCKS5 credential length")
        sock.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(secret)]) + secret)
        if _received(sock, 2) != b"\x01\x00":
            raise ProxyUnavailable("SOCKS5 upstream rejected authentication")
    kind = b"\x01" if target.version == 4 else b"\x04"
    sock.sendall(b"\x05\x01\x00" + kind + target.packed + port.to_bytes(2, "big"))
    reply = _received(sock, 4)
    if reply[:3] != b"\x05\x00\x00" or reply[3] not in (1, 3, 4):
        raise ProxyUnavailable("SOCKS5 upstream rejected CONNECT")
    length = _received(sock, 1)[0] if reply[3] == 3 else {1: 4, 4: 16}[reply[3]]
    _received(sock, length + 2)


def _connect(proxy, target, port):
    if proxy is None:
        return socket.create_connection((str(target), port), timeout=START_TIMEOUT)
    try:
        url = urlsplit(proxy if "://" in proxy else "http://" + proxy)
        hostname, upstream_port = url.hostname, url.port
    except ValueError as exc:
        raise ProxyUnavailable("Invalid upstream proxy") from exc
    scheme = "socks5" if url.scheme == "socks" else url.scheme
    if (scheme not in {"http", "https", "socks5", "socks5h"} or not hostname
            or url.path not in {"", "/"} or url.query or url.fragment):
        raise ProxyUnavailable("Unsupported upstream proxy protocol or endpoint")
    default_port = {"http": 80, "https": 443, "socks5": 1080, "socks5h": 1080}[scheme]
    sock = socket.create_connection((hostname, upstream_port or default_port), timeout=START_TIMEOUT)
    try:
        if scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=hostname)
        connect = _connect_http if scheme in {"http", "https"} else _connect_socks
        connect(sock, target, port, url.username, url.password)
        return sock
    except BaseException:
        sock.close()
        raise


def _dns_records(host, family, proxy, *, resolver_host=_RESOLVER_HOST, resolver_ip=_RESOLVER_IP, path="/dns-query"):
    query = urlencode({"name": host, "type": family})
    context = ssl.create_default_context()
    with _connect(proxy, resolver_ip, 443) as connection:
        if isinstance(connection, ssl.SSLSocket):
            from urllib3.util.ssltransport import SSLTransport

            encrypted = SSLTransport(connection, context, server_hostname=resolver_host)
        else:
            encrypted = context.wrap_socket(connection, server_hostname=resolver_host)
        client = http.client.HTTPConnection(resolver_host, 443, timeout=START_TIMEOUT)
        try:
            client.sock = encrypted
            client.request("GET", f"{path}?" + query, headers={"Accept": "application/dns-json"})
            with client.getresponse() as response:
                if response.status != 200:
                    raise ProxyUnavailable("Trusted public DNS returned an error")
                body = response.read(65537)
            if len(body) > 65536:
                raise ProxyUnavailable("Trusted public DNS response exceeded its limit")
            result = json.loads(body)
            if result["Status"] != 0 or result.get("TC"):
                return ()
            return tuple(_socket_address(answer["data"]) for answer in result.get("Answer", ())
                         if answer["type"] == family)
        except (ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
            raise ProxyUnavailable("Invalid response from trusted public DNS") from exc
        finally:
            client.close()


def _trusted_addresses(host, proxy):
    local = _local_networks()
    last_error = None
    resolvers = ((_RESOLVER_HOST, _RESOLVER_IP, "/dns-query"),
                 *(item for item in _FALLBACK_RESOLVERS if item[1] != _RESOLVER_IP))
    for resolver_host, resolver_ip, path in resolvers:
        if any(resolver_ip in network for network in local):
            continue
        try:
            records = (_dns_records(host, 1, proxy, resolver_host=resolver_host, resolver_ip=resolver_ip, path=path)
                       or _dns_records(host, 28, proxy, resolver_host=resolver_host, resolver_ip=resolver_ip, path=path))
            if records:
                return records
        except OSError as exc:
            last_error = exc
            continue
    if last_error is not None:
        raise last_error
    raise ProxyUnavailable("Trusted public DNS returned no address")


def _relay(left, right, stopped):
    relay_timeout = min(IDLE_TIMEOUT, 60)
    for sock in (left, right):
        try:
            sock.settimeout(relay_timeout)
        except OSError:
            pass
    inputs = [left, right]
    deadline = time.monotonic() + IDLE_TIMEOUT
    while inputs and not stopped.is_set() and time.monotonic() < deadline:
        readable = [sock for sock in inputs if isinstance(sock, ssl.SSLSocket) and sock.pending()]
        if not readable:
            readable, _, _ = select.select(inputs, [], [], 0.5)
        for source in readable:
            target = right if source is left else left
            try:
                data = source.recv(65536)
            except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                continue
            if data:
                target.sendall(data)
                deadline = time.monotonic() + IDLE_TIMEOUT
            else:
                inputs.remove(source)
                try:
                    target.shutdown(socket.SHUT_WR)
                except OSError:
                    pass


_HOP_HEADERS = {"connection", "keep-alive", "proxy-connection", "proxy-authenticate", "proxy-authorization", "upgrade"}


class _Request(http.server.BaseHTTPRequestHandler):
    rbufsize = 0
    timeout = START_TIMEOUT
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def handle_expect_100(self):
        # For ordinary HTTP, forward the origin's response before relaying the body.
        return self.command != "CONNECT"

    def _proxy(self, *, tunnel):
        self.close_connection = True
        try:
            url = urlsplit(("//" if tunnel else "") + self.path)
            if (url.username is not None or url.password is not None or url.fragment
                    or (tunnel and (url.path or url.query)) or (not tunnel and url.scheme != "http")):
                raise DestinationDenied("Unsupported request target")
            host, port = _canonical_host(url.hostname), url.port
            if port is None:
                if tunnel:
                    raise DestinationDenied("CONNECT must specify a port")
                port = 80
            if not 1 <= port <= 65535:
                raise DestinationDenied("Invalid destination port")
            addresses = _public_addresses(host, port, self.server.resolve_public)
            proxy = self.server.route.upstream(self.server.scheme, host, port, addresses)
        except ValueError:
            return self.send_error(403, "Destination denied by the Studio task boundary")
        except OSError:
            return self.send_error(502, "Studio could not resolve the destination or select an upstream")

        for address in addresses:
            try:
                remote = _connect(proxy, address, port)
            except OSError:
                continue
            break
        else:
            return self.send_error(502, "Studio could not open the configured egress")

        with remote:
            try:
                if tunnel:
                    self.connection.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                else:
                    self._send_http(remote, url, host, port)
                _relay(self.connection, remote, self.server.stopped)
            except (OSError, UnicodeError):
                pass

    def _send_http(self, remote, url, host, port):
        resource = urlunsplit(("", "", url.path or "/", url.query, ""))
        authority = _authority(host, port) if port != 80 or ":" in host else host
        headers = [f"{self.command} {resource} HTTP/1.1", f"Host: {authority}", "Connection: close"]
        nominated = {field.strip().lower() for value in self.headers.get_all("Connection", [])
                     for field in value.split(",")}
        headers.extend(f"{name}: {value}" for name, value in self.headers.items()
                       if name.lower() not in _HOP_HEADERS | nominated | {"host"})
        remote.sendall(("\r\n".join(headers) + "\r\n\r\n").encode("iso-8859-1"))

    def do_CONNECT(self):
        self._proxy(tunnel=True)

    def do_GET(self):
        self._proxy(tunnel=False)

    do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_GET


class _Listener(http.server.ThreadingHTTPServer):

    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, route, scheme):
        self.route, self.scheme = route, scheme
        self.stopped = threading.Event()
        self.slots = threading.BoundedSemaphore(64)
        self.public_cache = {}
        self.cache_lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _Request)
        # Seatbelt matches the localhost selector for both address families.
        # Own the IPv6 twin of the allowed port as well as the IPv4 listener.
        self.ipv6 = None
        try:
            try:
                ipv6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
                ipv6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                ipv6.bind(("::1", self.server_port))
                self.ipv6 = ipv6
            except OSError as exc:
                if exc.errno not in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
                    if 'ipv6' in locals():
                        ipv6.close()
                    raise
                if 'ipv6' in locals():
                    ipv6.close()
            self.thread = threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            self.thread.start()
        except BaseException:
            if self.ipv6 is not None:
                self.ipv6.close()
            self.server_close()
            raise

    def resolve_public(self, host):
        if not (proxy := self.route.configured_upstream(self.scheme)):
            raise ProxyUnavailable("The system resolver returned no address usable without a proxy")
        with self.cache_lock:
            expires, addresses = self.public_cache.get(host, (0, ()))
        if time.monotonic() >= expires or not addresses:
            addresses = _trusted_addresses(host, proxy)
            if addresses:
                with self.cache_lock:
                    if len(self.public_cache) >= 128:
                        self.public_cache.clear()
                    self.public_cache[host] = (time.monotonic() + 30, addresses)
        return addresses

    def process_request(self, request, client_address):
        if self.slots.acquire(blocking=False):
            try:
                super().process_request(request, client_address)
            except BaseException:
                self.slots.release()
                raise
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def stop(self):
        self.stopped.set()
        self.shutdown()
        self.server_close()
        if self.ipv6 is not None:
            self.ipv6.close()
        self.thread.join(timeout=5)


class TaskProxy:
    """Per-process bridge. Each sandbox may reach only its own listeners."""

    def __init__(self, route):
        self.http = self._listen(route, "http")
        try:
            self.https = self._listen(route, "https") if route.http != route.https else self.http
        except BaseException:
            self.http.stop()
            raise

    @staticmethod
    def _listen(route, scheme):
        for _ in range(16):
            try:
                return _Listener(route, scheme)
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
        raise ProxyUnavailable("Could not reserve a task loopback proxy port")

    @property
    def ports(self):
        return tuple(dict.fromkeys((self.http.server_port, self.https.server_port)))

    def child_environment(self, env):
        http = f"http://127.0.0.1:{self.http.server_port}"
        https = f"http://127.0.0.1:{self.https.server_port}"
        mapping = {"http_proxy": http, "https_proxy": https, "all_proxy": http, "no_proxy": ""}
        return {**env, **{name: mapping[name.lower()] for name in PROXY_ENV},
                "NODE_USE_ENV_PROXY": "1", "STUDIO_TASK_HTTP_PROXY": "1"}

    def stop(self):
        self.http.stop()
        if self.https is not self.http:
            self.https.stop()
