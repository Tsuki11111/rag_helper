# 代码与目录结构规范

> 目标：让「对话智能体 / 导入 ETL / 评测 / 基础设施」边界清晰，新人能按目录判断代码该放哪。
> **本文是结构权威**；与 HANDOFF/README 冲突时以本文为准，状态与坑以 HANDOFF 为准。

## 1. 当前目录（2026-12-05）

```text
app/
  entrypoints/              # 进程入口，只做启动，不放业务
    agent_http.py           # 8002 HTTP/SSE
    agent_grpc.py           # 8003 gRPC
    import_http.py          # 8001 知识库导入
  agent/
    runtime/                # 主 agent 运行时（对用户说话的唯一出口）
      main_agent.py         # 组合根 + 一轮执行骨架 + 入口
      stream_consumer.py    # LangGraph 流 → 执行流事件；终稿提取
      answer_reconcile.py   # 配图/商品按最终回复裁剪与合并
      trace_labels.py       # 执行过程的中文标签（不暴露工具名/参数）
      grounding.py          # 终稿接地校验
      events.py / forms.py / stream_buffer.py / tool_context.py / tool_errors.py
    api/                    # 对外 HTTP/gRPC 适配（query / grpc / eval / proto）
    tools/                  # 仅主 agent 直接挂载的共享工具（report / tone_faq）
    capabilities/           # 主 agent 挂载的能力包（原 subagents/，2026-12-05 更名）
      product_kb/           # 产品知识库 RAG 图（图型特例）
        application/        # graph / product_resolver / nodes
        domain/             # state / outcome
      product_guide/        # 商品导购工具组
        api/tools.py        # 主 agent 直连工具
        application/        # ProductGuideService / SemanticSearchService / Formatter
        domain/             # models / ports
        infrastructure/     # catalog / embedding / card / profile
      order_service/        # 订单售后工具组
        api/{query,actions,tools}.py   # 仅工具签名适配
        application/        # order_query_service / order_action_service / graphs / nodes
        domain/             # state / rules / ports
        infrastructure/     # 预留（共享客户端已上移 app/clients）
      policy_agent/         # 平台政策工具
        api/tools.py
        application/        # PolicyService（只依赖端口）
        domain/             # ports
  clients/                  # 外部依赖适配（只做 IO，不依赖业务）
    its_mygo_client.py      # Java 内部接口（共享）
    policy_repository.py    # 政策 Milvus 集合（共享）
    milvus / mongo / redis / minio / neo4j / mcp ...
  conf/                     # 所有配置类；环境变量只在这里读取（启动/CLI 例外）
    lm / embedding / reranker / milvus / minio / pricing / pipeline / budget /
    product_guide / order_service / policy / tone_faq / storage / service / auth ...
  importing/                # 导入 ETL：graph / state / api / nodes
  eval/                     # 评测：cases / judge / runner / case_store
  core/                     # 横切关注点：logger / usage / 护栏 / 依赖探活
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
entrypoints → agent / importing / eval → clients / conf / lm / core / utils
```

- `entrypoints` 不写业务；业务模块不 import 入口模块。
- `app/clients` 只做外部 IO，**不 import agent / importing / eval**。
- `app/conf` 不 import 业务；业务只使用配置对象，不直接读环境变量。
- **能力包之间不直接互相 import**：跨域能力放 `app/clients` 或由主 agent 编排。
  - 例外：`product_kb` 是图型特例，节点直接依赖 `app/clients` / `app/lm`；
    `_rag_task` 因依赖本轮 ContextVar 仍留在 `runtime/main_agent.py`。
- 兼容 shim 只允许「旧路径 → 新路径」单向转发；新增代码禁止引用旧路径。

## 3. 分层约定

