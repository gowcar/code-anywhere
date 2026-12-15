"""A reviewable model-picker prototype with one shared server-side profile."""
from __future__ import annotations

import argparse
import asyncio
import copy
import hmac
import json
from pathlib import Path
import time

from aiohttp import web

from .client import OpenCodeClient
from .model_catalog import DEFAULT_PROFILE, model_catalog


def create_app(*, token, profile_path, html_path, fetch_catalog):
    profile_path = Path(profile_path)
    cache = {"time": 0, "data": None}
    lock = asyncio.Lock()

    @web.middleware
    async def authorization(request, handler):
        if not hmac.compare_digest(request.match_info.get("token", "").encode(), token.encode()):
            raise web.HTTPNotFound()
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if origin:
                from urllib.parse import urlsplit
                if urlsplit(origin).netloc != request.host:
                    raise web.HTTPForbidden()
        response = await handler(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
        return response

    app = web.Application(middlewares=[authorization], client_max_size=32768)

    def profile():
        return json.loads(profile_path.read_text()) if profile_path.exists() else copy.deepcopy(DEFAULT_PROFILE)

    async def catalog():
        async with lock:
            if cache["data"] is None or time.monotonic() - cache["time"] >= 60:
                cache["data"] = await fetch_catalog()
                cache["time"] = time.monotonic()
            return cache["data"]

    async def index(request):
        return web.Response(text=Path(html_path).read_text(), content_type="text/html")

    async def data(request):
        try:
            result = await catalog()
        except Exception:
            raise web.HTTPServiceUnavailable(text="模型目录暂不可用，请稍后刷新") from None
        return web.json_response({"catalog": result, "profile": profile()})

    async def save(request):
        body = await request.json()
        if not isinstance(body, dict) or set(body) != {"common", "providers", "view"}:
            raise web.HTTPBadRequest()
        current = await catalog()
        models = {m["key"]: m for m in current["models"]}
        common = body["common"]
        if (not isinstance(common, list) or len(common) > 12 or any(not isinstance(x, str) or x not in models for x in common)
                or len(set(common)) != len(common) or body["view"] not in {"tiers", "common"}):
            raise web.HTTPBadRequest()
        choices = body["providers"]
        if not isinstance(choices, dict) or len(choices) > 500:
            raise web.HTTPBadRequest()
        for key, choice in choices.items():
            if key not in models or not isinstance(choice, dict) or set(choice) != {"version", "provider"}:
                raise web.HTTPBadRequest()
            if not any(v["id"] == choice["version"] and any(p["id"] == choice["provider"] and p["ready"] for p in v["providers"])
                       for v in models[key]["versions"]):
                raise web.HTTPBadRequest()
        profile_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = profile_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n")
        tmp.chmod(0o600)
        tmp.replace(profile_path)
        return web.json_response({"saved": True, "profile": body})

    prefix = "/preview/models/{token}/"
    app.router.add_get(prefix, index)
    app.router.add_get(prefix + "api/data", data)
    app.router.add_post(prefix + "api/profile", save)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--profile-file", type=Path, required=True)
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--port", type=int, default=19456)
    args = parser.parse_args()

    async def discover():
        password = (args.root / "password").read_text().strip()
        async with OpenCodeClient(args.server, password) as client:
            data = await client.request("GET", "/api/model")
            if not data["data"]:
                raise RuntimeError("Native model discovery is warming")
            # Forward only the normalized catalog; native model objects can hold resolved keys.
            return model_catalog(data["data"], deepseek_ready=False)

    app = create_app(token=args.token_file.read_text().strip(), profile_path=args.profile_file,
                     html_path=args.html, fetch_catalog=discover)
    web.run_app(app, host="127.0.0.1", port=args.port, access_log=None, print=None)


if __name__ == "__main__":
    main()
