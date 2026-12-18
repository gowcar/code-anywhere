# OpenCode/TG 异常重复输入彻查（2026-12-18）

## 结论

目前最有证据支持的候选解释是：**SPScan 类扫描从 non-live 真实流量样本取得旧请求及认证，修改字段后经 ALB 重放；OpenCode 把不同 ID 收成新消息，TG 各回显一次。** 前半段的具体采样记录与扫描任务尚未取得，不能当作本次逐跳链路已证实。

这已超出“看起来像扫描”的初步判断：已取得两台 ALB 节点原始记录，并找到 Information Security 官方文档对 UA、时段、流量抽样与 non-live 保留认证的直接说明。正式的扫描任务 ID、出口映射和当次 Basic/Cookie 原始头未取得，不冒称安全团队已逐任务确认。

**尚未止血或部署防护。** 本轮按彻查范围保全证据、核查源码与数据库；未删除消息、重放业务请求、修改入口或认证、重启服务，也未代用户联系安全团队。浏览器开发继续暂停。

## 发生了什么

| 项目 | 核查结果 |
|---|---|
| 入口 | `code.buddy.test.shopee.io`，ALB Listener 493159，test/sg，实例 `alb-7k8cwjp9` |
| 转发 | 两台已确认 ALB 节点 → 原生 OpenCode `10.71.1.34:8000`，没有经过本机 OpenResty |
| 刷屏窗口 | 2026-12-17 23:36:49–23:37:35（SGT，UTC+8） |
| 该窗口扫描源地址 | 日志记录 `143.92.74.132`（834 次）、`143.92.74.163`（746 次） |
| 该窗口总量 | 1,580 次扫描相关请求；另有 46 次正常访问/健康探测，不能混算 |
| 扫描 UA | `Shopee Application Security Team SPScan-Mnt/Scanner1.0 SPScan-Node/Scanner1.0`；部分请求也在 fuzz UA 自身 |
| 发送接口 | 精确目标 prompt：237 次 POST 200、18 次 POST 400；另有路径变种被拒绝 |
| 实际新增 | 14 条用户消息，同一原生 Session、同一 generation |
| 原文 | 来自 2026-12-16 14:28:12 的旧问题，14 条正文 SHA256 与原文一致；metadata 也完整复用 |
| TG | 14 个新 ID 各有且只有 1 个真实发送回执；均不在 TG 输入 outbox |

日志的“源地址”是入口记录的出口/转发地址，不等同于已确定扫描器原机或某个员工。官方页面列出的是其他 GCP 节点地址，未直接列这两个出口，出口映射仍待安全平台侧确认。

## 为什么它知道旧问题、为什么认证没有拦住

Information Security 官方页《Black Box Scanner - Scanning Features》，pageId **1676218303**，v32，更新 **2026-06-30**，明确说明：

- 扫描来源是每日增量采样的近期真实请求，包含活跃接口和 Session Cookie。
- **non-live 扫描携带认证 Token；live 扫描移除认证相关 Header。**
- non-live 每日 22:00 至次日 09:30 扫描。
- UA 用 SPScan、SPScan-Mnt/Scanner1.0、SPScan-Node/Scanner1.0 等标记。
- 方法可包括 GET、POST、PUT；扫描会实际调用写接口。

这与本事件的时间、UA、旧正文/metadata 复用和成功访问吻合。部署承载真实工作会话，但域名/ALB 环境登记为 **test**，因此会被按 non-live 处理；“测试入口”没有把后端工作会话变成隔离测试数据。

原生源码和运行状态核查：

- 原生进程自 2026-12-17 00:12 持续运行，认证密码存在；部署二进制 hash 与交付一致。
- 入口 ALB 没有注入固定 Authorization，OAuth2 proxy 关闭；原生负责认证。
- 原生接受 Basic、有效配对 Session Cookie/Token，以及 `auth_token` 查询；prompt 不在票据型路由免认证列表。
- 该批日志没有 `auth_token=` 查询。Web 客户端正常请求在有保存凭据时用 Basic Header，因此 Basic 是有源码依据的可能载体；历史头未落盘，不能排除 Cookie/配对 Token。
- 当前匿名 GET 在直连、内网和外网入口均 401；这只能证明当前要求认证，不能单独证明历史请求身份。

因此，**“采样到有效登录信息后重放”是证据最吻合的解释；未发现匿名绕过证据，但没有原始认证头，不能精确还原当次载体。** 这与 Google/Buddy 的工具授权 prompt 无关；没有发现本次触发 Google、SeaTalk 或其他 Connector 调用。

## 为什么 237 次成功只有 14 条新消息

原生按消息 ID 做幂等去重。源码 `session/inbox.ts` 的 reconcile 会返回已存在的同 Session、同类型消息，不准备第二份 payload；大多数重放沿用旧 ID，因此响应成功但不会新增一条。

当前 ID schema **只要求以 `msg_` 开头**。扫描修改 ID 时附加了引号、模板和算术探测片段，仍通过校验；新的 ID 绕过旧 ID 去重，形成 14 条新消息。prompt 默认唤醒模型，导致后续两条文字回复。

这是“合法认证下的重放被当成真实用户操作”，不是 Telegram 多发，未发现轮换复制、模型自动复述或本机定时任务造成此次异常的证据。237 次成功与 14 条新增的差别有幂等实现和实际数据库记录支撑；日志没有保存每次请求体，不把每一个 200 都臆测成可逐条还原的 payload。

这些注入式片段是保存下来的 ID 数据。没有据此执行任何片段，也没有证据表明这些表达式在服务器执行成功。

## 影响面：包含读取，不能只算刷屏

