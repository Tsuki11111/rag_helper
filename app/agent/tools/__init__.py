"""主 agent 挂载的全部工具。

- 业务域子包：`product_kb`（检索图）、`product_guide`、`order`、`policy`；
- 单文件工具：`report`（消费报告）、`tone_faq`（话术）。

主 agent 在 `app/agent/runtime/main_agent.py` 组装 `MAIN_AGENT_TOOLS`，本包不做注册。
"""
