"""deploy/static: the SPA server sends the ARCHITECTURE §7 headers and proxies only what it should."""

from __future__ import annotations

import re

import pytest

from .support import DEPLOY_DIR, REPO_ROOT

NGINX_CONF = DEPLOY_DIR / "static" / "nginx.conf"
HEADERS_CONF = DEPLOY_DIR / "static" / "security-headers.conf"
HEADERS_INCLUDE = "include /etc/nginx/stockwright/security-headers.conf;"


def headers() -> dict[str, str]:
    found: dict[str, str] = {}
    for match in re.finditer(r'^add_header\s+(\S+)\s+"([^"]*)"\s+always;', HEADERS_CONF.read_text(), re.M):
        found[match[1]] = match[2]
    return found


def csp_directives(policy: str) -> dict[str, str]:
    return {
        part.strip().split()[0]: " ".join(part.strip().split()[1:])
        for part in policy.split(";")
        if part.strip()
    }


def locations(conf: str) -> dict[str, str]:
    """Location blocks (no nested braces inside them in this config)."""
    return {m[1].strip(): m[2] for m in re.finditer(r"location\s+([^{]+)\{([^}]*)\}", conf)}


def test_security_headers_present() -> None:
    found = headers()
    assert found["X-Content-Type-Options"] == "nosniff"
    assert found["X-Frame-Options"] == "DENY"
    assert found["Referrer-Policy"] == "no-referrer"
    assert found["Strict-Transport-Security"].startswith("max-age=")
    assert "camera=()" in found["Permissions-Policy"]
    assert found["Cross-Origin-Opener-Policy"] == "same-origin"


def test_content_security_policy_is_same_origin_only() -> None:
    policy = headers()["Content-Security-Policy"]
    directives = csp_directives(policy)
    assert directives["default-src"] == "'self'"
    assert directives["frame-ancestors"] == "'none'"
    assert directives["object-src"] == "'none'"
    assert directives["base-uri"] == "'none'"
    assert "unsafe-inline" not in policy
    assert "unsafe-eval" not in policy
    assert "data:" not in policy
    assert "*" not in policy
    assert "http" not in policy


def test_csp_is_at_least_as_strict_as_the_spa_preview_policy() -> None:
    """web/vite.config.ts serves the built SPA with its CSP in e2e; production must not relax it."""
    vite_config = REPO_ROOT / "web" / "vite.config.ts"
    if not vite_config.exists():
        pytest.skip("web/vite.config.ts is not present")
    block = re.search(r"CONTENT_SECURITY_POLICY\s*=\s*\[(.*?)\]", vite_config.read_text(), re.S)
    if block is None:
        pytest.skip("web/vite.config.ts no longer declares CONTENT_SECURITY_POLICY")
    spa = csp_directives("; ".join(re.findall(r'"([^"]+)"', block[1])))
    ours = csp_directives(headers()["Content-Security-Policy"])
    for directive, value in spa.items():
        assert ours.get(directive) == value, (
            f"{directive}: SPA expects {value!r}, server sends {ours.get(directive)!r}"
        )


def test_every_static_location_includes_the_headers() -> None:
    blocks = locations(NGINX_CONF.read_text())
    for name in ("/", "/assets/"):
        assert HEADERS_INCLUDE in blocks[name], name
    # The API sets its own (stricter, JSON-only) headers; adding ours there would duplicate them.
    assert HEADERS_INCLUDE not in blocks["/api/"]


def test_api_proxy_and_internal_endpoints() -> None:
    conf = NGINX_CONF.read_text()
    blocks = locations(conf)
    api = blocks["/api/"]
    assert "proxy_pass http://stockwright_api;" in api
    assert "proxy_set_header X-Request-ID $request_id;" in api
    assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" in api
    assert "server api:8000 resolve" in conf
    # Metrics are internal only.
    assert "return 404" in blocks["= /api/v1/metrics"]
    # The upload cap must stay above STOCKWRIGHT_MAX_UPLOAD_BYTES (25 MiB) plus multipart overhead.
    size = re.search(r"client_max_body_size\s+(\d+)m;", api)
    assert size is not None
    assert int(size[1]) > 25


def test_spa_fallback_and_caching() -> None:
    blocks = locations(NGINX_CONF.read_text())
    assert "try_files $uri $uri/ /index.html;" in blocks["/"]
    assert 'Cache-Control "no-cache"' in blocks["/"]
    assert "immutable" in blocks["/assets/"]


def test_read_only_root_filesystem_compatible() -> None:
    conf = NGINX_CONF.read_text()
    assert "pid /tmp/nginx.pid;" in conf
    for directive in re.findall(r"^\s*(\w+_temp_path)\s+(\S+);", conf, re.M):
        assert directive[1].startswith("/tmp/"), directive  # noqa: S108 - container path
    assert len(re.findall(r"_temp_path\s", conf)) == 5
    assert "listen 8080" in conf  # unprivileged port
    assert "server_tokens off;" in conf


def test_access_log_omits_query_strings() -> None:
    conf = NGINX_CONF.read_text()
    log_format = conf[conf.index("log_format") : conf.index("access_log")]
    assert "$uri" in log_format
    assert "$request_uri" not in log_format
    assert "$args" not in log_format
    assert '"$request"' not in log_format
