"""Standalone outbound HTTPS connector for an already-paired Node; stdlib only."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

MAX_FRAME = 2 * 1024 * 1024


def envelope(config, project, reply=None):
    value = config['projects'][project]
    if not value.get('enabled'):
        raise PermissionError('Node Project Grant is disabled')
    body = {'node_id': config['node_id'], 'project_id': project, 'time': int(time.time()),
            'nonce': uuid.uuid4().hex, 'reply': reply}
    raw = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    body['signature'] = hmac.new(value['secret'].encode(), raw, hashlib.sha256).hexdigest()
    return body


def post(url, body, timeout=35):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in {'127.0.0.1', '::1'}):
        raise ValueError('Node connection requires HTTPS')
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Node connection URL must not contain credentials or query parameters')
    raw = json.dumps(body, allow_nan=False).encode()
    if len(raw) > MAX_FRAME:
        raise ValueError('Node frame exceeds limit')
    request = urllib.request.Request(url, data=raw, headers={'Content-Type': 'application/json'}, method='POST')
    # A redirect must never forward signed node traffic to an unexpected origin.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    opener = urllib.request.build_opener(NoRedirect)
    with opener.open(request, timeout=timeout) as response:
        data = response.read(MAX_FRAME + 1)
    if len(data) > MAX_FRAME:
        raise ValueError('Node frame exceeds limit')
    return json.loads(data)


async def local_request(socket_path, message):
    writer = None
    try:
        reader, writer = await asyncio.open_unix_connection(socket_path, limit=MAX_FRAME)
        writer.write(json.dumps(message).encode() + b'\n')
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), 20)
        result = json.loads(line)
        if result.get('id') != message['id']:
            raise ValueError('Unexpected node response')
        return result
    finally:
        if writer is not None:
            writer.close()
            await writer.wait_closed()


async def run(config_path, socket_path, url, *, stop=None, retry_base=1):
    reply, delay = None, retry_base
    while stop is None or not stop.is_set():
        try:
            path = Path(config_path)
            if path.stat().st_mode & 0o077:
                raise PermissionError('Node configuration must be owner-only')
            config = json.loads(path.read_text())
            project = next((p for p, g in config.get('projects', {}).items()
                            if g.get('enabled') and len(g.get('secret', '')) >= 32), None)
            if project is None:
                raise PermissionError('No enabled Node Project Grant')
            # Only advertise a usable executor. A stale daemon socket is not an online device.
            health = {'id': uuid.uuid4().hex, 'method': 'node.health', 'params': {}}
            ready = await local_request(socket_path, health)
            if ready.get('result', {}).get('node_id') != config['node_id']:
                raise PermissionError('Node executor identity mismatch')
            result = await asyncio.to_thread(post, url, envelope(config, project, reply))
            reply, delay = None, retry_base
            message = result.get('request')
            if message is not None:
                try:
                    reply = await local_request(socket_path, message)
                except Exception:
                    # A command might already have reached the executor: never dispatch it again.
                    reply = {'id': message['id'], 'error': 'Node executor response unavailable; do not replay this operation'}
        except asyncio.CancelledError:
            raise
        except Exception:
            # Preserve an unacknowledged result, but never rerun the underlying operation.
            await asyncio.sleep(delay + random.random() * min(delay, 1))
            delay = min(30, max(retry_base, delay * 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(Path.home() / '.config/code-anywhere/node-agent.json'))
    parser.add_argument('--socket', default=str(Path.home() / '.local/run/code-anywhere/node.sock'))
    parser.add_argument('--url', required=True)
    args = parser.parse_args()
    asyncio.run(run(args.config, args.socket, args.url))


if __name__ == '__main__':
    main()