- **工具域**（order-service / product-guide / policy-agent）：
  `api/*` 只做模型工具适配 → `application/*` 业务服务 →
  `domain/*` DTO/state/Protocol 端口 → `infrastructure/*` 具体外部实现。
  2026-12-05 D45 起不再有声明式 subagent 包装（`agent.py` 已删除），
  能力包只导出图或工具，由主 agent 直接挂载。
- **图型域**（product-kb）：`application/graph|nodes` 是 LangGraph 直接调用的函数，
  `domain/state|outcome` 是状态与结局；不强行搬 Java 的 getter/setter/Factory。
- `api/tools.py` 只做参数收敛、默认值、错误转文案；业务规则不得写在这里。
- `application` 只依赖 `domain` 端口；具体实现由 `api/tools.py` 或模块级组合根注入
  （如检索图的 `get_retrieval_app()`）。
- 服务端口配置在 `app/conf/service_config.py`；注意 `RAG_*_PORT` 是 compose 宿主机映射，
  不是进程内部监听端口。

## 4. 命名

- 模块文件 `snake_case.py`，单数名词；包用复数表示集合（`nodes/`、`tools/`、`clients/`）。
- 类 `PascalCase`，函数/变量 `snake_case`，常量 `UPPER_SNAKE_CASE`。
- 图节点统一 `node_<动作>.py`，导出 `node_<动作>(state)`。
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
- 当前规模（2026-12-05）：pytest **230 passed / 30 skipped**；
  其中 `-m regression` **44 passed / 8 skipped**。

## 6. 配置与日志

- 环境变量只在 `app/conf/` 读取。允许的例外：
  `app/core/logger.py`（引导期）、`app/utils/path_util.py`（找项目根）、
  CLI/自测入口（`mongo_user_clients` ensure、`grpc_client` ticket、Neo4j 自测）。
- 日志统一 `app/core/logger.py`；生产路径不直接 `print`。
- 工具错误使用 `app/agent/runtime/tool_errors.py` 的 `ToolError`，API 边界统一转用户文案。

## 7. 已完成的治理（2026-11-22，持续更新）

- 所有提示词在 `prompts/`，代码通过 `load_prompt` 读取。
- 四个能力包（`product_kb` 检索图 + `product_guide` / `order_service` / `policy_agent` 工具组）
  统一 `api/application/domain/infrastructure` 骨架；配置在 `app/conf`。
- 2026-12-05 D45 更名：`app/agent/subagents/` → `app/agent/capabilities/`，
  检索图访问器 `get_subagent_app()` → `get_retrieval_app()`，与「单 Agent + 工具」架构对齐。
- `its_mygo_client` / `policy_repository` 已上移到 `app/clients`，切断工具域互相 import。
- product-guide 的 `get_user_profile` 已移入 `product_guide/infrastructure`。
- order-service 的查询/动作业务已移入 `application`，`api` 只保留工具适配。
- policy-agent 的 `PolicyService` 只依赖 `domain/ports.PolicyRepositoryPort`。
- `main_agent` 已拆出 `stream_consumer` / `answer_reconcile` / `trace_labels`。
- 旧的 `docker/*.yml` 已删除，本地基础设施统一用 ItsMyGo `dev-infra`。

## 8. 待办（已识别，尚未迁）

1. `app/core` 与 `app/utils` 仍混有业务/基础设施：`task_utils`、`document_admin`、
   `knowledge_gaps` 需要按 `shared/` / `infrastructure/` / `services/` 再拆。
2. `main_agent.py` 仍较大：turn runner、ContextVar、表单/内部事件待拆；
   自测部分已随 D46 迁入 `tests/`。
3. `product_kb` 还没有 `domain/ports.py` / `infrastructure/`，节点直接依赖 Milvus/Redis；
   这是图型特例，迁移前先保持现状。
4. `pytest` 与 CI 已接入并作为唯一测试入口；历史 `_check_*` 已全部迁入 `tests/regression/`。
5. `output/` 下的旧重导脚本已改导入 `app.importing.api`；`app/import_process` shim 已删除。
