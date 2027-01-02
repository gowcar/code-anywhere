"""Optional separate Guardian renderer, reachable only through Caddy's authenticated Unix route."""
from pathlib import Path
import os

from aiohttp import web
from guardian_web import install
from login import HEADERS


def redirect(path):
    return web.Response(status=303, headers={"Location": path, "Cache-Control": "no-store"})


if __name__ == "__main__":
    os.umask(0o077)
    socket = Path(os.environ["GUARDIAN_SOCKET"])
    if not socket.is_absolute() or socket.parent.stat().st_mode & 0o077:
        raise RuntimeError("Guardian requires a private absolute socket directory")
    app = web.Application(client_max_size=4096)
    install(app, os.environ["ORIGIN"], lambda req: req.headers.get("X-Guardian-Verified") == "1",
            redirect, HEADERS)
    web.run_app(app, path=str(socket), access_log=None)
