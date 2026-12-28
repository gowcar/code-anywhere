"""Global discovery and access only for devices explicitly placed in Trusted Full."""
from src.stdio_mcp import StdioMCP
from .errors import NodeProvisionError
from .manage import inventory
from .policy import load_config
from .proxy import NodeConnection
from .registry import NodeRegistry


class AccountNodes:
    def __init__(self, registry=None):
        self.registry = registry or NodeRegistry()

    def configuration(self, node_id, *, project_id=None):
        node = self.registry.get(node_id)
        if not node or node.get('execution_mode') != 'trusted_full':
            raise PermissionError('This device is not enabled for account-wide Trusted Full access')
        for item in inventory(self.registry.grants, project_id):
            if item['node_id'] != node_id or not item['enabled']:
                continue
            doc = load_config(item['proxy_config'])
            if (doc.get('execution_mode') == 'trusted_full'
                    and doc.get('execution_revision', 0) == node.get('execution_revision', 0)):
                return item['proxy_config'], doc
        raise PermissionError('No enabled, current device access is available')

    async def call(self, node_id, method, params=None, *, project_id=None):
        path, doc = self.configuration(node_id, project_id=project_id)
        connection = NodeConnection(path)
        try:
            info = await connection.call('node.info')
            if (info.get('execution_mode') != 'trusted_full'
                    or info.get('execution_revision', 0) != doc.get('execution_revision', 0)):
                raise NodeProvisionError('stale_execution')
            return info if method == 'node.info' else await connection.call(method, params)
        finally:
            await connection.close()


def build_mcp(nodes=None):
    nodes = nodes or AccountNodes()
    mcp = StdioMCP('code-anywhere-devices', '1.0')

    @mcp.tool()
    async def list_nodes() -> dict:
        """Discover /nodes devices. account_access is true only for owner-enabled Trusted Full; connectivity must be checked with node_info. No pairing credentials are returned."""
        return {'nodes': [{k: n.get(k) for k in ('id', 'name', 'execution_mode')}
                          | {'account_access': n.get('execution_mode') == 'trusted_full'}
                          for n in nodes.registry.all()]}

    @mcp.tool()
    async def node_info(node_id: str) -> dict:
        """Check the named Trusted Full device through its Node Agent. A connection failure does not prove the computer is powered off. Never replace remote files with server files."""
        return await nodes.call(node_id, 'node.info')

    @mcp.tool()
    async def node_read(node_id: str, path: str) -> dict:
        """Read a file on an owner-enabled Trusted Full device, using its login account's file permissions. Use an absolute remote path."""
        return await nodes.call(node_id, 'fs.read', {'path': path})

    @mcp.tool()
    async def node_write(node_id: str, path: str, content: str) -> dict:
        """Atomically write on an owner-enabled Trusted Full device. Preserve user originals unless explicitly authorized. A dispatched uncertain operation must not be replayed."""
        return await nodes.call(node_id, 'fs.write', {'path': path, 'content': content})

    @mcp.tool()
    async def node_shell(node_id: str, command: str, cwd: str, timeout: int = 300) -> dict:
        """Start a command on an owner-enabled Trusted Full device. Returns job_id; poll node_job, never resubmit a running or uncertain command."""
        return await nodes.call(node_id, 'shell.start', {'command': command, 'cwd': cwd, 'timeout': timeout})

    @mcp.tool()
    async def node_job(node_id: str, job_id: str, cursor: int = 0) -> dict:
        """Read the durable status and incremental output of a device job, including after transport reconnection."""
        return await nodes.call(node_id, 'job.status', {'job_id': job_id, 'cursor': cursor})

    @mcp.tool()
    async def node_cancel(node_id: str, job_id: str) -> dict:
        """Cancel the specified job on an owner-enabled Trusted Full device when authorized by the user."""
        return await nodes.call(node_id, 'job.cancel', {'job_id': job_id})

    return mcp


if __name__ == '__main__':
    build_mcp().run()