继续提取当前及当日轮转日志，筛出 **11,239 条扫描相关记录**（11,204 条有 SPScan 标记，另 35 条来自已识别出口、无该标记/字段异常），时间 **12-17 19:27:21 至 12-18 04:09:11**。这是保留日志的筛选结果，不冒称所有历史流量。

- 成功 API 请求集中在 **12-17 22:19:28–23:37:35**。
- 目标会话消息接口成功读取 **127 次**，参数为 `limit=40`，因此扫描系统获得了最近消息接口的响应；没有保存响应正文，不能逐次证明实际返回哪 40 条。
- 会话列表成功读取 144 次，另有项目、位置、运行状态、inbox、自动化列表、运行中的 shell 列表等读取；会话列表可涉及其他项目的元信息，不能称完全没有读取其他项目信息。
- 全部成功非 GET 请求只有两类：目标 prompt 237 次，以及 `opencode.goal/get` 145 次。后者经源码确认只读存储；`GET /api/shell` 也是列出已有命令，不是执行 Shell。
- 未发现扫描源成功调用 Shell 创建、浏览器、Connector、凭据读取、文件 API、部署或删除接口。
- `/etc/passwd`、`/.git/config` 等探测虽有 200，返回类型是 `text/html`；源码确认未命中的路径会回退到 WebUI 的 `index.html`。**不能把这些 200 说成密码文件或 Git 配置泄露。**
- 在 **12-17 19:00–12-18 05:00** 全原生库检查 28 条用户消息，只有本目标会话的 14 条带异常 ID；其他业务和此前受控验收会话的正常活动不能混算为此次影响。
- 目标会话新增 **2 条 assistant**，无 tool part；未发现本次 Shell、Node、浏览器或 Connector 工具执行。其他受控验收/正常业务会话本来存在工具调用，不据此扩大或隐瞒本次影响。
- 后续保留日志中的扫描探测仍持续到 **12-18 04:09:11**，均 401；目标会话在此次之后没有新的用户消息。最终 API 回读 active=0、目标 inbox=0，全库 inbox 为空。

这不是“外部攻击者已拿到全部数据”的证据，也不能承诺全系统绝对无泄露；已证实的是扫描链路获得真实会话/元信息响应并污染真实对话。

## 已保全的证据与日志盲点

Guardian 私有 `state/repeated-user-echo-20261218/`，目录 0700、文件 0600：

- 原生日志、本机 OpenResty 日志、Bridge/Thread 一致性 SQLite 快照和原始 hash manifest。
- 两台 ALB 节点本站窗口及扩窗原始日志、ALB 元数据；扩展文件 SHA256 见 `expanded-evidence-manifest.json`。
- `alb-attribution-summary.json`、`alb-full-scanner-summary.json`、`native-broader-impact-audit.json`。
- `native-user-message-matches.json`、投递账本核对和 HTTP 元数据。
- Confluence SPScan 相关页的必要摘录与版本元数据。

没有保全整个原生凭据数据库，也没有输出密码、Token、Cookie 或认证 Header；私有原始日志不提交 Git。

原生 `errorResponseLogger` 默认关闭成功请求日志，故先前的 **295 条只是错误样本等不完整本机记录**。不能说只有 295 次，也没有“已经证明返回 400 后还写入”的结论。集中 LogDB 虽能查询同节点其他项目，却没有本站 source；通过 PAM 直接只读提取节点文件才取得证据，不能把集中查询为空当作入口未收到。

## 下一步可执行的防复发措施（尚未实施）

1. **平台侧正式排除真实工作入口/写接口。** 官方文档提供排除登记及安全团队通知流程；准备好的核对材料见同目录 `SECURITY-COORDINATION.md`。需要平台确认任务 ID、采样点、出口映射和排除生效，不能自己宣布已加入名单。
2. **应用侧限制重放。** 对新写请求在业务落库前验证 ID 格式/长度，并设计有有效期、绑定会话与请求内容的一次性写入凭据；保留精确请求重试幂等。不全局收紧旧 schema 以免读不了既有历史，也不靠正文相同就拒绝用户正常重复提问。
3. **入口、认证及审计一起收口。** 把真实工作流量与会被携认证扫描的 test 流量采集链路隔开，补所有写操作的成功/拒绝审计，只记来源、方法、规范化路径、认证方式和结果，不记录秘密。仅换密码只能让旧样本失效，新正常请求再次被采样仍可能复发；仅封两个出口或匹配 UA 也不是稳定的身份与重放防线。

本轮没有实施上述配置或代码变更。只隐藏 TG 回显不能阻止扫描写入、模型消耗和真实工具风险，因此不能作为结案修复。

## 原始依据

- Confluence：Black Box Scanner - Scanning Features，1676218303 v32：
  https://confluence.shopee.io/display/SSEC/Black+Box+Scanner+-+Scanning+Features
- Confluence：Black Box Scanner (DAST)，1676218290 v10：
  https://confluence.shopee.io/pages/viewpage.action?pageId=1676218290
- 原生：`packages/server/src/middleware/authorization.ts`、`process.ts`、`auth.ts`；`packages/core/src/session/session.ts`、`session/inbox.ts`；`packages/schema/src/session-message.ts`；`packages/app/src/runtime/server/api.ts`；`packages/cli/src/services/web-ui.ts`；`packages/core/src/plugin/goal.ts`。

## 用户质疑后的新增核对

已在两ALB节点取得相同hash的部署代码，证实采集请求头/正文并发送Kafka的实现确实存在；独立事故复盘2790488893记录SPScan曾对nonlive产生真实覆盖写副作用。详见SAMPLING-EVIDENCE.md（Guardian对应wiki/spscan-sampling-evidence-recheck-20261218.md）。代码存在不等于本请求已采样，更不等于本次任务归属已确认；具体采样消息→扫描任务仍缺直接关联。
