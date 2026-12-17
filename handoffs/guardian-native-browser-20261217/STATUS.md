# 原生浏览器：用户暂停时的真实状态（2026-12-17）

用户要求给部署的OpenCode配备浏览器，参考Buddy，并问Google外的SeaTalk/Confluence。实现及线上验证过程中，用户得知OpenCode自带browser后说“哦哦哦，那是不是opencode自带了browser啊，那先不用动了吧？？”；已立即停止进一步实现、排障和部署，只收尾自己的验收资源，暂保留已经上线的配置和代码，没有自行回滚。

## 内置与新增能力

内置 `opencode.browser` 来自独立OpenCode工程 `packages/plugin-browser/src/index.ts`、tools.ts、skill.ts，控制OpenCode桌面App里的附加浏览器，工具多为 `browser.*` code mode。它确实内置，不等于只部署Web服务就已经有一个服务器浏览器。

新增服务器适配在产品仓库：3b5c9ce实现、7e23a56修冷启动和资源检查、03c4d85修内置命名冲突。三次均已推送main，当前代码03c4d85已上线，期间仅更新Runtime，未重启原生、Gateway、Guardian或现有Agent。47个 `ca_browser_*` 工具，含44个官方PlaywrightMCP0.0.83工具及接管、状态、资源检查。原生内置同名工具保持。文档 `docs/NATIVE-BROWSER.md`。

源文件 `src/native_browser.py`、browser_pool.py、session_hub.py，插件 `plugins/code-anywhere-v2/`。使用真实执行Session/message/call/tool签名并回读running状态，按稳定逻辑Thread租槽位；同项目不同Thread不共用标签操作。全部项目仍共享同一登录身份，没有OS级账号隔离。接管走原Thread Topic并通知当前代，手机接管尚未真人验证。

## 验收结果与未解决项

- Python初轮613全量通过；新增冷启动等回归后42相关通过，原生插件JS通过，包括与桌面命名共存、图片内容转换、来源防冒名、跨代复用、接管暂停/回调归属、无WS握手租用回收及未知动作不重放。
- 首Thread真实模型经ca_browser_resource_check/navigate/snapshot/type/click/tabs/take_screenshot完成本机fixture交互，Nova按钮结果、第二标签切换关闭与PNG图片15141B均成功。
- 第二Thread同目录独立运行，实际租到不同的浏览器槽位；导航、快照、输入Echo成功，点击等待stable超过官方默认5000ms而失败。只读CDP核对其fixture标签visibility=hidden、另一个旧fixture标签visible；第一Thread页面保留Hello Nova，没有串DOM。
- 尚未修复后台页点击的问题。用户暂停前仅调查到Buddy设置action timeout20000，而本适配仍默认5000、CDP连接默认30000；尚未写入前台激活/超时改进。不要自动重试真实业务写操作，不把首Thread成功当双Thread全流程完成。
- 首次冷启动约33秒，旧20秒门限误报503；已修为60秒、同槽位串行启动、启动时更新时间防idle回收；该修复已上线。
- 内置桌面namespace曾覆盖5个同名导航/点击等工具，后改ca_独立前缀，真实导航与点击已经通过，不能再沿用旧browser_navigate命名指引。

## 已收尾

归档3个独立验收Session，退休2个验收Thread，停止自己创建的2个PlaywrightMCP客户端及本地fixture HTTP服务，保留全部Chromium/profile、登录资料和用户业务会话；租用沿现有20秒宽限期归还。未向现有业务会话发测试消息，未做账号登录、业务写入、Cookie清理或Buddy发布。

私有证据 `state/native-browser-20261217/`：acceptance-session-final-result.json、second-acceptance-session-final-result.json、parallel-lease-result.json、parallel-fixture-dom.json、pause-cleanup-result.json及fixture截图。包含会话引用的私有文件不提交产品仓库。

## Connector实际范围

已在当前全局Buddy配置增加 `buddy_seatalk_*` allow，Token实目录13项SeaTalk全部readOnlyHint=true；原生模型只调用find_people查本人，返回1条，未读聊天、未发送或审批。现有3个业务Session的Google、SeaTalk与新增服务器浏览器权限均allow；旧work Session只追加本次能力规则，原Node和Google规则保留。

Confluence：Buddy工程docs/SPACE_CONFLUENCE_CONNECTOR.md明确Account Token暂不开放；buddy-tool-registry.mjs仅agent_turn注册SPACE/Confluence，实目录Confluence=0。当前不能经这个外部Token调用，未复制PAT或借内部Turn grant。Google全局配置保持。

后续仅在用户明确要求继续或撤回时行动，不根据旧“下一步真实验收”自行恢复。
