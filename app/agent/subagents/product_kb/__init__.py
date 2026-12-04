"""产品知识库子智能体。

不要在包级这里导出 build_product_kb_subagent：任何子模块（例如 domain.outcome）
被导入时都会执行本文件，把 deepagents 整套拉进来（实测多花约 6 秒）。
调用方请直接 from app.agent.subagents.product_kb.agent import build_product_kb_subagent。
"""
