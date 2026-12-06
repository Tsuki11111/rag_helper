"""
主 agent（LangChain `create_agent`）—— 买小购（一次买够平台客服智能体）的唯一「嘴」

2026-12-05 起不再使用 deepagents：主 agent 用 LangChain `create_agent`
（底层编译成 LangGraph），所有能力以工具形式挂上来：
- `search_product_kb`：包住 RAG 检索图（无 checkpointer），返回紧凑答案 + 图片侧通道
- `ORDER_TOOLS`：订单查询 / 地址 / 下单·退款草稿 / 催办（校验后直接通知商家）
- 导购 4 工具、平台政策 1 工具、表单、消费报告、话术

本文件只保留组装与路由：
- 组装：`main_agent_system_prompt` / `MAIN_AGENT_TOOLS` / `build_main_agent`
- 路由：`run_main_agent`（身份校验 → 内部事件 / 护栏 / 表单恢复 / 普通问答）
执行骨架在 `app/agent/runtime/turn.py`，检索工具在 `app/agent/tools/product_kb/tool.py`。

运行（命令行闭环）：
    .venv/Scripts/python.exe -m app.agent.main_agent "烫金机盒怎么装膜?"
    .venv/Scripts/python.exe -m app.agent.main_agent "我买的烫金机不会用，订单 12345"
"""
import sys
import uuid

from langchain.agents import create_agent
from langchain.agents.middleware import (
    SummarizationMiddleware,
    ToolCallLimitMiddleware,
    ToolErrorMiddleware,
)
from langchain.agents.middleware.types import ToolCallRequest

from app.agent.context import TurnContext
from app.agent.middleware import (
    GroundingMiddleware,
    OrderIntentGuardMiddleware,
    ShoppingSearchGuardMiddleware,
    TraceToolMiddleware,
)

from app.agent.runtime.internal_events import _run_internal_event
from app.agent.runtime.turn import (
    _TurnContext,
    _run_conversation,
    _run_guard_branch,
    _run_resume_branch,
    _run_safety_branch,
)
from app.agent.tools.forms import (
    request_address_edit_form,
    request_refund_reason_form,
)
from app.agent.tools.order.tools import ORDER_TOOLS
from app.agent.tools.policy.tools import search_platform_policy
from app.agent.tools.product_guide.tools import PRODUCT_GUIDE_TOOLS
from app.agent.tools.product_kb.tool import search_product_kb
from app.agent.tools.report import get_consumption_report
from app.agent.tools.tone_faq import search_tone_faq
from app.clients.mongo_checkpoint_clients import get_checkpointer
from app.clients.mongo_history_clients import ensure_session_owner
from app.conf.lm_config import lm_config
from app.core.input_guard import check_user_input
from app.core.load_prompt import load_prompt
from app.core.logger import logger
from app.core.safety_guard import check_sensitive_topic
from app.core.tool_context import reset_tool_context, set_tool_context
from app.lm.lm_utils import get_llm_client

NODE_NAME = "main_agent"

# 单轮工具调用上限：正常问答通常 2~6 次，40 是「模型陷入调工具—失败—再调」循环时的安全网。
# 真正的刹车仍是整轮墙钟预算（budget_config.query_wall_clock_budget）。
MAIN_AGENT_TOOL_CALL_LIMIT = 40


def _on_tool_error(exc: Exception, request: ToolCallRequest) -> str:
    """把**未预期异常**转成模型可读的 ToolMessage；可预期业务失败仍走 ToolError 字符串。

    这是兜底：工具本身不抛业务错误（见 app/clients/its_mygo_client.py 的失败三分），
    这里只避免一个工具 bug 把整轮问答打成 error。
    """
    name = (request.tool_call or {}).get("name") or "unknown"
    logger.error(f"[{NODE_NAME}] 工具 {name} 未捕获异常：{type(exc).__name__}: {exc}",
                 exc_info=True)
    return "工具执行遇到内部错误，请换一种方式继续，或告诉用户稍后再试。"


def main_agent_system_prompt() -> str:
    """主 agent 系统提示 = 角色/工具规则（main_agent.prompt）+ 话术规范（单一来源）

    话术规范（prompts/tone_guide.prompt）同时注入检索图的 answer_out，两处共用一份，
    避免各写一套风格。入口抽成函数，回归用例可直接断言注入生效。
    """
    return load_prompt("main_agent").rstrip() + "\n\n" + load_prompt("tone_guide").strip() + "\n"


