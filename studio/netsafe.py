# -*- coding: utf-8 -*-

"""全站共用、防 SSRF 的對外 HTTP(S) 抓取工具。

只允許 http/https，且主機解析出的所有 IP 都必須是公網位址；轉址目標同樣逐一跳轉驗證。
"""
import ipaddress
import socket
import urllib.parse
import urllib.request

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


class UnsafeURLError(ValueError):
    """網址不允許對外抓取（非 http(s)、本機或內部網路位址）。"""


def _is_blocked_ip(ip):
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return _is_blocked_ip(ip.ipv4_mapped)
    return bool(
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
        or ip.is_multicast or ip.is_unspecified or not ip.is_global
    )


def validate_url(url):
    """驗證並回傳網址；不允許時 raise UnsafeURLError。"""
    p = urllib.parse.urlparse(str(url or "").strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        raise UnsafeURLError("只支援 http:// 或 https:// 網址")
    host = p.hostname.rstrip(".").lower()
    if host in _LOCAL_HOSTS or host.endswith(".local"):
        raise UnsafeURLError("不允許下載本機位址")
    try:
        literal = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        literal = None
    if literal is not None:
        if _is_blocked_ip(literal):
            raise UnsafeURLError("不允許下載內部網路位址")
        return p.geturl()
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        raise UnsafeURLError("無法解析主機名稱")
    if not infos:
        raise UnsafeURLError("無法解析主機名稱")
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        except ValueError:
            raise UnsafeURLError("不允許下載內部網路位址")
        if _is_blocked_ip(ip):
            raise UnsafeURLError("不允許下載內部網路位址")
    return p.geturl()


class _PublicOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        validate_url(target)
        return super().redirect_request(req, fp, code, msg, headers, target)


def build_opener():
    return urllib.request.build_opener(_PublicOnlyRedirectHandler())


def urlopen(req_or_url, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, opener=None):
    if isinstance(req_or_url, urllib.request.Request):
        validate_url(req_or_url.full_url)
        target = req_or_url
    else:
        target = validate_url(req_or_url)
    if opener is None:
        opener = build_opener()
    return opener.open(target, timeout=timeout)
