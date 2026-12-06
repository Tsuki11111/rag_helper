# 买小购 · 一次买够平台客服智能体

[![Tests](https://github.com/Tsuki11111/rag_helper/actions/workflows/test.yml/badge.svg)](https://github.com/Tsuki11111/rag_helper/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Stars](https://img.shields.io/github/stars/Tsuki11111/rag_helper?style=social)](https://github.com/Tsuki11111/rag_helper/stargazers)
[![Last commit](https://img.shields.io/github/last-commit/Tsuki11111/rag_helper)](https://github.com/Tsuki11111/rag_helper/commits/master)

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.x-1C3C3C?logo=langchain&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.141-009688?logo=fastapi&logoColor=white)
![Milvus](https://img.shields.io/badge/Milvus-2.5-00A1EA)
![MongoDB](https://img.shields.io/badge/MongoDB-会话与账本-47A248?logo=mongodb&logoColor=white)
![Neo4j](https://img.shields.io/badge/Neo4j-知识图谱-4581C3?logo=neo4j&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)
![MinIO](https://img.shields.io/badge/MinIO-对象存储-C72E49?logo=minio&logoColor=white)

> **Neo4j 知识图谱是可选组件**：默认 `NEO4J_ENABLED=false`，不启动容器、
> 不走图谱导入/检索；需要时在 `.env` 打开，并在 ItsMyGo/dev-infra 里启动 neo4j（`--profile kg`）。
> 两个仓共用的开发基础设施（ItsMyGo `dev-infra/`）里，`neo4j` 也在 `kg` profile 下默认不启动。

**买小购**是一次买够平台的客服智能体：产品使用文档（说明书、用户手册）的导入与问答系统，
LangGraph 多路检索 RAG + LangChain `create_agent` 主 agent 编排，检索图包成 `search_product_kb` 工具，
经 gRPC 接入一次买够平台（Java 侧 ItsMyGo）。

仓库与包名仍为 `rag_helper` / `rag-helper`，不随产品名变更。

**运行形态**：**只支持与 ItsMyGo 平台联合启动**（入口在 ItsMyGo 仓库：开发 `npm run dev:joint`，
演示 `./deploy.sh joint`）。本仓库不提供页面，也不提供启动/部署脚本；
界面全部在平台侧；单栈启动模式已移除。

## 技术栈

| 层 | 选型 |
|---|---|
| 编排 | 主 agent：**LangChain `create_agent`**（底层 LangGraph）；检索图：LangGraph |
| 大模型 | 主 agent：**DeepSeek 官方 API**（`deepseek-flash`，直连）；检索链路：通义千问（OpenAI 兼容接口，`langchain-openai`） |
| 嵌入 | DashScope `qwen3.7-text-embedding`（1536 维，dense + sparse） |
| 重排 | DashScope `qwen3.7-text-rerank`（原生端点，非 OpenAI 兼容） |
| 向量库 | Milvus 2.5（standalone） |
| 对象存储 | MinIO |
| 会话历史 / 去重 / 账本 / 检查点 | MongoDB |
| 任务状态 / 暂停标志 | Redis 7（进度、结果、停止标记的跨进程共享存储；不可用时降级为进程内存） |
| 知识图谱 | Neo4j 5.26（Community，本地 Docker） |
| 图谱可视化 | ECharts 5.4.3（CDN 引入，三源回退 + 文本降级） |
| PDF 解析 | MinerU（云端 API） |
| 联网搜索 | 百炼 MCP `EnhancedSearch`（openai-agents 客户端，**`mcp<2`**） |
| 对外接入 | **gRPC**（对 Java 平台，契约 `proto/agent.proto`）；管理端 HTTP（导入 / 评测，由 Java 代理） |
| Web | FastAPI（只提供 HTTP API，**无前端页面**） |
| 包管理 | uv（Python ≥ 3.12） |

## 架构

### 1. 一张图看整体

系统由「两条 LangGraph 图 + 一层 `create_agent` 主 Agent + 一组受票据保护的 Java 工具」组成。浏览器始终只跟 ItsMyGo 说话，Agent 只在内网、只接受平台调用。

```
浏览器 / 管理端
      │  只访问 ItsMyGo（页面、登录、权限都在平台侧）
      ▼
ItsMyGo Java 单体（端口 8088）
      │  gRPC 8003：Converse / Stop / ListSessions / GetHistory
      │  HTTP 8001：导入 / 知识缺口；8002：评测 / 会话调试（由 Java 代理）
      ▼
买小购 Agent 服务（单实例）
      ├─ 主 Agent（create_agent，唯一对用户说话的「嘴」）
      │    ├─ search_product_kb         产品手册检索（跑检索图）
      │    ├─ 导购 4 / 政策 1 / 订单 9   直连工具组
      │    └─ 表单 2 / 消费报告 / 话术
      ├─ 导入图（管理端触发：PDF/MD → 切分 → 向量化 → Milvus）
      └─ 工具回调 ──HTTP + X-Agent-Ticket──> ItsMyGo /internal/agent/**
```

**全流程图**（点击图片查看原图）：

[![买小购全流程图：浏览器 → Java 单体 → 主 Agent → 工具组 / 检索图 / 业务回调 → 回复与运营](docs/images/agent-flow.png)](docs/images/agent-flow.png)

> 主链路之外，图中还画了输入护栏拒答、写操作「只 prepare + Java 确认执行」回路、
> 停止生成，以及知识缺口数据飞轮；矢量版见 [docs/images/agent-flow.svg](docs/images/agent-flow.svg)。

三条边界：

1. **浏览器只跟 Java 说话**——Agent 服务不暴露公网，不保存用户登录态；
2. **Agent 只认平台密钥 + `X-User-Id`**，模型不参与身份判定；
3. **业务写操作只由 Java 执行**——Agent 最多 prepare 草稿，用户确认后 Java 校验并执行。

### 2. 导入图（8 节点）

```
PDF/MD
  → node_entry            文件校验 / 路由
  → node_pdf_to_md        PDF 调 MinerU 转 Markdown；MD 直接读
  → node_md_img           扫描图片、生成摘要、上传 MinIO、替换引用
  → node_document_split   按标题切分；长章节再切；短章节合并
  → node_item_name_recognition  识别产品主体（LLM + 规则守卫）
  → node_dashscope_embedding  DashScope qwen3.7-text-embedding（1536 维 dense + sparse）
  → node_import_milvus    按 file_title 幂等清理后写入 kb_chunks（稳定 chunk_key）
  → node_import_kg        可选：写入 Neo4j 图谱（默认关闭）
```

关键点：导入以 `file_title` 为幂等键，**不能按 `item_name` 清理**（不同文档可能描述同一产品）；切片主键是 `chunk_key`（文档 + 章节 + 章节内序号，不含正文），重建后引用不断链；导入侧保留检查点，失败可续跑。

### 3. 检索图（五路召回）

```
产品确认
  → 五路并行召回：向量（20）/ HyDE（10）/ BM25（10）/ 图谱（10）/ 联网
  → RRF 融合（留 20）
  → qwen3.7-text-rerank 重排（留 10）
  → 充分性判定（默认关；打开后每轮都判）
       ├─ 充分 → 生成答案（配图引用 / 证据不足则拒答）
       └─ 不足 → 换策略改写检索词，再检（最多 2 轮）
```

| 节点 | 做什么 |
|---|---|
| 产品确认 | 产品目录 BM25 + 别名/型号/部件规则做实体链接；LLM 只改写问题，不再从目录里猜产品；同手册多型号（如 HL-3040CN / HL-3070CW）按手册归一，默认步骤通用；缺规格先问全幅/半幅 |
| 向量召回 | Milvus 混合检索（dense COSINE + sparse IP，RRF）+ `item_name` 标量过滤；sparse 为空/异常回退稠密检索 |
| HyDE 召回 | 先生成假设性回答再检索，补语义鸿沟 |
| BM25 召回 | `kb_chunks` 的 `content + title` 内存 BM25（中文单字+二字、型号整体保留），作为第五路按 0.2 权重进 RRF；产品识别另走目录 BM25，索引缓存 300 秒，不改 Milvus schema |
| 图谱召回 | 可选 Neo4j 实体/关系多跳（`NEO4J_ENABLED=false` 时跳过） |
| 联网召回 | 百炼 MCP `EnhancedSearch`；本地手册优先，网络只作补充 |
| RRF 融合 | 多路结果按排名融合，不依赖单一召回 |
| 重排 | `qwen3.7-text-rerank` + 动态 Top-K（最多 10 条，断崖截断）+ 本地优先分区，压低噪声 |
| 充分性判定 | 判定证据够不够（覆盖实体/数值/步骤链）；不足才进入改写循环，缺什么会传给生成侧。**默认关闭**（`RETRIEVAL_MAX_ROUNDS=2` 打开） |
| 有界改写 | 最多 2 轮，换策略重检并带守卫防查询漂移；耗尽则用第一轮证据 + 明确说出缺什么 |
| 答案生成 | 只引用命中片段，带配图；知识库没有就直说「没查到」并记知识缺口；确需补充时只给**明确标注的通用建议**（固定开头、1–2 句，不写型号能力/参数） |
| 终稿接地 | 主 agent 转述后核对事实台账：价格/订单号/型号确定性核对 + `deepseek-flash` 校验/一次修复；fail-open，默认开 |

### 4. 主 Agent 与工具

- 主 Agent 用 **LangChain `create_agent`**（底层编译成 LangGraph）实现，是唯一对用户说话的出口；所有能力都是工具，**不再有 subagent**。
- `search_product_kb` 包住编译好的检索图（`get_retrieval_app()`，不接 checkpointer），返回紧凑答案；配图经结构化侧通道进入 final 与历史存档。
- 导购 4 个、政策 1 个、订单 9 个、表单 2 个、消费报告、话术直接挂 `MAIN_AGENT_TOOLS`；订单工具只 prepare，Java 确认执行。
- 主 Agent 接 checkpointer（`thread_id=session_id`），模型上下文由检查点 + `SummarizationMiddleware` 维护；`chat_message` 仍是持久展示 / 审计投影。deadline、停止、usage、票据仍在业务层。
- 中间件分工：工具调用上限 / 未捕获异常兜底（`ToolCallLimitMiddleware` / `ToolErrorMiddleware`）、Trace 走 custom stream（`TraceToolMiddleware`）、终稿接地在循环结束后改写（`GroundingMiddleware.after_agent`，fail-open）。

### 5. 一轮 `Converse` 的生命周期

```
Java ──gRPC Converse(message, session_id)──> Agent
  1. 鉴权：metadata 的 authorization（平台密钥）+ x-user-id
     + x-agent-tool-ticket（Java 每轮签发的工具票据）
     + x-agent-internal-event（用户确认动作后的内部事件）
  2. 会话归属：ensure_session_owner(session_id, user_id, tenant_id)
  3. 输入护栏：去空白/零宽字符，匹配伪造 role、特殊 token、套 prompt 等；
     命中直接拒答，不烧模型调用
  4. usage_context：trace_id = run_id，整轮墙钟/ token 预算开始计时
  5. 读最近 10 条 chat_message（按 user_id 过滤）：首次接入用于播种检查点，
     终稿接地也读它；模型上下文由 checkpointer 维护，本轮只送用户原话
  6. `create_agent` 循环：主 Agent 决策 → 调工具（search_product_kb / 导购 / 政策 / 订单 / 表单）
     - 工具经 X-Agent-Ticket 回调 Java /internal/agent/**
     - 查询类可有限重试；执行类只 prepare、不重试
  7. 事件流：SessionStart → Trace* → Delta* → Usage* → Final
  8. 收尾：写 chat_message、query_runs、llm_usage；停止标记按 run_id 清理
```

表单回传和内部事件走**短路分支**：`form_result` 从表单工具的 `interrupt()` 断点恢复
（`Command(resume=...)`，不经过模型猜参数），`internal_event` 直接执行对应动作图，不重新跑一轮对话。

### 6. 状态与存储

| 存储 | 存什么 | 关键约束 |
|---|---|---|
| Milvus | `kb_chunks`、`kb_item_names`、`kb_platform_policy`、`kb_tone_faq` | 切片主键 `chunk_key`（稳定业务键）+ `item_name` 标量过滤；按 `file_title` 幂等清理；切片集合只存被读取的 12 个字段 |
| MongoDB | `chat_session`、`chat_message`、`query_runs`、`llm_usage`、LangGraph 检查点 | 检查点 TTL 7 天；主 Agent `thread_id=session_id`，导入图 `thread_id=run_id`；`chat_message` 仍是持久展示投影 |
| Redis | 任务进度、`active` / `stop` 标记、工具票据 | 默认 TTL 86400；停止标记按 run_id 隔离；不可用时降级进程内存 |
| MinIO | 原始文件、知识库图片 | 桶名 `rag-helper-*`；图片 URL 由 `RAG_MINIO_PUBLIC_ENDPOINT` 控制 |
| Neo4j | 可选知识图谱 | 默认关闭；关闭是配置跳过，不是降级故障 |

### 7. 安全与写操作

- **身份**：Java 每轮签发 10 分钟工具票据（Redis），只放 `ContextVar`，**不进模型上下文**；工具回调用 `X-Agent-Ticket` 换身份。
- **数据**：订单/物流查询按 `x-user-id` 隔离，不暴露收货人、电话、地址等 PII。
- **写操作**：Agent 只生成 `PENDING_CONFIRM` 草稿；用户在 Java 聊天卡片确认后，Java 按服务端快照执行，Agent 无法指定用户或金额。
- **失败策略**：未授权 / 暂时故障 / 业务拒绝三分；只读最多重试 2 次，写操作永不重试；工具超时 5s。
- **可观测**：`run_id` 串起暂停令牌、日志 trace、`query_runs`、`llm_usage` 与检查点；`Trace` 只承载用户可读中文动作，不暴露工具名、参数和原文。
- **敏感主题**：主 agent 入口在输入注入护栏之后直接固定拒答，记 `rejected`，不派发 RAG 子图；与注入的 `blocked` 分开统计，避免把“有人来打”和“敏感合规”混成一类。
- **三条红线**：LLM/RAG 不直接写业务库；风控不用 LLM 决策；高危动作必须人工确认 + 审计。

### 8. 部署拓扑与端口

| 服务 | 默认端口 | 说明 |
|---|---|---|
| 知识库导入 / 知识缺口 | 8001 | 管理端 HTTP，Java 代理 |
| HTTP / SSE | 8002 | 评测接口 + 会话调试，Java 代理 |
| gRPC | 8003 | 平台唯一生产调用入口 |
| MinIO API / 控制台 | 9002 / 9003 | 原始文件与图片 |
| Milvus / metrics | 19530 / 9091 | 向量库 |
| MongoDB | 27018 | 会话、账本、检查点 |
| Redis | 6380 | 任务状态与停止标记 |

唯一启动形态是在 ItsMyGo 仓库联合启动（开发 `npm run dev:joint`，演示 `./deploy.sh joint`）；本仓库没有页面，也不保留启动/部署脚本，聊天、导入、评测入口都在平台侧。生产路径走 gRPC，HTTP/SSE 只保留作调试与管理端。

### 9. 明确边界

单实例（SSE 队列与任务状态在进程内，暂不能多 worker）；主 Agent 一轮没有 durable execution；没有 per-tenant 配额、限流、Prometheus/OTel/Jaeger；检查点只覆盖 LangGraph 图；Neo4j、检索循环都可配置关闭。完整限制见 [docs/architecture.md §7](docs/architecture.md#7-已知限制与技术债)。

## Why `create_agent`?

主循环用 LangChain 1.x 的 `create_agent`（底层编译成 LangGraph），不再引入 deepagents：

- **一个对用户说话的 agent + 一组工具**：`search_product_kb` 包住现成的检索图，订单 9 个工具、导购 4 个、政策 1 个、表单/报告/话术都直接挂 `MAIN_AGENT_TOOLS`；少一层 `task` 子 agent 和一次串行 LLM。
- **框架承担可承担的**：`create_agent` 负责 model↔tools 循环、上下文注入、检查点 / 摘要、工具执行流与表单中断；deadline、停止标记、usage 记账、票据、Trace 脱敏、SSE 映射仍在业务层（D48）。
- **检索图资产原样复用**：`search_product_kb` 调 `_rag_task` → `get_retrieval_app()`（不接 checkpointer），返回紧凑答案；配图经 `_SUB_IMAGES` 侧通道进入 final 与存档。
- **order-service 先工具组**：9 个读 / prepare 工具直接挂主 agent，写操作仍只 prepare、Java 确认执行；如果 eval 证明隔离有价值，再升级成 LangGraph 子图 + `task` 工具（D45）。
- **依赖更少**：删掉 deepagents 及其自带的文件工具 / 摘要 / 兜底子 agent；主 agent 只保留业务需要的工具，能力面更可控。

代价与待验证：工具数从 9 增到 19，工具选择准确率和首 token 延迟需用 A/B 对比（TTFT / p50 / p95 / tokens / 工具选择准确率）；deepagents 默认的摘要 / 工具调用修复中间件不再有，长会话与异常工具调用要靠「最近 10 条历史 + 提示词约束」兜住。

## 功能介绍

> 面向顾客的能力都在平台客服对话里使用；细节实现与坑见 [HANDOFF.md](HANDOFF.md) 对应小节。

| 功能 | 说明 |
|---|---|
| **产品知识问答** | 查产品说明书 / 用户手册：怎么用、怎么装、故障怎么处理、参数是什么。先做产品实体解析（目录 BM25 + 别名/型号/部件规则；同手册多型号按手册归一，缺规格先问全幅/半幅），再多路检索（向量 / HyDE / BM25 / 图谱 / 联网）→ RRF 融合 → 重排 → 充分性判定（不足则有界改写再检，最多 2 轮）；答案带配图引用，知识库没有就直说「没查到」并记录知识缺口，**不用通用知识编操作步骤**。 |
| **联网补充** | 知识库不足时可联网搜索；本地手册优先，网络内容只作补充。顾客可在客服设置里关闭联网。 |
| **AI 导购** | 先读用户画像（常买品类/品牌/价格带，冷启动跳过），再按关键词 / 分类 / 价格搜在售商品（价格、库存、销量、评分、店铺、SKU），关键词不足自动语义检索；商品卡随回复与历史返回，按最终回复实际引用裁剪，并按正文商品顺序穿插。 |
| **订单与物流查询** | 查当前登录用户**自己的**真实订单与物流（订单号 / 状态 / 商品 / 金额 / 物流状态与预计送达）；票据由 Java 每轮签发，不暴露收货人、电话、地址等 PII。 |
| **下单 / 退款 / 催办** | 下单、退款只 prepare 不执行，用户必须在聊天确认卡片点确认；催发货 / 催退款校验通过后由 Java 直接给商家发平台通知（免确认），并在回复里回访安抚用户（说明已做的事、共情、交代后续）；支持多单批量（一次 ≤10 单）；动作前预检（在售 / SKU / 库存 / 地址 / 订单状态），不通过就不创建 / 不发送。工具失败区分「未授权 / 暂时故障 / 业务拒绝」，只读调用有限重试、写操作不重试。 |
| **会话内表单** | 退款原因、修改收货地址以结构化表单下发；`formResult` 随下一轮回传后从表单工具的 `interrupt()` 断点恢复（不猜参数），`form_id` 一次性消费、过期拒收；历史里的表单只读。 |
| **安全与合规** | 敏感主题在主 agent 入口直接返回固定拒答并记 `rejected`，**不派发 RAG、不调主模型**；输入注入仍走 `blocked`，两者语义分开。管理端写接口仅 admin 可调，HTTP 会话按 `user_id` 做归属，上传文件名/撤回 `file_title` 做路径校验。 |
| **客服设置** | 客服面板右上角设置：**联网搜索 / 流式输出**两个开关，按用户持久化；流式为真增量（token 级 `delta`），关闭时只推整段 final。 |
| **个人消费报告** | 按月/按年汇总已支付订单、实付/退款/净支出、优惠与均价，以及品类/店铺/商品 Top3 和月度趋势；平台有独立页面（`/user/report`），也可在客服对话里让智能体直接摘要。 |
| **会话体验** | 多用户会话隔离（`chat_message` 带 `user_id`/`tenant_id`，gRPC 按 `x-user-id` 过滤）；历史回放含执行流、配图、商品卡与只读表单；执行过程只显示中文动作，不暴露工具名/参数/返回原文；同一问题以**首次回答为锚点**保证多次回答口径一致；支持暂停/停止本轮。 |
| **客服话术库** | 独立 Milvus 集合 `kb_tone_faq`（19 条场景种子）；用户有情绪或涉及退款/物流/投诉/议价时，主 agent 先检索 2~3 条参考话术，学语气与结构再回答（不照抄、不提话术库）。 |
| **平台政策问答** | 独立**平台政策知识库 / 工具**（`search_platform_policy` 直连主 Agent）：用户协议、隐私、退换货与售后、商家规范以 MySQL 章节原文为准，Milvus `kb_platform_policy` 做语义召回；回答注明政策标题与章节、只引用命中原文、不扩大承诺；管理端可分库查看政策章节。 |
| **知识库管理 / 评测** | 文档导入（PDF/Markdown，含图片与图谱）、平台政策 Markdown 上传（写 MySQL 后异步重建章节向量）、知识缺口聚合与 FAQ 草稿、LLM-as-Judge 评测；均为管理端行为，由平台（ItsMyGo）代理调用，本仓库不提供页面。 |

## 快速启动（由 ItsMyGo 统一管理）

本仓库**不提供启动/部署脚本**（2026-12-05 删除）；启动、停止、日志与容器状态统一走 ItsMyGo：

```bash
# 在 ItsMyGo 仓库：
npm run dev:joint            # 开发环境联合启动（中间件 + 两边应用）
./deploy.sh joint            # 演示环境联合启动（Windows: .\deploy.ps1 joint）
./deploy.sh joint-down       # 停止两套（保留数据）
./deploy.sh joint-logs       # 跟踪 agent 日志
./deploy.sh joint-status     # 查看两套容器
```

本仓库只保留服务定义与配置：`docker-compose.yml`、`docker-compose.itsmygo.yml`、
`Dockerfile`、`.env` / `.env.example`。ItsMyGo 的 `deploy.sh joint` 会读取这里的 compose
并负责首次初始化（建桶、建集合、生成共享密钥）；找不到本仓库时按 `ITS_MYGO_DIR` 或同级
`../ItsMyGo` 定位。开发环境同理：`npm run dev:joint` 会拉起本仓库三个进程，无需本仓库自己启动。

首次运行前先准备 `.env`（可复制 `.env.example`），填好
`OPENAI_API_KEY` / `DEEPSEEK_API_KEY` / `EMBEDDING_API_KEY`
（`MINERU_API_TOKEN` 只有导入 PDF 时才需要）。

启动后**所有界面都在平台侧**（`http://localhost:<ItsMyGo 前端端口>`，默认 8088）：
聊天、知识库导入、评测台均从平台进入。gRPC 在 `rag-agent:8003`（Java 侧）。

端口、首次初始化、Neo4j、镜像源等问题见 [docs/deployment.md](docs/deployment.md)。
开发环境的进程与日志由 ItsMyGo 的 `dev:joint` 管理（`ItsMyGo/.dev-logs/`）。

> 项目进度、下一步与验证数字统一见 [HANDOFF.md](HANDOFF.md)；README 不再维护进度表。

## 文档

| 文件 | 作用 |
|---|---|
| [docs/requirements.md](docs/requirements.md) | **需求分析** —— 产品定位、场景、功能/非功能需求、平台对接前提、验收标准、范围外、里程碑 |
| [docs/architecture.md](docs/architecture.md) | **架构选型** —— 技术栈选型与理由、总体架构、模块划分、契约概览、关键取舍、决策记录 D1–D45 |
| [docs/structure.md](docs/structure.md) | **代码与目录结构规范** —— 目标目录、依赖方向、命名与测试规则、迁移阶段 |
| [docs/implementation.md](docs/implementation.md) | **技术详细实现** —— 导入 / 检索 / 主 agent / 服务 / 存储 / 平台设施 / 测试评估的实现机制与代价 |
| [HANDOFF.md](HANDOFF.md) | **状态、坑与操作的权威源** —— 具体进度、下一步、踩过的坑；**§8 是设计与操作详档** |
| [docs/evaluation-plan.md](docs/evaluation-plan.md) | **评估方案** —— 评估对象、指标体系、测试集设计、方法矩阵、落地阶段 |
| [docs/deployment.md](docs/deployment.md) | **部署细节** —— 端口、首次初始化、联合部署、Neo4j、镜像源 |
| [docs/competitor-analysis.md](docs/competitor-analysis.md) | **竞品分析** —— 买小购 vs 京东言犀：定位、能力矩阵、场景走查、差异化与 roadmap |
| [docs/form-protocol-review.md](docs/form-protocol-review.md) | **已评审并落地** —— 会话内表单协议（proto 草案、Java 侧改动清单、7 个决策点及结论、落地记录） |
| [CLAUDE.md](CLAUDE.md) | 给 AI 助手的项目约定与协作偏好 |

> **文档分层**：需求看 requirements、选型看 architecture、「怎么做」看 implementation、
> 「现在什么状态、哪里有坑」看 HANDOFF、契约源码看 `proto/agent.proto`。
> 若有出入，**状态与坑一律以 [HANDOFF.md](HANDOFF.md) 为准**，需求以 requirements 为准，
> 契约以 proto 为准。
