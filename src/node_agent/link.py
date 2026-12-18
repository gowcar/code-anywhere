"""Standalone outbound HTTPS connector for an already-paired Node; stdlib only."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

MAX_FRAME = 2 * 1024 * 1024
log = logging.getLogger('code-anywhere.node')


def endpoints(config, fallback=None):
    values = config.get('outbound_urls') or ([fallback] if fallback else [])
    if not isinstance(values, list) or not values:
        raise ValueError('No Node HTTPS endpoints configured')
    result = []
    for value in values:
        parsed = urllib.parse.urlsplit(value)
        if (parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in {'127.0.0.1', '::1'})
                or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError('Node endpoint must be HTTPS without credentials')
        if value not in result:
            result.append(value)
    return result


def failure_reason(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return 'http_' + str(exc.code)
    if isinstance(exc, urllib.error.URLError):
        return 'network_' + type(exc.reason).__name__
    return type(exc).__name__


def report(status, state_path, **changes):
    previous = (status.get('state'), status.get('endpoint'), status.get('reason'))
    status.update(changes, updated_at=time.time())
    if previous != (status.get('state'), status.get('endpoint'), status.get('reason')):
        # Never log request bodies, results, grants, or the exception text.
        log.warning('Node connection %s', json.dumps(status, sort_keys=True))
    if state_path:
        path = Path(state_path)
        temporary = path.with_suffix('.tmp')
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w') as stream:
                json.dump(status, stream)
            os.replace(temporary, path)
        except OSError:
            log.error('Node connection status could not be saved')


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
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(socket_path, limit=MAX_FRAME), 5)
        writer.write(json.dumps(message).encode() + b'\n')
        await asyncio.wait_for(writer.drain(), 5)
        line = await asyncio.wait_for(reader.readline(), 20)
        result = json.loads(line)
        if result.get('id') != message['id']:
            raise ValueError('Unexpected node response')
        return result
    finally:
        if writer is not None:
            writer.close()
            await writer.wait_closed()


async def run(config_path, socket_path, url=None, *, stop=None, retry_base=1,
              status=None, state_path=None, prefer_seconds=60):
    reply, delay = None, retry_base
    status = status if status is not None else {}
    selected, prefer_at, attempted = None, 0, set()
    while stop is None or not stop.is_set():
        endpoint = None
        try:
            path = Path(config_path)
            if path.stat().st_mode & 0o077:
                raise PermissionError('Node configuration must be owner-only')
            config = json.loads(path.read_text())
            urls = endpoints(config, url)
            if selected not in urls or (reply is None and time.monotonic() >= prefer_at):
                selected = urls[0]
                prefer_at = time.monotonic() + prefer_seconds
            endpoint = selected
            project = next((p for p, g in config.get('projects', {}).items()
                            if g.get('enabled') and len(g.get('secret', '')) >= 32), None)
            if project is None:
                raise PermissionError('No enabled Node Project Grant')
            # Only advertise a usable executor. A stale daemon socket is not an online device.
            health = {'id': uuid.uuid4().hex, 'method': 'node.health', 'params': {}}
            ready = await local_request(socket_path, health)
            if ready.get('result', {}).get('node_id') != config['node_id']:
                raise PermissionError('Node executor identity mismatch')
            result = await asyncio.to_thread(post, endpoint, envelope(config, project, reply))
            reply, delay = None, retry_base
            attempted.clear()
            report(status, state_path, state='connected', endpoint=endpoint, reason=None,
                   last_success=time.time(), retry_seconds=0)
            message = result.get('request')
            if message is not None:
                try:
                    reply = await local_request(socket_path, message)
                except Exception:
                    # A command might already have reached the executor: never dispatch it again.
                    reply = {'id': message['id'], 'error': 'Node executor response unavailable; do not replay this operation'}
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Preserve an unacknowledged result, but never rerun the underlying operation.
            reason = failure_reason(exc)
            report(status, state_path, state='reconnecting', endpoint=endpoint, reason=reason,
                   retry_seconds=delay)
            if endpoint is not None:
                attempted.add(endpoint)
                remaining = [candidate for candidate in urls if candidate not in attempted]
                if remaining:
                    selected = remaining[0]
                    continue
            await asyncio.sleep(delay + random.random() * min(delay, 1))
            delay = min(30, max(retry_base, delay * 2))
            attempted.clear()
            selected = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(Path.home() / '.config/code-anywhere/node-agent.json'))
    parser.add_argument('--socket', default=str(Path.home() / '.local/run/code-anywhere/node.sock'))
    parser.add_argument('--url', required=True)
    args = parser.parse_args()
    asyncio.run(run(args.config, args.socket, args.url))


if __name__ == '__main__':
    main()
