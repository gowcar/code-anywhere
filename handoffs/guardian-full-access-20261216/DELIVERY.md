# 默认Full access与misc免重复授权（2026-12-16）

用户先要求“默认的会话的access改为full access”，随后优先要求“misc suunto不要一直授权”。执行范围是本机OpenCode服务与其Guardian项目向导，不是未经授权切换所有CLI运行中权限。

## 已生效

- 原生global opencode.json新增permissions=[{action:"*",resource:"*",effect:"allow"}]；保留其余providers/plugins/凭据字段原值。原生文件监听热加载，无需重启正在运行的OpenCode。
- misc服务器连接目录opencode.json及当前真实Session首条*规则从ask改allow；保留node_*工具allow、服务器shell/文件/子Agent等deny。远程Node的grant、roots/capabilities/secret、SSH、Mac端配置都未修改。
- Guardian新远程项目模板移除覆盖全局偏好的*ask，保留MCP工具allow与服务器回落deny，让新项目继承当前操作员的全局默认，而不是在产品通用安装器里强制所有部署用Full。
- ab3871a代码/文档已推送，33项项目/Node/Thread相关测试通过。只重启Guardian加载向导新默认；Gateway/Runtime/原生OpenCode及全部Agent pane/PID均保持，health10+1恢复。

## 原生实际权限验证

隔离Session不发模型业务消息、不运行真实文件/命令操作；metadata使TopicSync跳过，测试后均归档。

- 默认新本机Session：shell/read/edit/subagent权限请求均effect=allow，无待审批。
- misc策略：node_info/node_fs_read/node_fs_write/skill均effect=allow，无待审批；服务器shell返回effect=deny，隔离保留。
- Permission.create接口HTTP200也可能返回effect=deny，必须检查data.effect；不能只凭HTTP200判断允许。
- 当前实际misc Session权限也回读确认，未来轮换按现有设置继承。UI Auto-accept的浏览器偏好没有代替用户修改；服务器策略已直接允许常规工具。

私有配置备份与result.json/rollout.json在~/.local/state/code-anywhere/full-access-default-20261216/，含敏感配置，不打印、不进Git。

## 尚未完成事项不混入本次交付

CLI旧桥接换代后的首次日志登记缺口与手机原生草稿最终显示验证仍见stability-audit-20261216.md，不能因本次权限已改好称全部稳定性已收口。
