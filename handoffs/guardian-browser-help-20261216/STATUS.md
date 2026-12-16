# Guardian共享浏览器接管路由修复（2026-12-16）

用户已确认刷新网页后空Topic消失；清理任务已完成，无需网页登录。截图路径Guardian `.attachments/20261216_170621_590082_photo_AQADKhNrG4xBEVV9.jpg`；3个可见名称为“验收归档·Guardian远程项…”、“ca-thread-check-2026121…”、“work-codeanywhere·New…”，均显示No messages yet。

API已确认3个此前验收Topic28891/28977/29012删除成功，再次edit均Topic_id_invalid，但用户侧栏仍有空入口，不能把API删除成功说成用户列表已干净。Bot API没有用户侧完整Topic目录及此类残留入口操作，尝试真实Telegram Web删除，符合shared-browser最后手段边界；WebA/K都未登录。

首次request_browser_help返回unavailable“这个项目没有绑定TG Thread”。根因：浏览器MCP归Runtime的HTTP5000持有，Guardian workspace不在Runtime projects绑定（正确隔离）；request_help只查Runtime projects。另Guardian Topic的完成按钮由Guardian Worker接收，它本地没有Runtime持有的help状态，会假提示成功但不恢复浏览器。

修复d7b9b62：精确匹配配置的Guardian workspace后使用其专属Topic，不扩大其他未绑定项目；保留原始Runtime端口；Guardian完成回调转发Runtime /browser/help/{id}/complete，由持有者释放gate/关闭临时隧道并通知原会话。未知/离线不假报完成。不复制绑定，不改Guardian核心启动依赖。

45专项、500全量通过。重启Runtime/Guardian，实际code-anywhere-telegram-gateway.service和原生OpenCode PID及全部tmux pane/PID保留；health10+1。私有部署证据~/.local/state/code-anywhere/guardian-browser-help-20261216/rollout-result.json。源码同仓同期另有c806ab6（其他会话的liveness单行文案修改），已存在且未覆盖/混入本提交。

上线后重新打开WebA登录页，原生local-sessions request_browser_help已成功，help_id=f1f6d0b0，用户Guardian Topic收到接管按钮；用户随后明确刷新网页即可解决；未登录Telegram，接管f1f6d0b0已通过API取消，状态cancelled。用户没有提供或被索取聊天密码/验证码。接管等待时不要调用browser工具；可调用browser_help_status查询，不要替用户完成接管。

后续：登录完成后新snapshot，进入同一Bot聊天，核对截图3条的实际Topic ID/是否有真实历史。已确认真实Web会话“现有岗位的AI能力新要求”1条user+1条assistant，正式Topic29064；不能因New旧标题或TG没有同步历史就盲删。明确测试/孤立空Topic按用户授权删除，真实关联若确为该入口则纠正名称并解释。

## 用户验证收口

2026-12-16用户回复“我刷新一下网页就好了”，确认空Topic是页面旧列表残留；前面的API删除实际已生效。本轮没有通过网页登录账号、没有执行额外Topic删除或重命名，原生真实会话与Topic29064保留。取消接管请求以关闭临时VNC/隧道并释放模型gate；共享浏览器本身不关闭。以后先刷新验证再考虑更重的交互排查，避免为客户端旧列表要求额外登录。
