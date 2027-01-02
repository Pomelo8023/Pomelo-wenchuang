# -*- coding: utf-8 -*-
"""本机/局域网访问安全辅助：访问令牌、Host/CSRF 校验、API 地址校验。"""
import hmac
import os
import secrets
import socket
from urllib.parse import urlparse

from config import ROOT

TOKEN_FILE = ROOT / "runtime_token.txt"
_TOKEN_CACHE = None
_LOOPBACK_CLIENTS = {"127.0.0.1", "localhost", "::1", "testclient", "::ffff:127.0.0.1"}
_STATIC_PATHS = {"/style.css", "/app.js", "/plugins.js", "/me.css", "/sw.js", "/favicon.ico", "/logo.svg", "/logo.png"}
_STATIC_PREFIXES = ("/fonts/", "/icons/", "/docs", "/redoc", "/openapi.json")


def get_auth_token() -> str:
    """局域网访问令牌：优先环境变量，其次 runtime_token.txt（自动生成，权限 600）。"""
    global _TOKEN_CACHE
    if _TOKEN_CACHE:
        return _TOKEN_CACHE
    env = (os.environ.get("POMELO_AUTH_TOKEN") or "").strip()
    if env:
        _TOKEN_CACHE = env
        return env
    try:
        if TOKEN_FILE.exists():
            tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
            if tok:
                _TOKEN_CACHE = tok
                return tok
        tok = secrets.token_urlsafe(24)
        TOKEN_FILE.write_text(tok, encoding="utf-8")
        try:
            os.chmod(TOKEN_FILE, 0o600)
        except OSError:
            pass
        _TOKEN_CACHE = tok
        return tok
    except OSError:
        _TOKEN_CACHE = secrets.token_urlsafe(24)
        return _TOKEN_CACHE


def is_loopback_client(host: str) -> bool:
    return (host or "").strip().lower() in _LOOPBACK_CLIENTS


def local_ips() -> set:
    ips = {"127.0.0.1", "localhost", "::1", "testserver"}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    extra = (os.environ.get("POMELO_ALLOWED_HOSTS") or "").strip()
    for item in extra.split(","):
        if item.strip():
            ips.add(item.strip().lower())
    return ips


def host_allowed(host_header: str) -> bool:
    """拒绝 DNS rebinding：Host 必须是本机/localhost/本机 IP。"""
    raw = (host_header or "").strip().lower()
    if not raw:
        return True
    if raw.startswith("["):  # [::1]:8000
        host = raw[1:].split("]", 1)[0]
    else:
        host = raw.rsplit(":", 1)[0] if raw.count(":") == 1 else raw
    return host in local_ips()


def token_ok(supplied: str) -> bool:
    if not supplied:
        return False
    try:
        return hmac.compare_digest(str(supplied), get_auth_token())
    except Exception:
        return False


def is_static_path(path: str) -> bool:
    return path in _STATIC_PATHS or any(path.startswith(p) for p in _STATIC_PREFIXES)


def validate_base_url(url: str) -> str:
    """校验用户填写的 API Base URL，只允许 http/https 且必须有主机名。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if len(raw) > 500 or any(c in raw for c in "\r\n\t"):
        raise ValueError("API 地址长度或字符非法")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("API 地址必须以 http:// 或 https:// 开头，并包含主机名")
    return raw.rstrip("/")
