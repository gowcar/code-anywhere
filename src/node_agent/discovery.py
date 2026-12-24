"""Discover and check paired devices without granting file or command access."""

import argparse
import asyncio
import json

from src.stdio_mcp import StdioMCP

from .errors import NodeProvisionError, NodeUnavailable
from .provision import Provisioner


def list_devices(registry):
    return {'nodes': [
        {'id': node['id'], 'name': node['name'], 'execution_mode': node.get('execution_mode', 'project')}
        for node in registry.all()
    ]}


async def device_status(provisioner, name):
    nodes = provisioner.registry.all()
    matches = [node for node in nodes if node['id'] == name]
    if not matches:
        matches = [node for node in nodes if node['name'].casefold() == name.casefold()]
    if len(matches) != 1:
        return {'status': 'ambiguous' if matches else 'not_registered',
                'query': name, 'matching_ids': [node['id'] for node in matches]}

    node = matches[0]
    result = {'id': node['id'], 'name': node['name'], 'execution_mode': node.get('execution_mode', 'project')}
    try:
        await asyncio.wait_for(provisioner.health(node), timeout=7)
    except NodeProvisionError as error:
        return {**result, 'status': 'check_failed', 'reason': error.code}
    except PermissionError:
        return {**result, 'status': 'check_failed', 'reason': 'permissions'}
    except (NodeUnavailable, TimeoutError, OSError):
        return {**result, 'status': 'connection_unavailable'}
    except (RuntimeError, ValueError):
        return {**result, 'status': 'check_failed'}
    return {**result, 'status': 'online'}


def build_mcp(provisioner=None):
    provisioner = provisioner or Provisioner()
    mcp = StdioMCP('code-anywhere-node-discovery')

    @mcp.tool(read_only=True)
    async def list_nodes() -> dict:
        """List devices registered in Guardian /nodes. Use when the user names a remote computer. Discovery does not authorize access."""
        return list_devices(provisioner.registry)

    @mcp.tool(read_only=True)
    async def node_status(name: str) -> dict:
        """Check a registered Node Agent by device name or ID. An unavailable connection does not establish whether the device is powered on."""
        return await device_status(provisioner, name)

    return mcp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', nargs='?', const='', metavar='NAME_OR_ID',
                        help='List devices, or check one device, as JSON')
    args = parser.parse_args()
    provisioner = Provisioner()
    if args.json is None:
        build_mcp(provisioner).run()
    else:
        result = (asyncio.run(device_status(provisioner, args.json)) if args.json
                  else list_devices(provisioner.registry))
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