# 主 agent 直接挂的工具：产品检索 + 导购 + 政策 + 订单 + 表单 + 消费报告 + 话术。
# 2026-12-05：不再注册 subagent；search_product_kb 内部跑编译好的检索图，
# order-service 的 9 个工具直接作为工具组挂上来（下单/退款只 prepare，
# 催办校验后由 Java 直接通知商家）。
MAIN_AGENT_TOOLS = [
    search_product_kb,
    *PRODUCT_GUIDE_TOOLS,
    search_platform_policy,
    *ORDER_TOOLS,
    request_refund_reason_form,
    request_address_edit_form,
    get_consumption_report,
    search_tone_faq,
]


# 摘要触发：消息数达到 40 时压缩，保留最近 20 条。DeepSeek 上下文够大，
# 但客服会话可能很长；用消息数而不是 token 数，避免额外计数调用。
SUMMARY_TRIGGER_MESSAGES = 40
SUMMARY_KEEP_MESSAGES = 20


def build_main_agent(checkpointer=None):
    """组装主 agent（LangChain create_agent）。

    model 用带记账 callback 的 DeepSeek 官方 API 客户端 —— 主 agent 调用也入账。
    走独立端点（不是百炼）：工具选择可靠性是这层的命门，qwen-plus 在同一提示词下
    会随机跳过检索（HANDOFF §3.44）；改用 deepseek-v4.1-flash 直连官方 API。

    `checkpointer` 由 `_get_agent()` 从 `get_checkpointer()` 取；测试可不传，
    此时不接 saver、也不加摘要中间件（保持无状态）。
    """
    if not lm_config.main_agent_api_key:
        raise RuntimeError(
            "主 agent 配置缺失：请在 .env 里配置 DEEPSEEK_API_KEY（DeepSeek 官方 API 密钥）——"
            "主 agent 走官方直连，与百炼的 OPENAI_API_KEY 是两把钥匙")

    middleware = [
        ToolCallLimitMiddleware(run_limit=MAIN_AGENT_TOOL_CALL_LIMIT),
        ToolErrorMiddleware(on_error=_on_tool_error),
        # 工具开始/结束写成 custom stream，替代 stream_consumer 的 updates 推断
        TraceToolMiddleware(),
        # 导购意图下「没检索就直接回答」重问一次（DeepSeek 不支持 tool_choice 的兜底）
        ShoppingSearchGuardMiddleware(),
        # 订单 / 催发货意图下「没查本轮订单就直接回答」重问一次
        OrderIntentGuardMiddleware(),
        # 主 agent 循环结束后做终稿接地（after_agent；fail-open）
        GroundingMiddleware(),
    ]
    if checkpointer is not None:
        # 框架负责长会话压缩；摘要调用也走带记账 callback 的客户端，进 llm_usage。
        middleware.insert(0, SummarizationMiddleware(
            model=get_llm_client(lm_config.main_agent_model,
                                 base_url=lm_config.main_agent_base_url,
                                 api_key=lm_config.main_agent_api_key,
                                 retry_transient=True),
            trigger=("messages", SUMMARY_TRIGGER_MESSAGES),
            keep=("messages", SUMMARY_KEEP_MESSAGES),
        ))

    return create_agent(
        model=get_llm_client(lm_config.main_agent_model,
                             base_url=lm_config.main_agent_base_url,
                             api_key=lm_config.main_agent_api_key,
                             retry_transient=True),   # 图内调用没有节点级 retry，见 lm_utils
        system_prompt=main_agent_system_prompt(),
        tools=MAIN_AGENT_TOOLS,
        context_schema=TurnContext,
        checkpointer=checkpointer,
        middleware=middleware,
    )


_agent_cache = None
_agent_cache_kind = None


def _get_agent():
    """主 agent 惰性构建 + 进程内复用；checkpointer 降级/恢复时按 kind 重建。"""
    global _agent_cache, _agent_cache_kind
    saver, kind = get_checkpointer()
    if _agent_cache is None or _agent_cache_kind != kind:
        _agent_cache = build_main_agent(checkpointer=saver)
        _agent_cache_kind = kind
    return _agent_cache


