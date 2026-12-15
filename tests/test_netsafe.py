# -*- coding: utf-8 -*-
"""測試共用防 SSRF opener：網址驗證、轉址驗證與 urlopen 入口。"""
import socket
import unittest
import urllib.request
from unittest import mock

from studio import netsafe


def _addrinfo(ip):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, "", (ip, 0))]


class TestValidateURL(unittest.TestCase):
    def test_rejects_non_http_schemes_and_missing_host(self):
        for url in ("file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)", "", "http://", "https:///path"):
            with self.subTest(url=url):
                with self.assertRaises(netsafe.UnsafeURLError):
                    netsafe.validate_url(url)

    def test_rejects_local_hosts(self):
        for url in ("http://localhost/a", "http://127.0.0.1:8080/a.png", "http://[::1]/a",
                    "http://0.0.0.0/a", "http://printer.local/a", "http://localhost./a"):
            with self.subTest(url=url):
                with self.assertRaises(netsafe.UnsafeURLError):
                    netsafe.validate_url(url)

    def test_rejects_private_resolved_ips(self):
        for ip in ("10.0.0.5", "127.0.0.1", "169.254.1.1", "172.16.5.4", "192.168.1.10",
                   "::ffff:10.0.0.5", "::ffff:127.0.0.1", "fc00::1", "fe80::1"):
            with self.subTest(ip=ip):
                with mock.patch.object(netsafe.socket, "getaddrinfo", return_value=_addrinfo(ip)):
                    with self.assertRaises(netsafe.UnsafeURLError):
                        netsafe.validate_url("http://public.example.com/a")

    def test_rejects_when_any_resolved_ip_is_private(self):
        infos = _addrinfo("93.184.216.34") + _addrinfo("10.0.0.5")
        with mock.patch.object(netsafe.socket, "getaddrinfo", return_value=infos):
            with self.assertRaises(netsafe.UnsafeURLError):
                netsafe.validate_url("https://mixed.example.com/a")

    def test_allows_public_ip(self):
        with mock.patch.object(netsafe.socket, "getaddrinfo", return_value=_addrinfo("93.184.216.34")) as gi:
            out = netsafe.validate_url("https://example.com:8443/a/b?c=1")
        self.assertEqual(out, "https://example.com:8443/a/b?c=1")
        gi.assert_called_once_with("example.com", None)

    def test_dns_failure_is_rejected(self):
        with mock.patch.object(netsafe.socket, "getaddrinfo", side_effect=OSError("boom")):
            with self.assertRaises(netsafe.UnsafeURLError):
                netsafe.validate_url("https://nope.example.com/")


class TestRedirectHandler(unittest.TestCase):
    def test_redirect_to_internal_is_rejected(self):
        handler = netsafe._PublicOnlyRedirectHandler()
        req = urllib.request.Request("https://example.com/start")
        for target in ("http://127.0.0.1/admin", "//169.254.169.254/latest/meta-data/", "http://[::1]/", "file:///etc/passwd"):
            with self.subTest(target=target):
                with mock.patch.object(netsafe.socket, "getaddrinfo", return_value=_addrinfo("93.184.216.34")):
                    with self.assertRaises(netsafe.UnsafeURLError):
                        handler.redirect_request(req, None, 302, "Found", {}, target)

    def test_redirect_to_public_is_allowed(self):
        handler = netsafe._PublicOnlyRedirectHandler()
        req = urllib.request.Request("https://example.com/start")
        with mock.patch.object(netsafe.socket, "getaddrinfo", return_value=_addrinfo("93.184.216.34")):
            new = handler.redirect_request(req, None, 302, "Found", {}, "https://example.com/next")
        self.assertIsInstance(new, urllib.request.Request)
        self.assertEqual(new.full_url, "https://example.com/next")

    def test_build_opener_installs_redirect_guard(self):
        opener = netsafe.build_opener()
        self.assertTrue(any(isinstance(h, netsafe._PublicOnlyRedirectHandler) for h in opener.handlers))


class _FakeResponse:
    def __init__(self, body=b"ok"):
        self.body = body

    def read(self, *args):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestUrlopen(unittest.TestCase):
    def test_urlopen_validates_before_opening(self):
        fake_opener = mock.MagicMock()
        with mock.patch.object(netsafe, "build_opener") as bo:
            with self.assertRaises(netsafe.UnsafeURLError):
                netsafe.urlopen("http://127.0.0.1:8080/secret", timeout=3, opener=fake_opener)
            with self.assertRaises(netsafe.UnsafeURLError):
                netsafe.urlopen(urllib.request.Request("http://127.0.0.1/secret"), timeout=3, opener=fake_opener)
        fake_opener.open.assert_not_called()
        bo.assert_not_called()

    def test_urlopen_uses_mocked_opener_without_network(self):
        fake_opener = mock.MagicMock()
        fake_opener.open.return_value = _FakeResponse(b"hello")
        with mock.patch.object(netsafe.socket, "getaddrinfo", return_value=_addrinfo("93.184.216.34")):
            with netsafe.urlopen("https://example.com/data", timeout=7, opener=fake_opener) as resp:
                self.assertEqual(resp.read(), b"hello")
        fake_opener.open.assert_called_once_with("https://example.com/data", timeout=7)

    def test_urlopen_builds_default_opener_and_keeps_request(self):
        req = urllib.request.Request("https://example.com/start", headers={"X-Test": "1"}, method="POST", data=b"x")
        fake_opener = mock.MagicMock()
        fake_opener.open.return_value = _FakeResponse()
        with mock.patch.object(netsafe.socket, "getaddrinfo", return_value=_addrinfo("93.184.216.34")), \
             mock.patch.object(netsafe, "build_opener", return_value=fake_opener) as bo:
            netsafe.urlopen(req, timeout=11)
        bo.assert_called_once_with()
        fake_opener.open.assert_called_once_with(req, timeout=11)


if __name__ == "__main__":
    unittest.main()
