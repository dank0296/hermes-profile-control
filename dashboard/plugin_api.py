"""Profile Control dashboard plugin.

Mounted at /api/plugins/profile-control/ by the Hermes dashboard.

Reverse-proxies the live Profile Control app on 127.0.0.1:4871 so it is
reachable through the already-published dashboard port (4860 / Tailscale).
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Optional
from urllib.parse import urlencode

try:
    from fastapi import APIRouter, Request, Response
    from fastapi.responses import HTMLResponse, RedirectResponse
except Exception:  # pragma: no cover
    class APIRouter:  # type: ignore
        def api_route(self, *_a, **_k):
            return lambda fn: fn

        def get(self, *_a, **_k):
            return lambda fn: fn

    Request = object  # type: ignore
    Response = object  # type: ignore
    HTMLResponse = object  # type: ignore
    RedirectResponse = object  # type: ignore

router = APIRouter()

UPSTREAM = "http://127.0.0.1:4871"
PREFIX = "/api/plugins/profile-control"
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
}


def _already_prefixed(url: str) -> bool:
    return url.startswith(PREFIX + "/") or url == PREFIX or url.startswith(PREFIX + "?")


def _prefix_root_path(url: str) -> str:
    """Map absolute-root app paths onto the plugin prefix. Idempotent."""
    if not url or not url.startswith("/"):
        return url
    if _already_prefixed(url):
        return url
    # Don't touch dashboard-native routes
    if url.startswith("/api/auth") or url.startswith("/login") and not url.startswith("/login.html"):
        # /login on the PC app should stay under prefix; dashboard login is different host path.
        pass
    if url.startswith("/api/plugins/"):
        return url
    return PREFIX + url


_ATTR_URL_RE = re.compile(
    r"""(?P<attr>\b(?:href|src|action)\s*=\s*)(?P<q>["'])(?P<url>/[^"']*)(?P=q)""",
    re.IGNORECASE,
)
_CSS_URL_RE = re.compile(r"""url\(\s*(?P<q>['"]?)(?P<url>/[^'")\s]+)(?P=q)\s*\)""")
_FETCH_RE = re.compile(r"""fetch\(\s*(?P<q>["'`])(?P<url>/[^"'`]*)(?P=q)""")
_LOC_RE = re.compile(
    r"""location\.href\s*=\s*(?P<q>["'])(?P<url>/[^"']*)(?P=q)"""
)
_SW_RE = re.compile(
    r"""navigator\.serviceWorker\.register\(\s*(?P<q>["'])(?P<url>/[^"']*)(?P=q)"""
)
_STR_API_RE = re.compile(r"""(?P<q>["'`])(?P<url>/api/[^"'`]*)(?P=q)""")


def _rewrite_match_url(m: re.Match) -> str:
    q = m.group("q")
    url = _prefix_root_path(m.group("url"))
    # reconstruct based on which pattern matched
    full = m.group(0)
    if full.startswith("fetch("):
        return f"fetch({q}{url}{q}"
    if full.startswith("location.href"):
        return f"location.href = {q}{url}{q}"
    if "serviceWorker.register" in full:
        return f"navigator.serviceWorker.register({q}{url}{q}"
    if full.lower().startswith("url("):
        return f"url({q}{url}{q})"
    # href/src/action
    attr = m.groupdict().get("attr")
    if attr is not None:
        return f"{attr}{q}{url}{q}"
    # bare quoted /api/... strings
    return f"{q}{url}{q}"


def _rewrite_html(body: bytes, prefix: str = PREFIX) -> bytes:
    try:
        text = body.decode("utf-8")
    except Exception:
        return body

    # Idempotent absolute-root rewrites only
    text = _ATTR_URL_RE.sub(_rewrite_match_url, text)
    text = _CSS_URL_RE.sub(_rewrite_match_url, text)
    text = _FETCH_RE.sub(_rewrite_match_url, text)
    text = _LOC_RE.sub(_rewrite_match_url, text)
    text = _SW_RE.sub(_rewrite_match_url, text)

    # Ensure a single correct base tag so relative assets resolve under the plugin
    text = re.sub(r"<base\b[^>]*>", "", text, flags=re.IGNORECASE)
    if re.search(r"<head\b", text, flags=re.IGNORECASE):
        text = re.sub(
            r"<head\b[^>]*>",
            lambda m: m.group(0) + f'<base href="{prefix}/">',
            text,
            count=1,
            flags=re.IGNORECASE,
        )
    return text.encode("utf-8")


def _rewrite_js(body: bytes, prefix: str = PREFIX) -> bytes:
    try:
        text = body.decode("utf-8")
    except Exception:
        return body
    text = _FETCH_RE.sub(_rewrite_match_url, text)
    text = _LOC_RE.sub(_rewrite_match_url, text)
    text = _SW_RE.sub(_rewrite_match_url, text)
    # quoted absolute API paths only (idempotent via _prefix_root_path)
    text = _STR_API_RE.sub(_rewrite_match_url, text)
    return text.encode("utf-8")


def _rewrite_manifest(body: bytes, prefix: str = PREFIX) -> bytes:
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:
        return body
    data["start_url"] = f"{prefix}/"
    data["scope"] = f"{prefix}/"
    for icon in data.get("icons") or []:
        src = icon.get("src") or ""
        if src.startswith("/"):
            icon["src"] = _prefix_root_path(src)
    for sc in data.get("shortcuts") or []:
        url = sc.get("url") or ""
        if url.startswith("/"):
            sc["url"] = _prefix_root_path(url)
    return json.dumps(data).encode("utf-8")


def _proxy_request(request: Request, path: str, body: bytes = b"") -> Response:
    path = (path or "").lstrip("/")
    # Guard against doubled plugin prefix leaking into upstream path
    doubled = PREFIX.lstrip("/") + "/"
    while path.startswith(doubled):
        path = path[len(doubled) :]
    if path.startswith("api/plugins/profile-control/"):
        path = path[len("api/plugins/profile-control/") :]

    qs = request.url.query
    target = f"{UPSTREAM}/{path}" if path else f"{UPSTREAM}/"
    if qs:
        target = f"{target}?{qs}"

    headers = {
        "X-Hermes-Plugin-Proxy": "1",
        "X-Forwarded-Prefix": PREFIX,
        "Accept": request.headers.get("accept", "*/*"),
        "User-Agent": request.headers.get("user-agent", "hermes-profile-control-proxy"),
    }
    cookie = request.headers.get("cookie")
    if cookie:
        headers["Cookie"] = cookie
    auth = request.headers.get("authorization")
    if auth:
        headers["Authorization"] = auth
    content_type = request.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type

    method = request.method.upper()
    req = urllib.request.Request(
        target,
        data=body if body else None,
        headers=headers,
        method=method,
    )

    opener = urllib.request.build_opener(urllib.request.HTTPRedirectHandler)
    # Do not silently follow redirects to /login for asset requests — surface them.
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
            return None

    opener = urllib.request.build_opener(_NoRedirect)

    try:
        with opener.open(req, timeout=60) as resp:
            raw = resp.read()
            status = resp.status
            resp_headers = {k: v for k, v in resp.headers.items() if k.lower() not in HOP_BY_HOP}
            ctype = (resp_headers.get("Content-Type") or resp_headers.get("content-type") or "").lower()
    except urllib.error.HTTPError as e:
        raw = e.read() if hasattr(e, "read") else str(e.reason).encode()
        status = e.code
        resp_headers = {
            k: v
            for k, v in (e.headers.items() if e.headers else [])
            if k.lower() not in HOP_BY_HOP
        }
        ctype = (resp_headers.get("Content-Type") or "").lower()
        # Rewrite Location on auth redirects so browser stays under plugin prefix
        loc = resp_headers.get("Location") or resp_headers.get("location")
        if loc and loc.startswith("/"):
            resp_headers["Location"] = _prefix_root_path(loc)
    except Exception as e:
        return HTMLResponse(
            f"""<!doctype html><html><body style="font-family:system-ui;padding:24px;background:#0A1428;color:#e8eefc">
            <h1>Profile Control offline</h1>
            <p>Upstream on :4871 is not responding.</p>
            <pre style="opacity:.7">{e}</pre>
            </body></html>""",
            status_code=503,
        )

    # Rewrite payloads so the app works under the plugin prefix
    if "text/html" in ctype or (not path and status == 200 and raw[:1] == b"<"):
        raw = _rewrite_html(raw, PREFIX)
        resp_headers["Content-Type"] = "text/html; charset=utf-8"
    elif path.endswith(".js") or "javascript" in ctype:
        # Only rewrite if it actually looks like JS — not a login HTML body
        if raw.lstrip().startswith(b"<!") or raw.lstrip().startswith(b"<html"):
            # Upstream returned HTML for a JS URL (auth bounce). Fix auth upstream.
            raw = _rewrite_html(raw, PREFIX)
            resp_headers["Content-Type"] = "text/html; charset=utf-8"
            status = 401
        else:
            raw = _rewrite_js(raw, PREFIX)
            resp_headers["Content-Type"] = "application/javascript; charset=utf-8"
    elif path.endswith("manifest.webmanifest") or "manifest" in ctype:
        raw = _rewrite_manifest(raw, PREFIX)
        resp_headers["Content-Type"] = "application/manifest+json"
    elif path.endswith(".css") or "text/css" in ctype:
        resp_headers["Content-Type"] = "text/css; charset=utf-8"

    resp_headers.pop("Content-Length", None)
    resp_headers.pop("content-length", None)

    # Prevent stale CSS/JS while iterating
    if path.endswith((".css", ".js", ".html")) or path in ("", "index.html"):
        resp_headers["Cache-Control"] = "no-store, max-age=0"

    set_cookie = resp_headers.pop("Set-Cookie", None) or resp_headers.pop("set-cookie", None)
    response = Response(content=raw, status_code=status, headers=resp_headers)
    if set_cookie:
        response.headers.append(
            "set-cookie",
            set_cookie.replace("Path=/", f"Path={PREFIX}/"),
        )
    return response


@router.get("/")
async def root(request: Request):
    return await proxy_async(request, "")


@router.get("/app")
async def app_redirect():
    return RedirectResponse(url=f"{PREFIX}/", status_code=302)


@router.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
async def proxy_async(request: Request, path: str = ""):
    body = b""
    if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        body = await request.body()
    return _proxy_request(request, path, body)
