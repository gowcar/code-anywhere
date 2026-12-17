"""Safe, user-readable errors without transport credentials or payloads."""


class NodeUnavailable(RuntimeError):
    def __init__(self, node, *, uncertain=False):
        self.node, self.uncertain = node, uncertain
        if uncertain:
            message = (f'远程节点「{node}」连接中断：请求已发出，执行结果待确认。'
                       '请勿自动重发写入或命令；已有任务应按 job_id 查询结果。当前 Thread 仍可聊天。')
        else:
            message = (f'远程节点「{node}」不在线或连接不可达，无法读取、写入远程文件或执行远程命令。'
                       '当前 Thread 仍可聊天；请勿改用服务器目录或声称已完成远程操作。')
        super().__init__(message)


class NodeProvisionError(RuntimeError):
    def __init__(self, code):
        self.code = code
        messages = {
            'identity': '远程设备身份与注册记录不一致，已停止操作。',
            'exists': '远程同名目录已经存在，未覆盖已有内容。',
            'scope': '远程工作区与确认的授权范围不一致，已停止操作。',
            'busy': '节点仍有运行中的任务，已保留任务；请稍后重试注册。',
            'platform': '该节点系统暂不支持安装；当前支持 macOS 和有用户 systemd 的 Linux。',
            'service': '节点服务尚未就绪，已有安装保留，可重试检查。',
            'permissions': '远程节点权限不足，无法完成已确认的操作。',
            'invalid': '节点配置或请求无效，未完成操作。',
            'python': '设备需要 Python 3.10 或更新版本；请先安装，再点击重新检查。',
            'ssh_setup': '尚未取得设备 SSH 主机密钥，请检查远程登录、主机地址、端口和网络后重试。',
            'ssh_auth': 'SSH 公钥登录未通过；请在目标设备的对应用户下执行公钥安装命令，再重新检查。',
            'ssh_identity': 'SSH 主机密钥与已确认记录不一致，请核对设备身份后重新配置连接。',
            'removed': '所选节点已移除或尚未完成接入，请返回节点列表重新选择。',
            'stale_execution': '执行权限已在别处变更；本次未覆盖。请返回节点详情，查看当前权限后重新选择。',
            'bootstrap': '已连接设备，但节点检查程序未能运行；这不是节点离线，请联系 Guardian 核对兼容性。',
        }
        super().__init__(messages.get(code, '远程节点配置尚未完成，可检查连接后重试。'))
