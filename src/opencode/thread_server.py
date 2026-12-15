"""Run the upgrade-independent Thread HTTP/SSE gateway in front of OpenCode."""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from aiohttp import web

from .client import OpenCodeClient
from .thread_gateway import ThreadGateway
from .thread_runtime import ThreadRuntime
from .thread_store import ThreadStore


def make_app(config):
    password_file = Path(config['password_file'])
    client = OpenCodeClient(config['upstream'], password_file.read_text().strip())
    store = ThreadStore(Path(config['state']))
    runtime = ThreadRuntime(client, store, tick=config.get('tick_seconds', 2), public_url=config.get('public_url'))
    gateway = ThreadGateway(config['upstream'], client, store, runtime,
                            project_roots=config.get('project_roots', []))
    app = gateway.app()

    async def resources(app):
        await client.__aenter__()
        try:
            info = await client.info()
            if info['version'] != '2.5.1':
                raise RuntimeError('Validate the native API contract before upgrading this gateway')
            for seed in config.get('threads', []):
                native = await client.session(seed['session_id'])
                new = store.resolve(native['id']) is None
                thread = store.register(native, seed['brain'], rotate_after=seed.get('rotate_after', 3))
                if new:
                    await runtime.compactions(thread['active_sid'], baseline=True)
            await runtime.start()
            yield
        finally:
            await runtime.close()
            await client.__aexit__()
            store.close()

    app.cleanup_ctx.insert(0, resources)
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args()
    if args.config.stat().st_mode & 0o077:
        parser.error('Gateway config must be readable only by its owner')
    config = json.loads(args.config.read_text())
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    logging.getLogger('aiohttp.access').setLevel(logging.WARNING)
    web.run_app(make_app(config), host=config.get('host', '127.0.0.1'), port=config.get('port', 19457),
                print=None, access_log=None, shutdown_timeout=5)


if __name__ == '__main__':
    main()
