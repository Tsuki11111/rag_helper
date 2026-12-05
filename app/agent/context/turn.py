"""本轮对话的输入与开关（LangChain `context_schema`）。

`create_agent(context_schema=TurnContext)` 把单轮只读输入随 `agent.stream(context=...)`
注入；工具通过 `runtime: ToolRuntime[TurnContext]` 读取，模型看不到这些字段。

2026-12-05 D48 Phase 2：不再用 ContextVar —— 这些值是单轮只读输入，不是收集器，
适合框架的 run context；收集器（子图结局/配图/商品卡/表单）仍暂留 `collectors.py`。
"""
from pydantic import BaseModel, Field


class TurnContext(BaseModel):
    """一轮对话的只读输入；每次 `agent.stream` 传一份，互不串味。"""

    enable_web_search: bool = True
    user_question: str = ""
    history_product: dict = Field(default_factory=dict)
    prior_answer: str = ""
    capture_evidence: bool = False
