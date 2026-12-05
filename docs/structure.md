# 代码与目录结构规范

> 目标：让「单 Agent 运行时 / 工具域 / 会话记忆 / 导入 ETL / 评测 / 基础设施」边界清晰，
> 新人能按目录判断代码该放哪。
> **本文是结构权威**；与 HANDOFF/README 冲突时以本文为准，状态与坑以 HANDOFF 为准。

## 1. 当前目录（2026-12-05 D47）

```text
app/
  entrypoints/              # 进程入口，只做启动，不放业务
    agent_http.py           # 8002 HTTP/SSE
    agent_grpc.py           # 8003 gRPC
    import_http.py          # 8001 知识库导入
  agent/
    main_agent.py           # 组装（system prompt / MAIN_AGENT_TOOLS / build_main_agent）
                            # + 路由 run_main_agent（身份 → 内部事件 / 护栏 / 表单恢复 / 问答）
    api/                    # 对外 HTTP/gRPC 适配（query / grpc / eval / proto）
    middleware/             # LangChain 中间件
      trace.py              #   工具开始/结束 → custom stream（不暴露工具名/参数）
      grounding.py          #   after_agent 终稿接地（改写终稿 + metadata，fail-open）
    runtime/                # 一轮执行骨架
      turn.py               #   _TurnContext / 护栏 / 敏感 / 表单恢复 / execute / finalize
      internal_events.py    #   Java 内部事件（催发货 / 催退款 / 下单确认）
      stream_consumer.py    #   LangGraph 流 → 执行流事件；终稿提取
      stream_buffer.py
      grounding.py          #   终稿接地校验
      answer_reconcile.py   #   配图/商品按最终回复裁剪与合并
      trace_labels.py       #   执行过程的中文标签（不暴露工具名/参数）
    context/                # 本轮执行上下文
      turn.py               #   TurnContext（LangChain context_schema，只读输入）
      collectors.py         #   子图结局 / 配图 / 商品卡片收集器（ContextVar，待迁 artifact）
    memory/                 # 跨轮记忆策略（IO 仍在 app/clients）
      session.py            #   历史读写、消息组装
      anchors.py            #   答案锚点（Redis，24h）
    common/                 # 无状态契约：无业务、无 IO、无生命周期
      events.py             #   final 事件 / turn result
      tool_errors.py        #   ToolError 分类
    tools/                  # 所有工具实现（按业务域分包）
      product_kb/           #   检索图 + search_product_kb
        tool.py             #     工具入口 / _rag_task / 子图结局
        graph.py            #     图编译
        nodes/              #     检索图节点
        state.py / outcome.py / product_resolver.py
      product_guide/        #   导购工具域
        tools.py / product_guide_service.py / semantic_search_service.py
        interface.py / models.py / formatter.py
        catalog_gateway.py / embedding_gateway.py / card_sink.py / profile_tools.py
      order/                #   订单工具域
        tools.py / query.py / actions.py
        order_query_service.py / order_action_service.py
        graphs/ nodes/ state.py / rules.py / interface.py
      policy/               #   平台政策工具域
        tools.py / policy_service.py / interface.py
      report.py             #   消费报告
      tone_faq.py           #   话术库检索
      forms.py              #   表单工具：interrupt 挂起，恢复后办理
  clients/                  # 外部依赖适配（只做 IO，不依赖业务）
    its_mygo_client.py      # Java 内部接口（共享）
    policy_repository.py    # 政策 Milvus 集合（共享）
    milvus / mongo / redis / minio / neo4j / mcp ...
  conf/                     # 所有配置类；环境变量只在这里读取（启动/CLI 例外）
  importing/                # 导入 ETL：graph / state / api / nodes
  eval/                     # 评测：cases / judge / runner / case_store
  core/                     # 横切关注点
    request_context.py      #   全 app 的 trace / usage 归因
    tool_context.py         #   工具票据身份（agent 与 clients 共用）
    logger / usage / 护栏 / 依赖探活 / stage_timing
  utils/                    # 历史工具（任务状态、SSE、路径、文档管理）——待迁
  lm/                       # LLM / embedding / rerank / BM25 客户端
scripts/                    # 运维脚本（argparse / main）
scripts/dev/                # 手工联调脚本（原 app/ 里的 __main__ 自测块）
prompts/                    # 所有提示词资产（*.prompt）
tests/                      # 所有测试代码；按 unit / regression / integration 分层
  regression/README.md      # 历史事故用例索引（对应关系，不镜像 app 目录）
```

## 2. 依赖方向

```text
api → main_agent → runtime → tools → memory
                        ↘        ↘        ↘
                         context   common   app/clients · conf · lm · core
```

- `context/` 与 `common/` 是叶子层：不 import 任何 agent 业务模块。
  - `context`：`TurnContext`（本轮只读输入）+ 收集器（有 set/reset 生命周期）；
  - `common`：无状态契约与类型。
- `tools/<域>/` 可以 import `context` / `common` / `app/clients|conf|lm|core`；
  **不得 import runtime**（否则形成 tools→runtime→tools 的循环）。
- `memory/` 只依赖 `context` / `common` / `app/clients|conf|core`，不 import `tools`。
- `runtime/` 可以 import `tools` / `memory` / `context` / `common`。
- `main_agent.py` 是组合根与路由，可以 import 全部。
- `api/` 只 import `main_agent` / `common` / `memory`；不直接 import `tools`。
- `app/clients` 只做外部 IO，**不 import agent / importing / eval**；
  工具票据在 `app/core/tool_context.py`，clients 读它不再反向依赖 agent。

## 3. 分层约定

