"""Task proxy routing and real Seatbelt client coverage."""

import errno
import ipaddress
import json
import os
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


STUDIO = Path(__file__).resolve().parents[1]
if str(STUDIO) not in sys.path:
    sys.path.insert(0, str(STUDIO))

from engine_core import isolation, task_proxy


PUBLIC = ipaddress.ip_address("93.184.216.34")


class ProxyRoutingTest(unittest.TestCase):
    def test_manual_system_proxies_and_environment_precedence(self):
        system = '''<dictionary> {
  ExceptionsList : <array> {
    0 : *.direct.example
    1 : 93.184.216.0/24
  }
  HTTPEnable : 1
  HTTPPort : 7897
  HTTPProxy : 127.0.0.1
  HTTPSEnable : 1
  HTTPSPort : 7898
  HTTPSProxy : ::1
  SOCKSEnable : 1
  SOCKSPort : 7899
  SOCKSProxy : localhost
  __SCOPED__ : <dictionary> {
    utun0 : <dictionary> {
      HTTPEnable : 0
    }
  }
}'''
        settings = task_proxy._parse_system_settings(system)
        with patch.object(task_proxy, "_system_settings", return_value=settings):
            default = task_proxy.Route.from_environment({})
            override = task_proxy.Route.from_environment({
                "HTTP_PROXY": "http://ignored:7897", "http_proxy": "http://lower:7897",
                "all_proxy": "socks5h://fallback:1080", "NO_PROXY": "upper.example", "no_proxy": "",
            })
            named = task_proxy.Route.from_environment({"HTTPS_PROXY": "https://env:7898"})
        self.assertEqual((default.http, default.https), ("http://127.0.0.1:7897", "http://[::1]:7898"))
        self.assertEqual(default.bypass, ("*.direct.example", "93.184.216.0/24"))
        self.assertIsNone(default.upstream("http", "any.example", 80, (PUBLIC,)))
        self.assertEqual((override.http, override.https, override.bypass),
                         ("http://lower:7897", "socks5h://fallback:1080", ()))
        self.assertEqual(named.https, "https://env:7898")
        with patch.object(task_proxy, "_system_settings", return_value=({"ProxyAutoConfigEnable": "1"}, [])):
            auto = task_proxy.Route.from_environment({"NO_PROXY": "direct.example:443"})
        self.assertIsNone(auto.upstream("https", "direct.example", 443, (PUBLIC,)))
        with self.assertRaises(task_proxy.ProxyUnavailable):
            auto.upstream("https", "direct.example", 444, (PUBLIC,))

    def test_fake_and_private_dns_answers_do_not_become_upstream_addresses(self):
        def records(*addresses):
            return [(None, None, None, None, (address, 443)) for address in addresses]

        with patch.object(task_proxy, "_local_networks", return_value=[ipaddress.ip_network("17.4.60.0/24")]):
            with patch.object(task_proxy.socket, "getaddrinfo", return_value=records("198.18.1.4")):
                self.assertEqual(task_proxy._public_addresses("external.example", 443, lambda _host: (PUBLIC,)), (PUBLIC,))
                with self.assertRaises(task_proxy.DestinationDenied):
                    task_proxy._public_addresses("198.18.1.4", 443, lambda _host: self.fail("numeric fake-IP was re-resolved"))
                with self.assertRaises(task_proxy.DestinationDenied):
                    task_proxy._public_addresses("internal.example", 443, lambda _host: (ipaddress.ip_address("10.0.0.1"),))
            for local in ("127.0.0.1", "::ffff:127.0.0.1", "17.4.60.4", "64:ff9b::7f00:1"):
                with (self.subTest(local=local),
                      patch.object(task_proxy.socket, "getaddrinfo", return_value=records(str(PUBLIC), local)),
                      self.assertRaises(task_proxy.DestinationDenied)):
                    task_proxy._public_addresses("mixed.example", 443, lambda _host: self.fail("private DNS was bypassed"))

    def test_socks5_requests_numeric_target(self):
        client, upstream = socket.socketpair()
        with client, upstream:
            upstream.sendall(b"\x05\x00\x05\x00\x00\x01" + bytes(6))
            task_proxy._connect_socks(client, PUBLIC, 443, None, None)
            self.assertEqual(task_proxy._received(upstream, 13),
                             b"\x05\x01\x00\x05\x01\x00\x01" + PUBLIC.packed + (443).to_bytes(2, "big"))

    def test_linux_does_not_start_or_look_up_the_macos_proxy(self):
        with (patch.object(isolation.sys, "platform", "linux"), patch.object(isolation, "_linux_spawn") as launch,
              patch.object(task_proxy.Route, "from_environment") as proxy):
            isolation.spawn(["/bin/true"], Path.cwd(), {}, python=sys.executable)
        launch.assert_called_once()
        proxy.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "Uses the macOS dual-loopback bridge")
    def test_no_proxy_selects_direct_public_egress_and_broken_upstream_does_not_fall_back(self):
        route = task_proxy.Route("http://offline.fixture:7897", None, ("direct.fixture:80",), False)
        bridge = task_proxy.TaskProxy(route)
        self.addCleanup(bridge.stop)
        targets = []

        def dial(proxy, address, port):
            targets.append((proxy, address, port))
            if proxy:
                raise task_proxy.ProxyUnavailable("fixture upstream is offline")
            local, remote = socket.socketpair()
            with remote:
                remote.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            return local

        # CONNECT gives a deterministic setup status without opening any public socket.
        with (patch.object(task_proxy, "_public_addresses", return_value=(PUBLIC,)),
              patch.object(task_proxy, "_connect", side_effect=dial)):
            for host, status in (("direct.fixture", b"200"), ("proxy.fixture", b"502")):
                with (socket.create_connection(("127.0.0.1", bridge.http.server_port), timeout=3) as client,
                      client.makefile("rb") as response):
                    client.sendall(f"CONNECT {host}:80 HTTP/1.1\r\nHost: {host}:80\r\n\r\n".encode())
                    self.assertEqual(response.readline().split()[1], status)
        self.assertEqual(targets, [(None, PUBLIC, 80), (route.http, PUBLIC, 80)])