def run_main_agent(session_id: str, message: str, on_event=None,
                   tenant_id: str = None, user_id: str = None,
                   on_usage=None, run_id: str = None,
                   enable_web_search: bool = True,
                   capture_evidence: bool = False,
                   tool_ticket: str = "",
                   internal_event: str = "",
                   form_result: dict = None,
                   stream_output: bool = False) -> dict:
    """
    统一执行函数 —— 一轮询问的骨架（HTTP / gRPC / CLI 共用，见 evolution-plan §4 的 M4）

    职责（平台挂点，对照 §7「平台上移」）：
    - **输入护栏先过**：命中直接拒答，不烧主 agent 的模型调用
    - **整轮归因与预算**：`usage_context(trace_id=run_id, …)` 覆盖主 agent 与全部工具调用
      （含 RAG 工具）；wall-clock 到点由 `_consume_stream` 中断；`on_usage` 透传累计用量
    - **暂停**：`set_active_run` 登记本轮，`_consume_stream` 每步查停止标记 ——
      与旧检索图同一套 `active/stop` 机制（只认 run_id，见 task_utils）
    - **会话状态**：模型上下文由 checkpointer（thread_id=session_id）维护；
      `chat_message` 仍是持久展示投影（历史 / 审计 / 评测）
    - **运行记录 `query_runs`**：一轮一条，含子图结局 `sub_outcomes`
      （知识盲区等信号的原料，M4-T3）
    - **事件流**：`on_event({"type": "step" | "final" | "error" | "paused", …})`
      —— HTTP 推 SSE、gRPC 映射 Event、CLI 渲染灰字，三个消费者同一份原料；
      `final` 事件带结构化配图 `images`（M5）与商品卡 `products`（M11）

    具体分支已拆到 `_run_internal_event` / `_run_guard_branch` / `_run_safety_branch` /
    `_run_resume_branch` / `_run_conversation`，本函数只做身份校验与路由。

    :param tenant_id: 调用方租户（记账归因；HTTP / gRPC 层从身份取，CLI 不传）
    :param user_id: 平台顾客 ID（gRPC metadata 的 `x-user-id`）—— 归因留位，
      数据隔离阶段启用（evolution-plan §6「身份两维」）
    :param on_usage: 可选回调，每记完一笔账带累计汇总调一次（对应 SSE 的 usage 事件）
    :param run_id: 可选注入（不传则生成）——HTTP 层要先把 run_id 返回给前端做暂停令牌，
      注入进来保证「暂停令牌 = 日志 trace = 本轮登记」三者同 id
    :param enable_web_search: 联网搜索是否参与本轮（前端「联网」开关；
      经 ContextVar 透传给 RAG 子图，见 `app/agent/context/turn.py` 的联网开关）
    :param capture_evidence: 是否让 RAG 子图把最终证据正文带回来（eval_judge 用）。
      生产默认 False；topk 统计不受影响
    :param tool_ticket: Java 在本次 Converse 里签发的工具票据（gRPC metadata
      `x-agent-tool-ticket`）—— order-service 回调 Java 内部接口时带回；
      只放 ContextVar，**不进模型上下文**
    :param internal_event: Java 动作确认后的内部事件（gRPC metadata
      `x-agent-internal-event`）。非空时不跑主 agent、不存用户消息，
      只执行对应的动作图（M8：催发货，图内调用 Java 发送工具）。
    :param stream_output: 是否回放主 agent 的 token 级增量（`{"type": "delta"}` 事件）。
      默认 False（与旧行为一致，只推 final）；前端「流式输出」开关打开时为 True。
    :param form_result: 会话内表单回传 `{form_id, values}`（D48 Phase 5）。
      服务端在表单工具的 `interrupt()` 处挂起，这里用 `Command(resume=...)`
      从检查点继续；没有可恢复的挂起时返回「表单已失效」，不调模型。
    :return: 固定键集的 dict（`events.TURN_RESULT_FIELDS`）：run_id / reply / outcome /
      error / usage_text / usage / images / products / forms / web_only /
      sub_outcomes / grounding。各分支统一由 `events.build_turn_result` 构造，键永远
      齐全；outcome 取 answered / blocked / rejected / paused / error / internal_event。
    """
    run_id = run_id or uuid.uuid4().hex[:16]

    # ⓪ 会话归属：多用户隔离的唯一入口；冲突直接抛 PermissionError
    ensure_session_owner(session_id, user_id, tenant_id)

    trace_events: list = []          # 本轮执行流（step 事件原样收集）—— 随回复存档，重开历史可还原（M5.1）

    def _emit(ev: dict) -> None:
        if ev.get("type") == "step":
            trace_events.append({"kind": ev.get("kind"), "agent": ev.get("agent"),
                                 "detail": ev.get("detail")})
        (on_event or (lambda ev: None))(ev)

    if internal_event:
        tool_token = set_tool_context(tool_ticket, user_id)
        try:
            return _run_internal_event(session_id, internal_event, message,
                                       user_id, tenant_id, run_id, _emit)
        finally:
            reset_tool_context(tool_token)

    ctx = _TurnContext(
        session_id=session_id, message=message, run_id=run_id, emit=_emit,
        tenant_id=tenant_id, user_id=user_id, on_usage=on_usage,
        enable_web_search=enable_web_search, capture_evidence=capture_evidence,
        tool_ticket=tool_ticket, stream_output=stream_output, trace_events=trace_events,
    )

    # ① 输入护栏（统一入口先过）
    guard_reason = check_user_input(message)
    if guard_reason:
        return _run_guard_branch(ctx, guard_reason)

    # ①' 敏感主题（2026-11-16）：入口直接拒答，不派发 RAG 子图、不调模型
    safety_reason = check_sensitive_topic(message)
    if safety_reason:
        return _run_safety_branch(ctx, safety_reason)

    # ①'' 表单回传（D48 Phase 5）：从挂起的 interrupt 恢复，不再直接调工具
    if form_result:
        return _run_resume_branch(ctx, _get_agent(), form_result)

    # ② 普通问答
    return _run_conversation(ctx, _get_agent())


