"""主 Agent 挂载的能力包。

D45（2026-12-05）起不再有 subagent 包装层：每个子包要么导出一张可编译的检索图，
要么导出一组直连工具，统一由 `app/agent/runtime/main_agent.py` 组装。
"""
