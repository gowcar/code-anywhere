"""One memory API over the authoritative local project or its granted Node."""
from pathlib import Path

from src.project_memory import MemoryConflict, MemoryStore


class MemoryAccess:
    def __init__(self, brain):
        self.brain = brain
        path = Path(brain['path'])
        if path.name != 'PROGRESS.md' or path.parent.name != 'recon' or not path.is_absolute():
            raise ValueError('项目外脑路径无效。')
        self.root = str(path.parent.parent)

    async def call(self, operation, /, **params):
        if operation not in {'search', 'get', 'document', 'summary', 'add', 'revise'}:
            raise ValueError('不支持的记忆操作。')
        if not self.brain.get('node_config'):
            return getattr(MemoryStore(self.root), operation)(**params)
        from src.node_agent.proxy import NodeConnection
        connection = NodeConnection(self.brain['node_config'])
        try:
            info = await connection.call('node.info')
            if 'project-memory-v1' not in info.get('features', []):
                raise ValueError('这台设备的 Agent 尚不支持记忆管理；在节点详情设置默认工作区并启用管理服务，已注册设备可点“更新 Agent”；现有项目和外脑保留。')
            try:
                return await connection.call('memory.write' if operation in {'add', 'revise'} else 'memory.read',
                    {'root': self.root, 'action': operation, 'arguments': params})
            except RuntimeError as exc:
                if str(exc) == 'Node refused the request: MemoryConflict':
                    raise MemoryConflict('记忆已被其他会话修改，请重新查看后再保存。') from None
                if str(exc) == 'Node refused the request: ValueError':
                    raise ValueError('远程项目记忆校验失败，请检查内容、来源与文件格式；原文件未覆盖。') from None
                raise
        finally:
            await connection.close()