- **工具域**（`tools/product_guide|order|policy`）：
  `tools.py` 只做模型工具适配（参数收敛、默认值、错误转文案）→
  业务在 `*_service.py` → 端口在 `interface.py` → 外部实现在 `*_gateway.py` / `app/clients`。
  不再为每个域复制 `api/application/domain/infrastructure` 四层目录。
- **图型域**（`tools/product_kb`）：`graph.py` / `nodes/` 是 LangGraph 直接调用的函数，
  `state.py` / `outcome.py` 是状态与结局；不强行搬 Java 的 getter/setter/Factory。
- **表单**：下发工具在 `tools/forms.py`，用 LangGraph `interrupt()` 挂起；
  恢复分支在 `runtime/turn.py::_run_resume_branch`，挂起状态在 checkpointer，
  不再有 Redis 认领 / 历史回放（D48 Phase 5）。
- 服务端口配置在 `app/conf/service_config.py`；注意 `RAG_*_PORT` 是 compose 宿主机映射，
  不是进程内部监听端口。

### context / memory / common 的边界

| 层 | 生命周期 | 载体 | 例子 |
|---|---|---|---|
| `agent/context/` | 一轮对话，进程内 | `context_schema` + ContextVar | `TurnContext`（只读输入）、子图产物、商品卡 |
| `agent/memory/` | 跨轮/跨请求 | Mongo / Redis（经 clients） | 会话历史、答案锚点 |
| `agent/common/` | 无 | 纯类型/函数 | 事件契约、ToolError |
| `app/core/*context` | 一次请求/运行，全 app | ContextVar | trace_id、usage 归因、工具票据 |

`TurnContext` 随 `agent.stream(context=...)` 注入，工具经 `ToolRuntime` 读取；
收集器 ContextVar 只允许在 `run_main_agent` 的 `open_*` / `close_*` 边界内 set/reset，
工具侧只读访问器，不自己 reset。新增上下文变量必须同时补生命周期测试
（`tests/unit/test_context_lifecycle.py`）。

## 4. 命名

- 模块文件 `snake_case.py`，单数名词；包用复数表示集合（`nodes/`、`clients/`）。
- 类 `PascalCase`，函数/变量 `snake_case`，常量 `UPPER_SNAKE_CASE`。
- 图节点统一 `node_<动作>.py`，导出 `node_<动作>(state)`。
- 工具域的文件名：`tools.py`（模型工具）、`*_service.py`（业务）、`interface.py`（端口）。
- 一次性脚本 `scripts/<动词>_<对象>.py`，入口 `main()` + `argparse`。

## 5. 测试

- **生产代码（`app/`）不含测试**：不定义 `_check_*`，不保留非入口的 `__main__` 自测块。
  守卫用例 `tests/unit/test_no_embedded_tests.py` 会在新增时直接失败。
- 所有测试在 `tests/`：`unit/` 纯逻辑、`regression/` 历史事故回归、
  `integration/` 真实 Mongo/Redis/Milvus；缺服务时集成用例 SKIP，不 FAIL。
- 历史 `_check_*` 已于 2026-12-05 D46 全部迁到 `tests/regression/`；
  `tests/regression/README.md` 保留原 `CASES` 的事故索引。
- **测试目录不镜像 `app/`**：文件按被测对象/行为命名；`app/` 目录调整时通常只改 import，
  不要求移动测试文件。
- 手工联调/演示脚本放 `scripts/dev/`；真正的 CLI / 服务入口才保留 `__main__`。
- 新增用例优先写 pytest；`pytest -m regression` 只跑历史回归，
  `pytest -m "not integration"` 跳过真实依赖。
- 当前规模（2026-12-05 D47）：pytest **232 passed / 30 skipped**；
  其中 `-m regression` **44 passed / 8 skipped**。

## 6. 配置与日志

- 环境变量只在 `app/conf/` 读取。允许的例外：
  `app/core/logger.py`（引导期）、`app/utils/path_util.py`（找项目根）、
  CLI/自测入口（`mongo_user_clients` ensure、`grpc_client` ticket、Neo4j 自测）。
- 日志统一 `app/core/logger.py`；生产路径不直接 `print`。
- 工具错误使用 `app/agent/common/tool_errors.py` 的 `ToolError`，API 边界统一转用户文案。

## 7. 已完成的治理（2026-11-22，持续更新）

- 所有提示词在 `prompts/`，代码通过 `load_prompt` 读取。
- 2026-12-05 D47：`app/agent/` 顶层按运行时角色切分
  （`main_agent.py / api / runtime / context / memory / common / tools`），
  四个工具域不再使用 `api/application/domain/infrastructure` 四层骨架。
- 工具票据从 `agent/runtime/tool_context.py` 移到 `app/core/tool_context.py`，
  修掉 `app/clients → app/agent` 的反向依赖。
- `its_mygo_client` / `policy_repository` 已上移到 `app/clients`，切断工具域互相 import。
- `main_agent.py` 从 1052 行降到 268 行：只留组装与路由；
  执行骨架在 `runtime/turn.py`，检索工具在 `tools/product_kb/tool.py`。
- 旧的 `docker/*.yml` 已删除，本地基础设施统一用 ItsMyGo `dev-infra`。

## 8. 待办（已识别，尚未迁）

1. `app/core` 与 `app/utils` 仍混有业务/基础设施：`task_utils`、`document_admin`、
   `knowledge_gaps` 需要按 `shared/` / `infrastructure/` / `services/` 再拆。
2. `tools/product_kb` 还没有 `interface.py` / 独立 gateway，节点直接依赖 Milvus/Redis；
   这是图型特例，迁移前先保持现状。
3. `api/query_service.py` 的会话列表/历史仍直接调 `app/clients`；
   后续统一走 `memory/session.py`，让「读会话」只有一个入口。
4. `scripts/dev/` 的文件名仍带旧路径（`agent_capabilities_...`），只影响观感，后续可批量改名。
