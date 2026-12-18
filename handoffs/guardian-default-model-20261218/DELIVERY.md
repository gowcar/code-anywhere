# 默认新会话模型（2026-12-18）

已按用户要求将本部署OpenCode新会话默认改为 **Codex订阅 GPT-6.1 Sol / High**，无服务重启。

- 既有XDG全局配置model从yard/gpt-6.1-sol改为openai/gpt-6.1-sol#high。
- 同时设置build/plan默认模型为同值；原因是当前原生后端的无显式模型fallback仅选择provider/model而忽略配置variant，只改顶层值不能保证API/TG新建会话使用High。
- openai当前active认证类型为oauth、方法chatgpt-browser；未复制/更换凭据，也未删除Yard。
- regular_work、ei-sdlc、misc、work-codeanywhere四项目均回读新的全局默认。
- 原有未归档业务会话都有显式模型，变更前后保持；3个隔离验收会话已归档，未注册TG Topic。
- 最终不显式传模型的新会话，真实assistant记录providerID=openai、id=gpt-6.1-sol、variant=high，finish=stop。

配置备份和验收记录仅存Guardian私有state/default-session-model-20261218/（0600），不提交含provider配置的原始文件。配置热加载经过实际API和推理核对；不把首次只显示provider/model的试运行误报为High验收通过。

新会话继承默认，用户之后仍可显式切换；现有浏览器中已打开的新会话草稿若已手选其他模型，刷新后重新新建可使用默认。现有会话模型不强制切换。
