"""SSRF 防护回归：内网字面量 / 非点分写法 / 端口白名单 / DNS 重绑 / userinfo。

这些用例守的是「合规网页爬虫绝不能被当成内网探测器」这条红线：白名单里的
域名也可能被 DNS 重绑到 169.254.169.254（云元数据）或 127.0.0.1（同机服务），
因此预检必须解析**全部** A/AAAA 记录逐个判定，且解析失败一律 fail-closed。

全部为纯函数 / 构造级用例，DNS 用 monkeypatch 伪造，不发任何真实请求。
"""
import os
import socket
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import settings  # noqa: E402
from app.services.sources.base import CrawlConfig  # noqa: E402
from app.services.sources.web_crawler import (  # noqa: E402
    ComplianceError,
    ComplianceGuard,
    _is_private_host,
)


@pytest.fixture
def guard(monkeypatch):
    """白名单含 example.com、端口 80/443、禁止本地地址的标准护栏。"""
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_DOMAINS", "example.com")
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOW_LOCAL", False)
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_PORTS", "80,443")
    return ComplianceGuard(CrawlConfig(source="web", category="bank"))


def _fake_dns(monkeypatch, ip: str):
    """把 DNS 解析结果钉死成指定 IP（模拟 DNS 重绑 / 恶意解析）。"""
    def _fake_getaddrinfo(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    monkeypatch.setattr("app.services.sources.web_crawler.socket.getaddrinfo",
                        _fake_getaddrinfo)


# ============ 字面量判定 ============
@pytest.mark.parametrize("host", [
    "127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "0.0.0.0",
    "::1", "localhost", "localhost.localdomain", "LOCALHOST",
    "2130706433",     # 十进制写法等价 127.0.0.1
    "127.1",          # 短写
    "0x7f000001",     # 十六进制
    "127.0.0.1.",     # 尾部点
])
def test_private_host_literals_are_detected(host):
    assert _is_private_host(host) is True, f"{host} 应被判为内网/环回"


@pytest.mark.parametrize("host", [
    "example.com", "data.example.org", "8.8.8.8", "1.2.3.4",
])
def test_public_hosts_are_not_flagged(host):
    assert _is_private_host(host) is False


# ============ 端口白名单 ============
def test_port_outside_whitelist_is_rejected(guard):
    with pytest.raises(ComplianceError) as exc:
        guard.check("https://example.com:6379/data")
    assert "端口" in str(exc.value) and "6379" in str(exc.value)


def test_default_ports_are_allowed(guard, monkeypatch):
    _fake_dns(monkeypatch, "8.8.8.8")
    assert guard.check("https://example.com/banks") == "http"
    assert guard.check("http://example.com/banks") == "http"


# ============ 域名白名单 / userinfo ============
def test_domain_outside_whitelist_is_rejected(guard, monkeypatch):
    _fake_dns(monkeypatch, "8.8.8.8")
    with pytest.raises(ComplianceError) as exc:
        guard.check("https://evil.test/banks")
    assert "不在" in str(exc.value)


def test_subdomain_of_whitelist_is_allowed(guard, monkeypatch):
    _fake_dns(monkeypatch, "8.8.8.8")
    assert guard.check("https://data.example.com/banks") == "http"


def test_userinfo_url_is_rejected(guard):
    with pytest.raises(ComplianceError) as exc:
        guard.check("https://user:pass@example.com/banks")
    assert "userinfo" in str(exc.value)


def test_unsupported_scheme_is_rejected(guard):
    with pytest.raises(ComplianceError) as exc:
        guard.check("ftp://example.com/banks")
    assert "协议" in str(exc.value)


# ============ DNS 重绑 ============
def test_dns_resolving_to_loopback_is_rejected(guard, monkeypatch):
    _fake_dns(monkeypatch, "127.0.0.1")
    with pytest.raises(ComplianceError) as exc:
        guard.check("https://example.com/banks")
    assert "内网地址" in str(exc.value)


def test_dns_resolving_to_cloud_metadata_is_rejected(guard, monkeypatch):
    _fake_dns(monkeypatch, "169.254.169.254")
    with pytest.raises(ComplianceError) as exc:
        guard.check("https://example.com/latest/meta-data")
    assert "内网地址" in str(exc.value)


def test_dns_with_mixed_records_is_rejected_if_any_is_private(guard, monkeypatch):
    """只要有一条 A/AAAA 落到内网就拒绝——不能只看第一条。"""
    def _fake_getaddrinfo(host, port, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port)),
        ]
    monkeypatch.setattr("app.services.sources.web_crawler.socket.getaddrinfo",
                        _fake_getaddrinfo)
    with pytest.raises(ComplianceError):
        guard.check("https://example.com/banks")


def test_dns_failure_fails_closed(guard, monkeypatch):
    def _boom(*args, **kwargs):
        raise socket.gaierror("temporary failure in name resolution")
    monkeypatch.setattr("app.services.sources.web_crawler.socket.getaddrinfo", _boom)
    with pytest.raises(ComplianceError) as exc:
        guard.check("https://example.com/banks")
    assert "fail-closed" in str(exc.value)


# ============ 本地调试开关 ============
def test_allow_local_opens_loopback_only_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_DOMAINS", "localhost")
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOW_LOCAL", True)
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_PORTS", "80,443")
    g = ComplianceGuard(CrawlConfig(source="web"))
    assert g.check("http://localhost/banks") == "http"


# ============ file:// 路径越界 ============
def test_file_url_outside_demo_root_is_rejected(guard):
    with pytest.raises(ComplianceError) as exc:
        guard.check("file:///etc/passwd")
    assert "越界" in str(exc.value)


def test_file_url_inside_demo_root_is_allowed(guard):
    """离线镜像必须照常可跑——这是无外网评审环境的兜底能力。"""
    from app.services.sources.web_crawler import DEMO_ROOT
    idx = DEMO_ROOT / "banks" / "index.html"
    if not idx.is_file():  # 精简部署没有镜像时跳过，不把「缺 fixture」判成失败
        pytest.skip("离线镜像缺失")
    assert guard.check(idx.as_uri()) == "file"
