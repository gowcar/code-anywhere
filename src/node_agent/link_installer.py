"""Public code-only installer; pairing keys stay on the already-paired computer."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
from urllib.parse import urlsplit

from aiohttp import web


def public_origin():
    value = os.environ.get('CODE_ANYWHERE_NODE_PUBLIC_URL')
    if not value:
        path = Path.home() / '.config/code-anywhere/projects.json'
        data = json.loads(path.read_text()) if path.exists() else {}
        value = data.get('public_url')
    if not value:
        raise ValueError('Node public HTTPS URL is not configured')
    parsed = urlsplit(value)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Node public HTTPS URL is invalid')
    return value.rstrip('/')


def install_command(node_id):
    from .registry import IDENTIFIER
    if not IDENTIFIER.fullmatch(node_id):
        raise ValueError('Invalid node identity')
    origin = public_origin()
    path = Path.home() / '.config/code-anywhere/projects.json'
    data = json.loads(path.read_text()) if path.exists() else {}
    urls = data.get('node_urls') or [origin + '/ca/node-agent/poll']
    from .link import endpoints
    urls = endpoints({'outbound_urls': urls})
    return ('curl -fsSL ' + shlex.quote(origin + '/ca/node-agent/install.py')
            + ' | python3 - --node ' + shlex.quote(node_id)
            + ''.join(' --url ' + shlex.quote(url) for url in urls))


def installer_source():
    import zlib
    root = Path(__file__).resolve().parents[2]
    files = {'src/__init__.py': ''}
    for path in [root / 'src/project_memory.py', root / 'src/stdio_mcp.py',
                 *sorted((root / 'src/node_agent').glob('*.py'))]:
        files[str(path.relative_to(root))] = path.read_text()
    revision = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:24]
    encoded = base64.b64encode(zlib.compress(json.dumps(files, sort_keys=True).encode())).decode()
    source = Path(__file__).with_name('upgrade.py').read_text()
    return source + '\nmain(' + repr(encoded) + ', ' + repr(revision) + ')\n'


async def installer_response(request):
    return web.Response(text=installer_source(), content_type='text/x-python',
                        headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
