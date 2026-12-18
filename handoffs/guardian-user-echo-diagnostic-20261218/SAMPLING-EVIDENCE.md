# 2026-12-18 复核：是否确有采样和带认证写请求扫描

## 新取得的服务器代码证据

经既有PAM权限，只读从已确认的ALB节点取得 `/etc/shopee-alb/sgw.lua`、`http/log.lua`、`ctx.lua`，没有改配置、重启或发送测试业务请求。两节点sgw.lua和http/log.lua的SHA256一致；文件mtime为2026-12-14 18:54:27 +0800，早于原问题发送，但mtime不能替代历史加载版本/逐请求采集记录。

- `sgw.lua:390`：`log.precheck_kafka_enable(directives["kafka_sampler"])` 通过后调用 `log.get_req_body(ctx)`。
- `http/log.lua:261`：读取请求体，上限32768字节，存入 `ngx.ctx.req_body`。
- `ctx.lua:60`起：获取请求方法、Host、URI；遍历 `ngx.req.get_headers()`，把头拼入Headers，再把req_body写入Body。此函数未按Authorization/Cookie名称剔除，不等于已获取当次具体认证值。
- `http/log.lua:461`起：构建上下文、编码WafRequest，再异步发送Kafka；topic常量在21行。
- `precheck_kafka_enable`既有运行时开关/配置、端口、按域名和路径的时间窗口以及概率采样判断；存在该代码不等于每个应用/每个请求都被采样，更不等于ALB会自行重发业务请求。
- 采集器还会过滤标有SPScan的扫描请求（受开关和TSS分支影响），这是减少扫描流量再次被采集的逻辑，不能误解成阻止扫描请求抵达业务。

原始代码保存在Guardian私有证据目录，未将公司完整源码提交产品仓库。

| 文件 | SHA256 |
|---|---|
| http/log.lua | 0577944dd0f3223f5efdb1e63f7babb6feae4539591d9eed6449aacd5cf25338 |
| sgw.lua | 5d73e162e01de951b341cefc905a6790c1feaa495851d0188c2d36858aab82c3 |
| ctx.lua（首节点） | 2e2d20151b8e99197c9e97197f7f52bcbbf6bb10e40cec7ec6ffa98c2fbef14d |

## 独立政策与事故材料

1. Information Security《Black Box Scanner - Scanning Features》，1676218303，v32，2026-06-30更新，本轮再次读取：FAQ明确近期流量抽样，non-live携带认证Token，方法包括GET/POST/PUT。它描述的是系统机制，不是本次扫描任务日志，也不等于对任意真实副作用的授权。
   原页： https://confluence.shopee.io/pages/viewpage.action?pageId=1676218303
2. STO《[Meeting Minutes] 2025-6-17 SPSCAN 空文件覆盖static nonlive资源复盘会议纪要》，2790488893，v4，2025-06-17更新，本轮再次读取：记录SPScan扫描PUT/POST、未区分上传域名，造成nonlive静态文件被空文件覆盖；提出相关域名永久排除与评估只读扫描。说明用户担心的重复/破坏写入风险有实际历史案例，不能因test就忽略。
   原页： https://confluence.shopee.io/pages/viewpage.action?pageId=2790488893
3. 新搜索也出现位于“Tech Design by AI”的Kafka过滤设计页。这些仅作定位源文件线索，不能当成已部署/已验收证据；本轮已用实际节点文件核对采集实现。

## 本事件的证据仍缺哪一段

已取得：ALB采集实现；带SPScan标记请求进入本后端的日志；旧正文/metadata复用且新ID落库、TG各发一次的记录。

未取得：12-16原始请求对应的具体采样记录及Kafka消息位置；消费该记录的扫描任务ID；任务提交者/策略与出口映射；该任务实际携带的认证类型。未联系安全团队或提交排除申请。

因此可说“机制在部署代码和独立文档中都存在，本次表现高度符合”，不能说“已经证明是哪台组件在何时复制了这条消息”，也不能凭UA作为不可伪造的任务身份。