# CLI 自测渲染用的 ANSI 暗色：Windows Terminal 与 Git Bash 都支持。
# 之前这两个名字忘了定义，PyCharm 报「未解析的引用」，一跑自测就 NameError。
_DIM = "\033[2m"
_RESET = "\033[0m"


def _dim(text: str) -> None:
    print(f"{_DIM}{text}{_RESET}")


def _render_event(ev: dict) -> None:
    """事件 → 灰字（CLI 的渲染器；M5 前端是另一套渲染器，消费同一份事件）"""
    if ev.get("type") == "step":
        kind = ev.get("kind")
        if kind == "delegate":
            _dim(f"  ⎿ 派发 → {ev.get('agent')}：{ev.get('detail')}")
        elif kind == "tool":
            _dim(f"  ⎿ 调用工具 {ev.get('agent')}：{ev.get('detail')}")
        elif kind == "result":
            _dim(f"  ⎿ 工具返回：{ev.get('detail')}")
        elif kind == "node":
            # 子图内部节点：缩进一级，与主 agent 的调度步骤区分（M5 起的 subgraphs 事件）
            _dim(f"  │ {ev.get('detail')}")
        else:
            _dim(f"  ⎿ {ev.get('detail')}")
    elif ev.get("type") == "error":
        _dim(f"  ⎿ [错误] {ev.get('detail')}")


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]).strip()
    if question:
        logger.info(f"[{NODE_NAME}] 单轮自测，问题：{question}")
        result = run_main_agent("main_agent_cli", question, on_event=_render_event)
        print("=" * 64)
        print("主 agent 最终回复：")
        print(result["reply"])
        print("=" * 64)
        print("本轮记账（主 agent + 子调用）：", result["usage_text"])
    else:
        # Windows 中文环境：管道 / 部分终端下 stdin 编码不一定是 UTF-8 —— 不重配的话，
        # Git Bash 里输入中文会带出代理字符（\udcXX），发给模型 API 时直接 UnicodeEncodeError。
        # 真控制台用的 WindowsConsoleIO 不支持 reconfigure，抛错即忽略 —— 它本来就能读中文。
        try:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        print("交互模式 —— 直接输入问题；exit / 空行退出；调度过程为灰色小字。")
        while True:
            try:
                q = input("\n你 > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if q.lower() in ("", "exit", "quit"):
                break
            result = run_main_agent("main_agent_cli", q, on_event=_render_event)
            print("\n客服 >", result["reply"] or "（本轮没有生成回复）")
            print(f"[本轮记账] {result['usage_text']}")
