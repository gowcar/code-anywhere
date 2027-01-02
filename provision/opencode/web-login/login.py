"""Single-user form login for Caddy forward_auth. Run behind the local Unix socket only."""
import base64
import hmac
import html
import os
from pathlib import Path
import re
import secrets
import time
import sqlite3
from contextlib import closing
from urllib.parse import urlencode

from aiohttp import web


def archived_thread(path):
    matched = re.fullmatch(r"/api/session/(ses_[a-zA-Z0-9_-]+)(?:/.*)?", path.partition("?")[0])
    if not matched:
        return None
    db = Path(os.environ["SESSION_DB"]).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True, timeout=2)) as conn:
        row = conn.execute(
            """SELECT coalesce(json_extract(metadata,'$.workmate_thread'),
                               json_extract(metadata,'$.code_anywhere_thread'),
                               json_extract(metadata,'$.workmate_retired'))
               FROM session_v2 WHERE id=? AND time_archived IS NOT NULL""",
            (matched[1],),
        ).fetchone()
    return row[0] if row else None


def landing(origin, thread):
    db = Path(os.environ['THREAD_DB']).as_uri() + '?mode=ro'
    with closing(sqlite3.connect(db, uri=True, timeout=2)) as conn:
        row = conn.execute('SELECT active_sid FROM logical_threads WHERE id=?', (thread,)).fetchone()
    if not row or not re.fullmatch(r'ses_[a-zA-Z0-9_-]+', row[0]):
        return '/index.html'
    server = base64.urlsafe_b64encode(origin.encode()).decode().rstrip('=')
    return f'/server/{server}/session/{row[0]}'


PREFIX = "/auth/workmate"
COOKIE = "__Host-workmate"
TTL = 7 * 86400
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def destination(value):
    # Only OpenCode routes. Never reflect a URL, token or login query.
    path = value.partition("?")[0]
    if path == PREFIX + "/guardian":
        return path
    if re.fullmatch(r"/auth/workmate/current/thr_[a-f0-9]{32}", path):
        return path
    if re.fullmatch(r"/(?:server|session|settings)(?:/[a-zA-Z0-9_.~-]+)*/?", path):
        return path
    return "/"


def app_for(origin, password, clock=time.monotonic):
    if not password or not origin.startswith("https://"):
        raise ValueError("HTTPS origin and a password are required")
    basic = b"Basic " + base64.b64encode(b"opencode:" + password)
    page = Path(__file__).with_name("login.html").read_text()
    sessions = {}
    failures = {}
    app = web.Application(client_max_size=4096)

    def form(target, status=200, message="", logout=False):
        body = (page.replace("@@target@@", html.escape(destination(target), quote=True))
                .replace("@@message@@", html.escape(message))
                .replace("@@origin@@", html.escape(origin[8:]))
                .replace("@@action@@", PREFIX + ("/logout" if logout else "/login"))
                .replace("@@button@@", "退出登录" if logout else "登录")
                .replace("@@input@@", "" if logout else '<label>访问密码<input name="password" type="password" required autofocus autocomplete="current-password"></label>'))
        return web.Response(text=body, content_type="text/html", headers=HEADERS, status=status)

    def redirect(target):
        return web.Response(status=303, headers={"Location": target, "Cache-Control": "no-store"})

    async def check(req):
        token = req.cookies.get(COOKIE, "")
        path = req.headers.get("X-Forwarded-Uri", "/")
        via_api = path.startswith("/api/") and hmac.compare_digest(
            req.headers.get("Authorization", "").encode(), basic)
        if sessions.get(token, -1) > clock() or via_api:
            if req.headers.get("X-Forwarded-Method") not in ("GET", "HEAD", "OPTIONS"):
                thread = archived_thread(path)
                if thread:
                    return web.json_response({"message": "已归档，请打开该项目的当前主会话",
                                              "current": PREFIX + "/current/" + thread},
                                             status=409, headers=HEADERS)
            # This response is private to Caddy. It must never be a public route.
            return web.Response(status=204, headers={"Authorization": basic.decode()})
        if (req.headers.get("X-Forwarded-Method") in ("GET", "HEAD") and
                not path.startswith(("/api/", "/_assets/", "/assets/")) and
                ("text/html" in req.headers.get("Accept", "") or path == "/")):
            return redirect(PREFIX + "/login?" + urlencode({"next": destination(path)}))
        return web.Response(status=401, headers=HEADERS)

    async def signin(req):
        if req.method in ("GET", "HEAD"):
            return form(req.query.get("next", "/"))
        if req.headers.get("Origin") != origin or req.content_type != "application/x-www-form-urlencoded":
            return web.Response(status=403, headers=HEADERS)
        data = await req.post()
        now = clock()
        ip = req.headers.get("X-Workmate-IP", "local")
        target = destination(data.get("next", "/"))
        for key, (_, until) in list(failures.items()):
            if until <= now:
                del failures[key]
        count, until = failures.get(ip, (0, now + 60))
        if count >= 8 or len(failures) >= 4096:
            return form(target, 429, "尝试次数过多，请稍后再试。")
        if not hmac.compare_digest(data.get("password", "").encode(), password):
            failures[ip] = (count + 1, until)
            return form(target, 401, "密码不正确，请重试。")
        failures.pop(ip, None)
        for key, expiry in list(sessions.items()):
            if expiry <= now:
                del sessions[key]
        sessions.pop(req.cookies.get(COOKIE), None)
        if len(sessions) >= 128:
            del sessions[next(iter(sessions))]
        token = secrets.token_urlsafe(32)
        sessions[token] = now + TTL
        res = redirect(target)
        res.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="Lax", path="/", max_age=TTL)
        return res

    async def signout(req):
        if req.method in ("GET", "HEAD"):
            return form("/", logout=True)
        if req.headers.get("Origin") != origin:
            return web.Response(status=403, headers=HEADERS)
        sessions.pop(req.cookies.get(COOKIE), None)
        res = redirect(PREFIX + "/login")
        res.set_cookie(COOKIE, "", max_age=0, secure=True, httponly=True, samesite="Lax", path="/")
        return res

    async def home(req):
        if sessions.get(req.cookies.get(COOKIE), -1) <= clock():
            return redirect(PREFIX + "/login?" + urlencode({"next": destination(req.path)}))
        if req.path == "/" and os.environ.get("WEB_GUARDIAN") == "1":
            return redirect(PREFIX + "/guardian")
        try:
            return redirect(landing(origin, req.match_info.get("thread", os.environ["LANDING_THREAD"])))
        except sqlite3.Error:
            return redirect("/index.html")

    if os.environ.get("WEB_GUARDIAN") == "1":
        from guardian_web import install
        install(app, origin, lambda req: sessions.get(req.cookies.get(COOKIE), -1) > clock(), redirect, HEADERS)
    app.router.add_get("/", home)
    app.router.add_get(PREFIX + "/current/{thread}", home)
    app.router.add_get("/check", check)
    for route, handler in [("/login", signin), ("/logout", signout)]:
        app.router.add_get(PREFIX + route, handler)
        app.router.add_post(PREFIX + route, handler)
    return app


if __name__ == "__main__":
    os.umask(0o077)
    app = app_for(os.environ["ORIGIN"], Path(os.environ["PASSWORD_FILE"]).read_bytes().strip())
    web.run_app(app, path=os.environ["LOGIN_SOCKET"], access_log=None)
