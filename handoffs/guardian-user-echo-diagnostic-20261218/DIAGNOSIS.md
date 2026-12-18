# Telegram 原生用户消息重复：只读诊断（2026-12-18）

## 结论

2026-12-18用户提供截图：Work Code Anywhere·OpenCode Topic，同一句AI胜任力问题以👤开头连续出现，均显示23:37，用户表示未操作。

实际是原生API收到一批具有自动化安全扫描/输入fuzz特征的请求，把旧问题写成14条新用户消息；Telegram按不同消息ID正常回显各一次，不是同一个ID被桥接反复发送，也不是会话轮换复制。发起方与入口来源尚未定位，不能认定为公司扫描器或外部攻击者，也不能根据当前401断言当时没有认证风险。

## 时间与证据

- 原文消息时间：2026-12-16 14:28:12 SGT，来自原生Web类消息，不在TG输入队列。
- 14条新消息：2026-12-17 23:36:51.916至23:37:22.103 SGT；正文SHA256与原文相同，消息ID均在原ID后附加引号、模板表达式或shell算术探测片段。诊断没有执行这些字符串。
- 均位于同一个原生Session且仅一个generation，不是轮换重放。
- 原生HTTP日志在2026-12-17 23:36:49.645至23:37:35.115 SGT记录295个请求，含路由、目录和注入式参数探测；多数为400/404/405。此计数不是全系统完整访问量，只是本机已留存的对应窗口日志。
- Bridge投递账本核对：每条新ID有且仅有一个非空telegram_id，共14条实际回显。`:user:files`是附件处理标记，telegram_id为空，不能算第二次发送。
- 14条都不在Telegram输入outbox，排除正常TG用户消息处理链路；异常来自原生HTTP API侧。
- 原生API按assistant类型读取：事件后有两条assistant消息，无任何tool part；没有Shell、Node、浏览器或Connector工具调用记录。实际影响目前证实为对话污染和模型文字回复，不能据此扩张为全系统无其他安全问题的保证。
- 诊断时原生active Session数量0，目标inbox为空，最新用户消息仍停留在此次探测，没有发现继续自动追加。

## 认证与来源限制

只读GET目标Session，直接原生HTTP、内网HTTPS和外网HTTPS当前未带认证均返回401；没有做无认证写入或重放测试。

原生HTTP日志只记录method/url/status等，不含来源IP或User-Agent；当前journal在该窗口没有应用条目。本机OpenResty access.log对目标路径的最后记录在2026-12-16，12-17扫描窗口没有匹配，无法由此追溯直接ALB入口来源。

按smc:logcli技能，以已知test环境和精确域名查询23:35–23:40入口日志，CLI返回target did not match a service or resolvable domain，未获得源地址；未猜服务名、借用浏览器登录或修改平台设置。

## 边界与后续

本轮仅只读诊断和记录，未删14条消息、未重放请求、未更改认证/路由/部署、未向其他会话发消息，浏览器工作继续暂停。

真正需要进一步处理的是扫描或自动请求触发真实AI对话写入：先定位请求源与认证链路，再确定入口隔离/写接口防护，并收紧消息ID输入校验；只调整TG显示去重不能阻止API新建消息。此处是待实施建议，本轮没有执行。

截图本地路径 `.attachments/20261218_111117_584055_photo_AQADqhVrG4sZKVV8.jpg`。vision MCP失败后使用本地view_image读取，关键视觉结论已落本文，未启用共享浏览器。

私有证据 `state/repeated-user-echo-20261218/`：native-user-message-matches.json、delivery-and-execution-result.json、native-http-access-metadata.json、http-scan-summary.json、local-ingress-source.json、final-diagnostic-summary.json，以及未获得结果的ALB查询输出。含消息ID和探测字符串的原始证据不随产品交付提交；没有保存Token或请求认证头。
