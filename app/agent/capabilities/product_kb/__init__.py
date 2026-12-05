"""产品知识库检索图。

图在 `application/graph.py` 里编译；主 agent 通过 `search_product_kb` 工具调用。
不要在包级导入图或重依赖：任何子模块（例如 `domain.outcome`）被导入时都会执行本文件。
"""
