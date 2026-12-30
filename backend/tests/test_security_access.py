# -*- coding: utf-8 -*-
"""访问安全：Host 白名单、令牌、二维码不泄令牌、API 地址校验。"""
import security


def test_host_allowed_blocks_dns_rebinding():
    assert security.host_allowed("127.0.0.1:8000")
    assert security.host_allowed("localhost:8000")
    assert not security.host_allowed("evil.example:8000")


def test_validate_base_url():
    assert security.validate_base_url("https://api.example.com/v1/") == "https://api.example.com/v1"
    for bad in ("ftp://x", "not-a-url", "javascript:alert(1)", "https://x\ny", "https://" + "a" * 600):
        try:
            security.validate_base_url(bad)
            assert False, bad
        except ValueError:
            pass


def test_auth_token_roundtrip(monkeypatch):
    monkeypatch.setattr(security, "_TOKEN_CACHE", None)
    monkeypatch.setenv("POMELO_AUTH_TOKEN", "test-token-123")
    assert security.get_auth_token() == "test-token-123"
    assert security.token_ok("test-token-123")
    assert not security.token_ok("wrong")
    assert not security.token_ok("")


def test_common_security_headers_present():
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app) as client:
        r = client.get("/health")
    assert r.status_code == 200
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "SAMEORIGIN"
    assert r.headers.get("referrer-policy") == "no-referrer"
