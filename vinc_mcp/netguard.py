# -*- coding: utf-8 -*-
from __future__ import annotations

import ipaddress
import socket
import ssl
import time


class Unresolved(Exception):
    pass


class NotPublic(Exception):
    pass


def public_address(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        if ip.is_site_local:
            return False
        for inner in (ip.ipv4_mapped, ip.sixtofour, (ip.teredo or (None, None))[1]):
            if inner is not None and not public_address(str(inner)):
                return False
    return bool(ip.is_global and not (ip.is_multicast or ip.is_private or ip.is_loopback
                                      or ip.is_link_local or ip.is_reserved
                                      or ip.is_unspecified))


def public_ips(host: str, port: int, resolver=socket.getaddrinfo) -> list[str]:
    try:
        infos = resolver(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise Unresolved(host) from None
    addrs = list(dict.fromkeys(info[4][0] for info in infos))
    if not addrs:
        raise Unresolved(host)
    if not all(public_address(a) for a in addrs):
        raise NotPublic(host)
    return addrs


def tls_connect(ip: str, port: int, host: str, timeout: float):
    end = time.monotonic() + timeout
    raw = socket.create_connection((ip, port), timeout=timeout)
    try:
        raw.settimeout(max(0.001, end - time.monotonic()))
        tls = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
    except Exception:
        raw.close()
        raise
    tls.settimeout(timeout)
    return tls