@unittest.skipUnless(sys.platform == "darwin", "Requires macOS Seatbelt")
class ProxyKernelTest(unittest.TestCase):
    def test_python_child_and_desktop_node_use_managed_proxy_without_local_access(self):
        runtime = Path("/Applications/DeepSeek Harness.app/Contents")
        executable = runtime / "MacOS/DeepSeek Harness"
        if not executable.is_file():
            self.skipTest("The default desktop Harness is not installed")
        if subprocess.run([str(isolation.SEATBELT), "-p", "(version 1) (allow default)", "/usr/bin/true"],
                          capture_output=True).returncode:
            self.skipTest("The surrounding process sandbox disallows nested Seatbelt")
        targets, resources = [], []

        class Upstream(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(10)
                targets.append(self.rfile.readline().decode().split()[1])
                while self.rfile.readline() != b"\r\n":
                    pass
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                resources.append(self.rfile.readline().decode().split()[1])
                while self.rfile.readline() != b"\r\n":
                    pass
                self.wfile.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 11\r\n\r\npublic-only")

        with (socketserver.ThreadingTCPServer(("127.0.0.1", 0), Upstream) as upstream,
              socket.socket() as listener4, socket.socket(socket.AF_INET6) as listener6,
              tempfile.TemporaryDirectory() as directory):
            upstream.daemon_threads = True
            worker = threading.Thread(target=upstream.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
            worker.start()
            listener4.bind(("127.0.0.1", 0))
            listener4.listen()
            listener6.bind(("::1", 0))
            listener6.listen()
            work = Path(directory).resolve()
            python = sys.executable
            (work / "tmp").mkdir()
            script = '''
import json, os, socket, subprocess, sys, urllib.error, urllib.request
executable, upstream, local4, local6 = sys.argv[1:]
for key in ('http_proxy','https_proxy','all_proxy','no_proxy'):
    assert os.environ[key] == os.environ[key.upper()]
for address, port in [('127.0.0.1', upstream), ('127.0.0.1', local4), ('::1', local6)]:
    try:
        socket.create_connection((address, int(port)), timeout=2).close()
    except OSError:
        pass
    else:
        raise AssertionError('direct connection left the task bridge')
for target in [f'127.0.0.1:{local4}', f'[::1]:{local6}', 'private.fixture.example']:
    proxies = {'http': os.environ['HTTP_PROXY']}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    try:
        opener.open(f'http://{target}/private', timeout=3)
    except urllib.error.HTTPError as error:
        assert error.code == 403
    else:
        raise AssertionError('the bridge forwarded a local destination')
assert urllib.request.urlopen('http://public.fixture.example/python', timeout=10).read() == b'public-only'
node = "fetch('http://public.fixture.example/node').then(async response => {if (await response.text() !== 'public-only') process.exit(3)}).catch(error => {console.error(error); process.exit(4)})"
subprocess.run([executable, '-e', node], env={**os.environ, 'ELECTRON_RUN_AS_NODE': '1'}, check=True)
print(json.dumps({'python': True, 'node': True}))
'''
            original = socket.getaddrinfo

            def resolve(host, port, *args, **kwargs):
                address = {"public.fixture.example": "198.18.2.4", "private.fixture.example": "127.0.0.1"}.get(host, host)
                return original(address, port, *args, **kwargs)

            port = upstream.server_address[1]
            settings = {"HTTPEnable": "1", "HTTPProxy": "127.0.0.1", "HTTPPort": str(port)}
            try:
                with (patch.object(task_proxy, "_system_settings", return_value=(settings, [])),
                      patch.object(isolation.config, "load_environment", return_value={}),
                      patch.object(socket, "getaddrinfo", side_effect=resolve),
                      patch.object(task_proxy, "_trusted_addresses", return_value=(PUBLIC,)) as trusted):
                    env = isolation.child_environment(work, {"PATH": os.environ.get("PATH", os.defpath),
                                                               "NO_PROXY": "127.0.0.1,::1,private.fixture.example"},
                                                      python=python)
                    process = isolation.spawn([python, "-c", script, str(executable), str(port),
                                               str(listener4.getsockname()[1]), str(listener6.getsockname()[1])],
                                              work, env, python=python, extra_read=(runtime,), agent=True,
                                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    ports = process.studio_task_proxy.ports
                    try:
                        for bridge_port in ports:
                            with socket.socket(socket.AF_INET6) as other, self.assertRaises(OSError) as error:
                                other.bind(("::1", bridge_port))
                            self.assertEqual(error.exception.errno, errno.EADDRINUSE)
                        stdout, stderr = process.communicate(timeout=25)
                        self.assertEqual(process.returncode, 0, stderr)
                        self.assertEqual(json.loads(stdout), {"python": True, "node": True})
                        trusted.assert_called_once_with("public.fixture.example", f"http://127.0.0.1:{port}")
                    finally:
                        isolation.terminate(process)
                    for bridge_port in ports:
                        with self.assertRaises(ConnectionRefusedError):
                            socket.create_connection(("127.0.0.1", bridge_port), timeout=2)
                self.assertEqual(targets, [f"{PUBLIC}:80"] * 2)
                self.assertEqual(resources, ["/python", "/node"])
            finally:
                upstream.shutdown()
                worker.join()
