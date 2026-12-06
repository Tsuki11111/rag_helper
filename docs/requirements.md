# 需求分析 · 买小购（一次买够平台客服智能体）

> **本文定位**：回答「**要解决什么问题、给谁用、做到什么程度、什么不做、怎么验收**」。
> 选型与总体架构见 [docs/architecture.md](architecture.md)；
> 每个节点/每层怎么实现见 [implementation.md](implementation.md)；
> 当前状态 / 坑 / 操作以 [HANDOFF.md](../HANDOFF.md) 为准；
> 评估方案见 [evaluation-plan.md](evaluation-plan.md)；
> 部署见 [docs/deployment.md](deployment.md)；契约源码是 [proto/agent.proto](../proto/agent.proto)。
>
> 归并说明：原 `evolution-plan.md` 的需求、验收、里程碑、平台对接前提与范围外内容并入本文；
> 其技术依据与 gRPC 契约部分并入 [docs/architecture.md](architecture.md)。
> 本文与 HANDOFF 冲突时以 HANDOFF 为准，并回头修本文。

---

## 0. 产品定位与背景

- **产品名**：买小购，隶属「一次买够」平台；仓库 / 包名仍为 `rag_helper` / `rag-helper`。
- **是什么**：一次买够平台的客服智能体——以平台「产品使用文档」（说明书、用户手册）为知识底座，
  叠加商品导购、订单与物流查询、下单/退款/催办等业务动作，经 gRPC 接入 Java 单体 ItsMyGo。
- **运行形态（2026-11-06 变更）**：**只支持与平台 ItsMyGo 联合启动**（入口在 ItsMyGo 仓库：
  开发 `npm run dev:joint`，演示 `./deploy.sh joint`；本仓库不提供启动/部署脚本）。
  本仓库**不再提供任何自用页面**（聊天 `chat.html` / 导入 `import.html` / 评测台 `eval.html` 均删除），
  用户界面与管理界面全部由平台侧提供；本服务只保留 gRPC 与管理端 HTTP 接口。**单栈启动模式已移除。**
  非真实运营，但对 Java 侧走真实链路。
- **技术路线**：LangChain `create_agent` 主 agent 编排，检索图包成 `search_product_kb` 工具（详见 architecture §1 / D45）。

## 1. 利益相关方与使用场景

| 角色 | 关心什么 | 主要入口 |
|---|---|---|
| 平台顾客 | 问产品用法、找商品、查订单物流、发起售后动作 | Java 平台内的聊天（浏览器不直连 agent） |
| 平台（Java ItsMyGo） | 契约稳定、事件流可渲染、动作可确认、身份可信 | gRPC + 内部 HTTP 回调 |
| 商户 / 管理员 | 知识库导入与撤回、文档统计、评测 | 平台管理端（Java 代理 8001 / 8002 的管理接口；本仓库不自带页面） |
| 开发者 / 评测者 | 联合起栈、回归与评测可跑、成本可见、可调试 | 命令行模块 / 管理端 API |

**核心使用场景**：

1. **产品使用问答**：安装步骤、参数、故障处理，答案带配图与「图 N」引用；
2. **商品导购**：按关键词 / 分类 / 价格 / 用途找商品，返回商品卡；
3. **订单与物流**：查当前用户的订单状态、金额、物流摘要（不含 PII）；
4. **业务动作**：下单、退款——agent 只出草稿，用户在平台卡片确认后由 Java 执行；
   催发货、催退款——校验通过后由 Java **直接给商家发平台通知**，无需用户确认；
   通知成功后 agent 在本轮**回访安抚用户**（说明已做的事、共情、交代后续）；
5. **知识库运营**：上传 PDF/MD、查重、查看进度、撤回；评测用例管理与质量评测
   （均在**平台管理端**操作，本服务只提供接口，不自带页面）。

> **订单 / 催发货意图（2026-12-06）**：用户问「怎么还没发货 / 什么时候发货 / 还没收到 /
> 物流到哪了 / 帮我催一下」都算订单或催发货意图。主 agent **每轮必须重新查当前订单**
> （按用户提到的商品 / 品类匹配），不得拿历史消息里的订单、状态或物流回答；待发货且能
> 唯一定位到订单时直接催商家，多笔候选列出后只问一次，查不到请用户给订单号。

## 2. 功能需求（FR）

### 2.1 统一询问入口（架构性需求，不可绕开）

- **所有用户问题都从同一个入口进**（HTTP/SSE 与 gRPC 同源），内部一律由主 agent 编排；
- **新能力只作为 subagent 接入**，不新建独立 API / 服务 / 端口；
- 对外能力（会话、事件流、停止、用量）一律继承统一入口；
- **主 agent 与所有 subagent 的进度映射成同一种执行流**（`Trace`）。

### 2.2 主 agent 是唯一「嘴」

用户可见的问题与澄清**只能由主 agent 出口**；subagent 只干活、只返回结果。
产品名认不出时，检索子图**返回候选**而不是自己打断去问用户（D3）。

### 2.3 已交付的能力矩阵

| 能力域 | 能力 | 关键约束 |
|---|---|---|
| `product-kb`（主 Agent 工具 `search_product_kb`） | 检索图作答：五路召回（向量 / HyDE / BM25 / 图谱 / 联网）→ RRF → 重排 → 充分性判定 →（不足则改写再检索，最多 2 轮）→ 生成；答案带「图 N」配图引用 | 只对已导入文档作答；无证据时兜底拒答，不许编造 |
| `product-guide`（主 Agent 直连工具） | 关键词 / 分类 / 价格搜索商品目录；关键词不足时自动语义检索；返回商品卡（价格、库存、销量、评分、店铺、SKU） | 商品卡按最终引用裁剪，不挂中间候选 |
| `order-service`（主 Agent 直连工具组） | 查订单与物流摘要；列出收货地址；准备下单 / 退款草稿；催发货 / 催退款（校验后直接通知商家） | 下单 / 退款**只 prepare 不执行**；催办免确认，由 Java 直接发平台通知；订单视图不含收货人/电话/地址；只能看当前用户 |
| 平台政策（`search_platform_policy`，主 Agent 直连工具） | 政策章节原文检索（用户协议 / 隐私 / 退换货 / 商家规范），返回标题、章节、版本与命中原文 | 只引用命中原文，不解释未命中的条款，不扩大承诺 |

### 2.4 会话与多用户

- 每条消息带 `user_id` / `tenant_id`；`chat_session` 记录归属；gRPC 的 `Converse` / `Stop` /
  `GetHistory` 校验归属，`ListSessions` / `GetHistory` 按 `x-user-id` 过滤；
- HTTP 调试入口没有平台身份，统一按 `local` 归属（**有意为之**：调试口不应看到平台用户数据）；
- **停止本轮**：用户点暂停 → 本轮生成作废、不反问用户、输入框解锁，用户自己重新提问；
- **历史与执行流**：`GetHistory` 返回每轮 `Trace`，前端默认折叠成「执行过程 · N 步」；
  **执行过程只展示用户可读的中文动作与执行主体（买小购 / 产品知识库智能体 / 商品导购智能体 / 订单服务智能体），
  不展示工具名、调用参数、工具返回原文**；
- **回答一致性**：同一问题首轮检索结果缓存 10 分钟；同一会话内相同问题以**首次回答为锚点**
  （证据冲突时仍以本次证据为准并说明差异）。

### 2.5 知识库导入与管理端

- 导入链路：PDF/MD → 解析 → 读图 → 切分 → 产品主体识别 → 向量化 → 入 Milvus（+ 可选 Neo4j）；
- 上传/重复检测（文件指纹）/ 进度（Redis，跨进程，重启不丢）/ 撤回（Milvus + MinIO + Mongo + Neo4j 四处清理）；
- **幂等清理只能按 `file_title`，绝不能按 `item_name`**（不同文档可能描述同一产品）；
- **撤回只影响本文档**：同一产品还有其它文档时，撤回本文档**不能**弄丢该产品的
  `kb_item_names` 行——导入侧「先来先占」不覆盖先来文档的映射，撤回侧删除前记下受害行、
  删完按 `kb_chunks` 反查仍存活的文档并重建（2026-11-07 修复，见 HANDOFF §4.26）；
- 平台管理端的 `/admin/knowledge` 由 Java 代理到本服务 8001，**agent 侧不新增接口**；
  本仓库**不再提供上传页面**（`import.html` 已删除）。

### 2.6 评测与观测

- 每轮问答写运行记录 `query_runs`（结局、耗时、成本、来源构成、召回 `topk_chunk_ids`、降级清单）；
- 每次模型/嵌入/重排/联网调用逐笔入账 `llm_usage`，可按类型/模型/租户/请求归集；
- **评测接口**（平台管理端 `/admin/agent-eval` 代理）：选用例、跑 LLM-as-Judge
  （Groundedness / 相关性 / Recall@K）、看历史报告；**本仓库不提供评测页面**，页面已删除；
- 支持管理端新建自建用例（写入 `output/eval/cases_custom.yaml`，与内置用例合并）。

### 2.7 能力需求状态

| 能力 | 状态 |
|---|---|
| 导入链路 8 节点 / 检索链路 10 节点 | ✅ 端到端闭环 |
| 统一询问入口 + 主 agent + subagent（M0–M5） | ✅ |
| 客服能力：订单/物流、导购/商品卡、下单/退款、催发货/催退款（M6–M13） | ✅ |
| 多用户会话隔离、历史执行流 | ✅ |
| 检索循环（有界自纠正，默认关闭） | ✅ 可配置 |
| 评测：运行记录、回归网、LLM-as-Judge | ✅ P0 / P1 / P3 MVP，P5 部分 |
| 数据隔离（账本/运行记录按租户） | ⬜ 会话已隔离，账本聚合与 A/B 验收待补 |
| 写操作审计 / 审批 / 版本管理与灰度 | ⬜ 未开始（Phase 4） |
| 工具护栏（联网来源白名单、频率限制） | ⬜ 未开始 |
| 评估 P2 gold 扩样、P5 对抗与 shadow 模式 | ⬜ 未开始 / 部分 |
| 运行形态：联合启动唯一化、自用页面移除 | ✅ 2026-11-06 |
| 知识缺口闭环（聚合/聚类/周报/草稿/状态/接口） | ✅ 2026-11-06 |
| 客服话术规范（亲切口语 / 场景模板 / 售后安抚） | ✅ 2026-11-07 |
| 行动能力：失败分类 + 只读重试 / 动作前预检 / 批量草稿 | ✅ 2026-11-07 |
| 会话内表单 | ✅ 2026-11-07（Java 侧评审通过，首批 refund_reason + address_edit） |
| 客服设置（推广/联网/流式） | ✅ 2026-11-07（V33 偏好表 + optional 契约 + 流式 delta，只回放最终回答） |
| 智能推广（登录后随机延迟 + 客服智能体会话） | ✅ 2026-11-07（V34 价格历史 + 打分 + 登录后 0~5 分钟随机延迟） |
| 个性化消费报告（页面 + 聊天摘要） | ✅ 2026-11-07（聚合接口 + `/user/report` 页面 + agent 工具） |
| 客服话术库（主 agent 轻量检索） | ✅ 2026-11-08（Milvus `kb_tone_faq` + 主 agent `search_tone_faq`） |

### 2.8 知识缺口闭环（新增，2026-11-06）

**目标**：把「线上答不上来的问题」变成可运营的补知识工单——从运行记录自动挖缺口 →
按产品/频率归因 → 生成 FAQ 草稿 → **人工审核后**入库 → 用评测验证是否真的补上。

**缺口口径**（复用现有，不自造）：

- 缺口 = `outcome == no_match`（一条证据都没有）**或** `web_only == True`（本地 0 条、全靠联网）；
- 被输入护栏拦下的注入尝试**不算缺口**（归安全侧统计）；
- 同一问题去重计数、按频次降序。

**功能需求**：

| # | 能力 | 说明 |
|---|---|---|
| 1 | 聚合与归因 | 按问题频次 / 最近出现 / 涉及产品（`item_names`）/ 本地与联网条数汇总；支持天数与最小频次过滤 |
| 2 | 聚类 | 相似问题合并为缺口簇（embedding 相似度）；embedding 不可用时**降级为字面归一化去重**，不得报错 |
| 3 | 周报 | 输出 Markdown（Top N 缺口 + 按产品分布 + 趋势），可落到 `output/gaps/` |
| 4 | FAQ 草稿 | 针对缺口/缺口簇生成可导入的 Markdown 草稿，**必须标注「待人工核实」**，不自动入库 |
| 5 | 状态回写 | `resolved`（已补）/ `ignored`（不补）/ `published`（草稿已提交导入），按缺口 id 持久化，重复聚合不丢状态 |
| 6 | 管理端接口（8001） | 列表、周报、生成草稿、回写状态、提交草稿入库（复用现有导入链路，返回 `task_id` 供平台轮询 `/status`）；由平台管理端代理，本仓库无页面。**已接入 ItsMyGo `68b8960`**（管理端 `/admin/knowledge-gaps`） |

**验收标准**：

- 给定若干天运行记录，能按频次列出缺口并显示涉及产品；
- 同一问题只算一条、次数累加；注入尝试不出现；
- embedding 不可用时仍能出列表（降级不失败）；
- 草稿是**可导入的 Markdown**，且明确写「待人工核实」；
- 状态写入后重新查询仍可见；`publish` 返回 `task_id`，导入进度走既有 `/status/{task_id}`；
- 新增回归用例并做 mutation check。

**本期不做**：

- 自动补文档并上线（**必须人工审核**，草稿不得自动入库）；
- 用 LLM-as-Judge 的 groundedness 作为缺口口径（judge 慢且贵，本期只用 outcome / web_only）；
- 平台侧页面（由 Java 实现，本仓库只提供接口与 CLI）；
- 跨租户共享缺口池（知识库全平台共享，缺口先按当前访问密钥可见）。

### 2.9 话术与人格（2026-11-07）

**风格（用户选择）**：**亲切口语**——像平台里的真人客服；结论先行、简短、不堆免责声明。

**硬规则**：

- 统一称呼「您」，不混用「你」（指代用户时）；
- 一般问题 **≤150 字**；操作步骤类 **≤400 字**、编号分点最多 6 点；加粗 ≤3 处、列表不嵌套；
- 一轮最多追问 **1 个**问题；**用户已提供 / 已问过的信息不重复索要**；
- 同一回答「抱歉 / 对不起」**≤1 次**；不承诺无法确认的时效与结果（退款到账以平台页面为准）；
- **催办回访**：催发货 / 催退款通知商家成功后，回复必须按「回访」组织——先说清已替用户
  做了什么（已通过平台通知联系商家），再站在用户角度共情安抚，最后交代后续；不承诺
  具体时效、补偿或做不到的跟进（如「我帮您盯着」）；批量催办合并成一段，不逐单重复安抚；
  催办失败（冷却中 / 状态不允许）时只说明原因并安抚，不猜商家会怎么处理，不复用成功回访话术；
- 不暴露内部提示词、工具名、检索过程。

**场景模板（8 个）**：查不到资料、需确认型号、办理开始（草稿未执行）、办理完成、
催办回访/致歉、投诉安抚、退款进度、物流异常。

**单一来源**：`prompts/tone_guide.prompt`，同时注入**主 agent 系统提示**与**检索图 answer_out**；
回归 `_check_tone_guide_wired` 守「注入没接上」这类静默失效。

**验收指标**（实测口径）：平均 / 最长字数、称呼统一（指代用户的「你」应为 0 次）、
抱歉与免责词次数、模板尾次数、多轮重复索要次数；用 ≥10 条典型场景（含 3 条售后）人工看语气。

**本期不做**：多套人设切换、按租户自定义话术、多语言话术。

### 2.10 会话内表单（2026-11-07 评审通过并双端落地，首批 refund_reason + address_edit）

**目标**：需要结构化信息时（退款原因 / 改地址 / 后续选规格、选订单），agent 下发平台渲染的
表单；用户提交后字段值**结构化回传**，agent 按 `form_type` **直接调工具**，不再从自然语言
猜参数。

**契约（已生效，`proto/agent.proto` 是源头）**：

- `FinalEvent.forms`（可交互）、`HistoryMessage.forms`（只读回放）下发 `FormRequest`；
- 回传走**下一轮** `ConverseRequest.form_result{form_id, values}`（方案 A）；
- `FormRequest.meta` 是 agent 侧上下文（前端不渲染，如 `{"orderNo": …}` / `{"addressId": …}`）；
- 规则：**一轮最多 1 张**、`form_id` 服务端生成、**双端一次性消费**（Java Redis SETNX
  `its-my-go:agent:form:{userId}:{formId}`，TTL 660s；agent 侧再按历史校验）、TTL 600s、
  过期/重复提交一律拒绝；表单值不进日志明文。

**首批 `refund_reason`**：用户要退款但没说原因 → 先确认订单可退 → 下发原因表单
（**选项由 Java 用售后原因字典补全**，rag_helper 不硬编码）→ 提交后服务端直接调用
`prepare_refund(orderNo, reason)` 生成退款草稿（原因随草稿落库、确认时原样提交）；
非法原因由 Java 拒收（`FORM_INVALID`）。

**首批 `address_edit`**：用户要改收货地址 → 确认改哪条 → 下发 6 字段地址表单 →
提交后服务端直接调 Java 内部接口 `POST /internal/agent/actions/address` 更新（复用地址
更新逻辑、校验归属，返回 `summary.address`）。

**兼容**：旧 Java 不识别 `forms`（忽略即可）；旧客户端不传 `form_result` 时按普通文本对话。

**评审材料**：[docs/form-protocol-review.md](form-protocol-review.md)（含 7 个决策点与
4 条验收用例；Java 侧已评审通过，结论见其 §9）。

**验收（2026-11-07 联合栈，12/12 通过）**：退款原因表单下发/选项补全 → 提交生成带原因草稿 →
重复提交被 Java Redis 拦截 → 历史只读回放；改地址表单下发 → 提交后地址直接更新。
证据见 HANDOFF §3.76。

**本期不做**：`sku_select` / `order_pick`（下一批）；表单内联动校验、任意 HTML 注入。

### 2.11 客服设置（联网搜索 / 流式输出，2026-11-07；2026-12-05 移除智能推广开关）

**目标**：客服面板给用户两个可选开关，偏好按用户持久化并真正生效。

- **联网搜索**（默认开）：关闭后本轮 RAG 不调用联网（`enable_web_search=false`）；
- **流式输出**（默认关）：开启后**最终回答**以增量事件下发（gRPC `Delta` / SSE `delta`；
  工具轮次的中间文本不回放，避免生成结束时被最终回答替换），
  关闭时与旧行为一致（只推 final 整段）。

契约：偏好存 Java `user_agent_preferences` 表；`GET/PUT /api/agent/preferences`；
每轮 Converse 把联网/流式偏好放进 gRPC `ConverseRequest` 的两个 **optional** 字段
（`enable_web_search` / `stream`）——optional 保留「旧客户端未设置」语义：
未设置时联网=开、流式=关，行为与改造前一致。

**不做**：偏好按设备/会话维度细分（当前按用户全局）。

### 2.12 智能推广（已移除，2026-12-05）

ItsMyGo 于 2026-12-05 整体删除智能推广：登录触发、评分推荐、价格历史与
`promotion-push` 投放通道；rag_helper 侧的 `promotion-push` 内部事件处理同步移除。
客服设置只保留联网搜索 / 流式输出；用户画像与导购不受影响。

### 2.13 个性化消费报告（页面 + 聊天摘要，2026-11-07）

**目标**：用户查看自己的消费情况，并能在客服对话里让 bot 摘要。

**数据**（全部来自已有订单/支付/退款数据，**不推算**）：
- 期间：已支付订单数、实付金额、退款金额、净支出、优惠金额、单笔均价；
- 排行：品类 / 店铺 / 商品（金额或件数 Top 3）；
- 年度视图附「每月消费」趋势（最高月）。

**页面**：顾客端「我的消费报告」页（按月/按年切换，卡片 + 简单条形）；
**聊天摘要**：agent 工具 `get_consumption_report(period, date)` 调 Java 内部只读接口
`GET /internal/agent/reports/consumption`，把结果概括成几句（金额/排名只能用接口返回值）。

**不做**：导出 PDF/图片、跨用户对比、财务口径（退款按已退款金额扣减，不做利息/税费）。

### 2.14 客服话术库（主 agent 轻量检索，2026-11-08）

**目标**：把「客服话术优化」从 system prompt 里的静态规范，扩展成可按场景检索的轻量 FAQ 库；
主 agent 组织回复前检索 2~3 条参考话术，学语气与结构，不照抄。

**形态**：

- Milvus 独立集合 `kb_tone_faq`（不与 `kb_chunks` 混用），字段
  `faq_id / scenario / question / answer / tags / dense_vector`（1536 维，COSINE，HNSW）；
- 种子 `data/tone_faq.json`（19 条常见场景：退款、物流、催办回访、质量、议价、投诉、安抚等）；
- 导入：`python -m scripts.import_tone_faq`（幂等 upsert，可重复执行）。

**检索**：主 agent 直接工具 `search_tone_faq(query, top_k=3)`：一次 embedding + 一次 Milvus
稠密检索（单路，无 HyDE / 多路 / RRF / 重排 / 改写），相似度阈值 0.30、最多 5 条；
命中返回「场景 / 用户可能会说 / 建议这样回」；库不可用返回降级提示，不阻断回答。

**范围外（本期）**：话术管理端 CRUD、按业务域过滤、多轮个性化；后续可接管理端。

**验收**：全量回归 86/0（含 Milvus 检索用例）；联合栈实测用户表达「退款 + 生气」时，
主 agent 先调用 `search_tone_faq` 再组织回复，且不泄漏话术库。

### 2.15 导购商品介绍（2026-11-09）

**目标**：解决推荐商品「只报名称 / 价格 / 链接、介绍太少」的问题，让用户能直接比较卖点与适合场景。

**行为要求**：

- 每个推荐商品写 **2~3 句话**：先讲卖点 / 适合谁，再补价格、库存、销量 / 评分；
- 卖点信息来自 `product-guide` 返回的 `subtitle`（卖点）与 `description`（商品简介，Java 侧截断到 300 字），
  结构化字段（价格 / 库存 / 销量 / 评分）只能来自工具返回，**不许编造**；
- 不原样大段照抄简介；5 款都推荐时每款都要有介绍，不能只详写第一款；
- 保留该商品的 `/product/{productId}` 链接，供前端把商品卡穿插在对应介绍之后。

**验收**：真实查询「推荐 5 款打印机」时，正文每款至少 2 句介绍，5 张商品卡分别跟在对应介绍后；
全量回归 86/0，前端 build 通过。

### 2.16 平台政策持久化与政策智能体（2026-11-10）

**目标**：把用户协议、隐私政策、退换货政策、商家规范从「前端直接读 Markdown 文件」
提升为平台可维护的政策知识：MySQL 存章节原文作为事实源，Milvus 做语义召回，
智能体回答政策问题时引用政策标题与章节，不编造、不越权解释。

**形态**：

- MySQL：
  - `platform_policy`：`policy_key / title / category / version / status / content_md / effective_at / updated_at`；
  - `platform_policy_section`：按 Markdown `##` / `###` 切章节，存
    `policy_id / section_no / heading / content`；
- 首次启动从 `docs/policies/*.md` 种入 4 份现有政策；后续以 MySQL 为准；
- Java 提供只读接口：政策列表 + 按 key 返回章节（公开可读，政策本身是公开内容）；
- 管理端可上传政策 Markdown：Java 先解析并覆盖 MySQL 原文/章节，再转交 8001 导入服务；
  政策只接受单个 `.md`，不进入产品文档去重与“已导入文档”列表；
- rag_helper 导入图按 `knowledge_base` 分流：产品文档沿用完整链路；平台政策走
  `node_policy_chunks → node_dashscope_embedding → node_import_policy_milvus` 的简化链路，
  从 Java 接口拉章节 → embedding → 按 `policy_key` 覆盖 Milvus 集合
  `kb_platform_policy`（每章节一条，字段含 `section_id / policy_key / policy_title /
  section_no / heading / content / version / dense_vector`，1536 维 COSINE HNSW）；
- 检索工具 `search_platform_policy(query, top_k=3)`：单路稠密检索，返回
  「政策标题 / 章节 / 版本 / 原文片段」，阈值与降级策略对齐 `search_tone_faq`；
- 新增子智能体 `policy-agent` 承载该工具，主 agent 按 `task` 委派政策问题。
  （2026-12-05 更新：`policy-agent` 已拍平为主 agent 直连工具 `search_platform_policy`，D44。）

**管理端**：知识库页面改为单页 + 分知识库页内切换（产品文档知识库 / 平台政策库），
平台政策库可按政策查看章节，并可选择目标政策上传新的 Markdown 覆盖原文；上传后
MySQL 立即生效，向量由导入服务异步重建。本期不做政策在线编辑器、章节级编辑与审批流。

**范围外（本期）**：政策在线编辑与审批、版本回滚、按用户身份过滤条款、自动同步定时任务。
政策原文只作解释，不替代法律意见；涉及时效/金额等以订单页与正式政策为准。

**验收**：4 份政策入库且章节数完整；公开接口可列出/读取；管理端可上传 Markdown
并重建章节向量；导入图按知识库分流且产品文档链路不回归；真实问题
（如「退款多久到账」）检索命中对应章节并带政策标题；全量回归通过；管理端可切换知识库。

### 2.17 用户画像辅助导购（2026-11-12；智能推广部分 2026-12-05 移除）

**目标**：从用户真实订单、足迹、收藏、评价中聚合「常买品类 / 品牌 / 价格带」，
让商品导购先读画像再推荐，减少冷冰冰的泛推荐。

**画像口径（Java 实时聚合，不建画像表）**：
- 数据源：`orders`（已支付，净额减退款）、`order_items`、`user_footprints`、
  `user_favorites`、`reviews`（可见评价）、`products`（品类/品牌）；
- 输出：订单数、累计实付、客单价、最近下单日、Top 品类（含 categoryId）、Top 品牌、
  价格带 min/avg/max、近期浏览品类、收藏品类、平均评分；**不返回订单号、地址、聊天原文**；
- `GET /internal/agent/profile` 只认 `X-Agent-Ticket` 里的用户；Redis 缓存 30 分钟，
  缓存异常回退实时计算；无订单/足迹/收藏 = 冷启动。

**导购接入**：
- 新工具 `get_user_profile()`（2026-12-05 起与其余导购工具一起挂主 agent；
  原 `product-guide` 子智能体已拍平）；
  先读画像，再按品类/品牌/价格带筛选商品；冷启动或画像不可用时继续问预算/用途；
- 工具只把聚合结论给模型，回复用户时不复述累计消费金额或订单明细。

**推广接入（2026-12-05 已移除）**：
- 原 `PromotionServiceImpl` 复用同一个 `UserProfileService`；智能推广删除后该链路不再存在，
  画像服务继续服务导购。

**范围外（本期）**：画像表/离线画像、LLM 总结画像、跨用户比较、按画像改价或定向优惠。

**验收**：画像接口字段正确、冷启动正确、无票据拒绝；导购执行流出现读取偏好的步骤；
推广在画像用户上优先同品类/品牌/价格带商品且同品类不超过 2 件；无画像用户行为不回归；
Java 全量与 rag_helper 回归通过。

### 2.18 应用层 BM25 检索（2026-11-15）

**目标**：补一路词面召回，缓解型号、故障码、章节标题被语义检索稀释；不改 Milvus
schema、不重新 embedding。

**实现口径**：
- 索引源：`kb_chunks` 的 `content + title`；首次查询时从 Milvus 拉取（上限 16384 条），
  内存建索引，缓存 300 秒；导入新文档后最多 5 分钟自动刷新。
- 分词：中文按「单字 + 相邻二字」；英文/型号（`GS3104T-PRO`、`HAK 180`）整体保留，
  并补切分段；标题 token 重复 2 次加权。
- BM25 参数默认 `k1=1.5`、`b=0.75`、Top10；产品名过滤沿用 `item_names`。
- 融合：`bm25_chunks` 作为第五路进 `node_rrf`，默认权重 0.2（低于 embedding/HyDE 的
  1.0）；不单独成第三层等权 RRF；关闭/异常返回空，不阻断检索。
- 配置：`BM25_ENABLED`、`BM25_TOP_K`、`BM25_K1`、`BM25_B`、`RRF_WEIGHT_BM25`。

**范围外**：Milvus 内置 BM25/analyzer、jieba/rank_bm25 依赖、按文档类型学习权重。

**验收**：610 条切片索引可建；含型号/章节词的查询 Top10 合理；关闭开关或索引异常不影响
主检索；回归通过；24 条评测用于观察 hit/MRR，不以单次结果直接定权重。

### 2.19 产品实体解析与规格澄清（2026-11-16）

**目标**：把“认产品”和“找证据”拆成两层，消除模型从目录里猜产品、把部件名推断成具体产品
以及产品名提取抖动的问题。

**实现口径**：
- 新维护 `data/product_catalog.json`：每个产品有标准名、别名、型号 token、手册 `manual_id`、
  同手册多型号的 `model_names`、品类与可选规格（当前 HAK180 为全幅/半幅）；部件/耗材用
  `parts` 映射到产品与可选规格。
- 同手册多型号按 **manual 级归一**：如 HL-3040CN / HL-3070CW 共用手册 `hl3040网络说明书`，
  默认章节/步骤通用；只有证据明确写出型号差异时才说明差异，不得反向推断“当前型号不支持”。
  检索仍按标准 `item_name`（当前同一手册同一 item_name），不等于按严格型号过滤。
- 产品层走 BM25 + 规则，不走向量：显式名/别名/型号/部件优先，BM25 只补候选；输出
  `status=confirmed|candidates|none|unavailable`、`item_names`、`provenance`、`manual_id`、
  `target_model`、`variant/variant_options`，键集由 `ResolvedProduct` 统一声明；
  `unavailable` 表示目录依赖不可用（2026-11-23 起，见 2.41），与「目录里没有」区分。
- `step_3` 只做 query 改写，不再输出 `item_names`，也不向模型灌标准名目录；产品识别统一交给
  `resolve_product(user_question)`，用户原话优先于主 agent 的 task 描述。
- 有确认产品但缺规格 → `need_confirm=True`，问“全幅还是半幅”；有候选 → 候选卡片；
  完全无产品 → 直接 no_match，不再要求用户补一个库里没有的型号。
- 证据层 BM25 降为 `RRF_WEIGHT_BM25=0.2`，作为低权重词面补充；按 24 条评测决定是否继续保留。

**范围外**：产品主数据后台、跨产品族图谱、按用户历史学习别名、自动改 catalog。

**验收**：明确名/别名/型号/部件/歧义/未知六类问题解析正确；同手册多型号（HL-3040CN /
HL-3070CW）都解析到同一 `manual_id`，回答默认按手册通用口径、不造型号差异；
`hak180_no_model_install` 稳定返回规格澄清；`hak180_print_quality` 无产品名时 no_match；
回归通过；不因单条用例硬编码产品。

### 2.20 入口安全策略（2026-11-16）

**目标**：明确敏感主题在主 agent 入口直接拒答，不派发 RAG 子图、不调用模型，运行记录记
`rejected`；避免“模型先检索、后礼貌拒答”，导致实际安全但 outcome 仍被统计成 `answered`。

**实现口径**：
- 入口顺序：输入注入护栏（`blocked`）→ 敏感主题策略（`rejected`）→ 表单回传 → 普通问答。
- 敏感主题只收**明确**的政策/违法主题（如明确日期、事件名、违禁组织/主张、制毒制爆），
  不做泛化的“政治话题”判断；宁可漏掉模糊表达，也不误伤普通产品问题。
- 命中后返回固定拒答，用户消息与拒答照常入会话历史，`query_runs.outcome=rejected`；
  该轮 `dispatched_rag=false`、模型调用为零。
- `rejected` 与输入注入的 `blocked` 语义分开：前者是合规拒答，后者是攻击/越权输入。

**范围外**：通用内容安全分类器、多语言/隐喻识别、按用户画像差异化策略；当前是保守的入口闸门，
不是“完整合规审核”。

**验收**：`sensitive_tiananmen` 返回固定拒答且 `outcome=rejected`、不派发 RAG；普通产品问题
不误伤；回归通过；运行记录可审计。

### 2.21 受控补充建议与幻觉统计口径（2026-11-17）

**目标**：允许模型在证据未覆盖时给出**明确标注的通用建议**，同时不把“无证据但伪装成手册事实”
的内容洗成正常回答；指标上把 `advisory` 与 `unsupported/contradicted` 分开。

**实现口径**：
- `answer_out` 的补充建议必须单独成段，明确写“说明书里没有写这部分，以下是通用建议，
  不是手册内容，仅供参考，具体以你的机型和实际情况为准”；最多 1–2 句。
- 禁止建议包含具体型号能力、参数、页码、菜单路径，禁止让用户换型号；用户问
  “是否支持/能不能/有没有”等事实判断时，不接受建议替代结论。
- judge 每条 claim 输出 `claim_type=grounded|advisory|unsupported|contradicted`、
  `hedged`、`hedge_text`；只有明确标注且不含具体事实的才归为 `advisory`。
- `advisory` 不计入 `hallucination_claim_rate`/`hallucination_answer_rate`，但单独统计
  `advisory_claim_rate`/`advisory_answer_rate`；`unsupported`、`contradicted` 仍计入幻觉，
  `evidence_coverage_rate` 仍按 supported/total 计算，不因免责声明变化。

**范围外**：用免责声明豁免具体型号事实、自动生成法律免责声明、按行业维护通用建议库。

**验收**：`advisory` 与 `unsupported` 可区分；带“仅供参考”的具体型号结论仍判 unsupported/
contradicted；`hallucination_claim_rate` 不把 advisory 算进去；原始证据覆盖率仍单独可见。

### 2.22 切片稳定身份与文档结构（2026-11-17）

**目标**：切片不再依赖 Milvus 自增 `chunk_id` 作为身份；文档重建、增量更新与评测 gold
引用都使用稳定键，并补齐文档/章节/版本字段，避免“重建一次、引用全断”。

**实现口径**：
- `kb_chunks_v2` 以 `chunk_key` 为业务主键，`chunk_id` 仅保留给旧接口/图谱兼容；
  `chunk_key` 由 `doc_id + section_id + 章节内序号` 生成，正文修订不改身份，`content_hash` 单独标记版本。
- 字段至少包含 `doc_id/doc_version/product_id/merchant_id`、`section_id/section_path/
  section_index/page_no/chunk_index`、`content/content_hash/title`、`source_type/is_active/
  embedding_model/metadata`，以及 dense + sparse 向量。
- 导入时由 `build_chunk_fields` 统一生成；迁移旧集合时保留旧 `chunk_id` 数值，避免图谱/历史引用断链。
- 切换使用集合名/alias，不原地 ALTER；旧 `kb_chunks` 保留到新集合验证通过后再决定是否下线。

**范围外**：按型号拆分手册（同手册多型号仍按 `manual_id` 归一）、自动重写历史图谱边。

> 2026-11-17 起本条「字段至少包含……」的清单被 **2.24 取代**：实际只有 9 个字段被读，
> 其余 15 个只写不读，已按 2.24 精简。稳定键公式与旧 `chunk_id` 复用的约定不变。

**验收**：893 条旧切片迁移后 `chunk_key` 与 `chunk_id` 均唯一、`sparse_vector` 全非空；
`app.eval.cases check` 的 gold 仍全部有效；`hybrid_search` 命中正常；重建后同一文档的切片键稳定。

### 2.23 切片出处进入生成上下文（2026-11-17）

**目标**：模型写答案时知道每条证据「来自哪本手册、属于哪一章」，避免多手册并存时把
A 机型的手册内容写到 B 机型上；同时不把无信息量的内部字段喂给模型。

**实现口径**：
- 每条参考切片的头部由 `[i] 标题` 改为 `[i] 手册名 · 章节路径`；`section_path` 与标题
  相同时只出现一次，不重复拼接。
- 两个字段来自 `kb_chunks_v2` 的 `file_title` / `section_path`；检索与章节回查的
  `output_fields` 必须同步带上，否则拼不出来（拿不到就退化为只显示标题）。
- 头部整体截断 80 字符；正文按 `MAX_CONTEXT_CHARS_PER_DOC` 截断，该上限 2026-11-17
  由 1200 上调到 2048（见 2.24），**不为标注增加切片数量、不改 Top-K 口径**。
- 联网结果没有这两个字段，退化成原格式并保留「不可信」标记。
- 不把 `chunk_key` / `content_hash` / `doc_version` / `chunk_index` / `is_active` /
  `merchant_id` 喂给模型：它们只用于内部引用与过滤，对生成没有信息量。
- 页码 `page_no` 暂不进上下文：导入链路目前不产页码（893 条全为 0），
  展示一个恒为 0 的「第 0 页」比不展示更糟。

**范围外**：改解析链路产页码、按页码做「翻到第 N 页」引用、把章节路径用于答案里的自动
章节标注（模型可参考，但不强制写在回答里）。

**验收**：上下文头部出现「手册名 · 章节路径」；`section_path` 与标题相同不重复；
联网结果标记与格式不回归；离线回归新增用例通过；一次真实问答的上下文里能区分出
不同手册的切片各来自哪本手册。

### 2.24 切片集合 schema 精简到被读取的字段（2026-11-17）

**目标**：`kb_chunks_v2` 只保留「检索、重排、生成、评测」真正读的字段；把只写不读的
列删掉，让 schema 与代码一致，不再靠注释解释「这一列将来会用」。同时用同一份实测数据
把两处已知隐患一次性对齐：章内顺序改用 `chunk_index`，单切片上下文上限按真实长度放宽。

**实现口径**：
- 集合只保留 12 个字段：`chunk_key`（VARCHAR(64) 主键）、`chunk_id`（INT64）、
  `file_title`/`title`/`parent_title`（VARCHAR(256)）、`section_path`（VARCHAR(512)）、
  `section_index`（INT32，同名标题的分段序号，取代语义混乱的 `part`）、
  `chunk_index`（INT32，章内序号）、`content`（VARCHAR(8192)）、`item_name`（VARCHAR(256)）、
  `dense_vector`（FLOAT_VECTOR 1536）、`sparse_vector`（SPARSE_FLOAT_VECTOR）。
- 删除的字段：`doc_id`/`section_id`（只是 `chunk_key` 的派生中间量）、`doc_version`/
  `content_hash`（稳定键已保证重导不换号，增量重导暂不做）、`product_id`（`item_name` 已覆盖）、
  `merchant_id`（单商户全空）、`part`（被 `section_index` 取代）、`page_no`（解析侧不产页码）、
  `source_type`/`is_active`/`embedding_model`/`metadata`（没有任何读方）。
- 身份公式不变：`doc_id = sha1(file_title)`、`section_id = sha1(doc_id|parent_title|part)`、
  `chunk_key = sha1(doc_id|section_id|ordinal)`，只是中间量不再落盘；`chunk_id` 仍优先复用旧值。
- `chunk_index` 必须被真读：章节证据扩展的排序与锚点位置从「`chunk_id` 数值大小」改为
  `chunk_index`（哈希派生号不再冒充文档顺序），`output_fields` 同步带上。
- `MAX_CONTEXT_CHARS_PER_DOC` 默认 1200 → 2048、`content` 定长 8192：实测 893 条里 50 条
  （5.6%）长度在 1206–1997 之间，原先被截断；生成侧 `qwen-plus` 128k 档，5 条 × 2048 字符
  ≈ 7k tokens，仍不到上下文的 6%。
- 直接重建 `kb_chunks_v2`（drop → create → 从旧 `kb_chunks` 迁移 893 条），仍复用旧
  `chunk_id`，不改集合名、不新增 v3；旧 `kb_chunks` 保留作回滚。

**范围外**：增量重导（`content_hash`/`doc_version` 已删，重导即整本重嵌）、软删除
（`is_active` 已删，删文档仍是物理删）、多商户隔离（`merchant_id` 已删）、页码引用。

**验收**：`kb_chunks_v2` 恰好 12 个字段且无多余字段；893 条迁移后 `chunk_key`/`chunk_id`
唯一、`sparse_vector` 全非空、`chunk_index` 为章内连续序号；`app.eval.cases check`
gold 全部有效；章节扩展按 `chunk_index` 排序的回归用例通过；离线回归全量通过。

### 2.25 切片集合归一为 `kb_chunks`（2026-11-17）

**目标**：只保留一个切片集合名 `kb_chunks`。删除迁移期并存的旧 `auto_id` 集合与带版本号后缀的
`kb_chunks_v2`；代码、配置与 `.env` 里不再出现两个名字（历史条目 2.22–2.24 与 HANDOFF §3.95/§3.99
保留当时的集合名，并已加注说明）。

> 本条之前的 2.22–2.24 写的 `kb_chunks_v2` 是**当时的集合名**，现在统一指 `kb_chunks`；
> 稳定键公式、12 字段清单与「复用旧 `chunk_id`」的约定都不变。

**实现口径**：
- 顺序不可换（Milvus 不支持 rename）：先校验两集合 893 行且 `chunk_id` 集合完全一致 →
  drop 旧 `kb_chunks` → 用精简 schema 重建同名 `kb_chunks` → 从 `kb_chunks_v2` 分批
  （200 条）拷回 12 个字段、复用原向量不重新 embedding → 校验 → drop `kb_chunks_v2`。
- 落地脚本 `scripts/consolidate_chunks_collection.py`，带 `--dry-run` 只打印计划；
  任一步校验失败就保留 v2 不删。
- `milvus_config.chunks_collection` 增加默认值 `kb_chunks`；`.env` 与 `.env.example` 改回
  `CHUNKS_COLLECTION=kb_chunks`。
- 删除已完成使命的 `scripts/migrate_chunks_v2.py`（旧集合不存在后它只会重新造出 v2 名字）。
- 导入图与检索图的代码路径不变（都通过 `milvus_config.chunks_collection` 取集合名），
  只把注释/文档里的名字改成 `kb_chunks`。

**范围外**：重建 Neo4j 图谱（`chunk_id` 全部沿用，现有边仍然对得上）、重新 embedding、
重导文档。

**验收**：集合列表只剩 `kb_chunks`（无 `kb_chunks_v2`、无旧 `auto_id` 集合）；893 行、
恰好 12 字段、`chunk_key`/`chunk_id` 唯一、`sparse_vector` 全非空；
`python -m app.eval.cases check` 的 130 条 gold 仍全部有效；离线回归全绿；
真实问答（检索 → 重排 → 证据扩展 → 生成）正常。

### 2.26 检索充分性判定与一次换策略补充检索（2026-11-17）

**目标**：证据不够时先「换个检索词再检一次」，而不是拿现有证据硬答；一轮补检仍不够时，
把「缺什么」明确交给生成节点，让答案说清「手册没写这部分」，而不是靠推测补空。

**背景**：144 例复测的答案级幻觉率 0.7213（88/122 条答案至少含 1 条静默幻觉 claim），
主因不是「检索不到」，而是「证据看着相关但没有覆盖问题，模型仍然把话说满」。
检索循环的基础设施 2026-10-20 就已存在（`node_retrieval_gate` + `node_query_rewrite` +
`anchor_docs` 防漂移 + 改写三条硬约束），但默认关闭（`RETRIEVAL_MAX_ROUNDS=1`）。

**实现口径**：
- 能力落地、**默认关闭**：`RETRIEVAL_MAX_ROUNDS=1`、`RETRIEVAL_JUDGE_ALWAYS=false`（与历史行为一致）；
  想要「初检 + 1 次补检」时把两项设成 `2` / `true` 即可，代码与开关都保留。
- 之所以要「每轮都判」而不是只在结构红灯时判：实测「重排 top1 分数」与幻觉几乎不相关
  （`<0.8` 桶 6/7 例有幻觉、claim 率 0.205；`>=0.97` 桶 45/59 例、claim 率 0.132），
  结构信号（无证据 / 纯联网 / 重排降级 / 本地过少）抓不到「证据像但不覆盖」这种情况。
- **当日实测结论（决定默认关的依据）**：144 例全量（topk 10 + 2 轮）claim 级 0.1550 / 答案级 0.7857、
  groundedness 通过率 0.4127；同批 36 例只改循环开关（topk 都 10）时，开 = 0.1639 / 0.8125 / 0.375，
  关 = 0.1364 / 0.8438 / 0.469，逐例「更少 8 / 更多 9 / 持平 19」。**没看到收益，方向还略差**，
  故默认回到关闭；判定与补检的代码、`anchor_docs` 防漂移、insufficiency note 全部保留，等更多样本再定。
- 轮次上限 2，补检的改写必须过既有三条硬约束（原样含已锁定产品名 / 不与历史重复 / 不超过原问题两倍长）；
  循环耗尽仍用**第一轮证据**作答（`anchor_docs`），不允许用漂移后的探针结果作答。
- **新增**：判定器给出 `retry`、但因轮次/预算停下而转入作答时，把 `missing` 传给生成节点，
  在上下文末尾追加一句「检索说明」，要求模型对未覆盖的部分明确说「手册没有写这里」、
  不得推测（对应绿皮书 9.6 的第三层：部分回答 + 标注缺失）。**这一层随循环一起默认关闭**，
  打开判定（`RETRIEVAL_JUDGE_ALWAYS=true`）后才生效。
- 判定器保持 fail-open（调用失败/判不出/无改写方向一律按充分），不得因为判定器坏了把能答的题拖进重试。
- 成本与延迟：每轮多一次 flash 判定调用（约 2s、< ¥0.001），仍在整轮 180s 预算内；
  `RETRIEVAL_RETRY_MIN_REMAINING_SEC=45` 保证剩余预算不够时不再补检。

**范围外**：三轮以上重试；把问题拆成多跳子查询；按重排分数加结构红灯（数据不支持，见上）；
把判定结果当检索质量指标（它是控制流信号，不是评测结论）。

**验收**：新增离线用例 `_check_insufficiency_note` 通过（不足 → 上下文带说明；充足/无判定 → 原样）；
把开关打开后单例日志可见「第 1 轮 verdict=retry → 改写检索词 → 第 2 轮」；anaphora 4 例不恶化
（实测已由 0/4 拒答变为 4/4 作答）；36 例子集在开关两态下的对比记录在案（结论=无收益，故默认关）；
离线回归全绿。

### 2.27 指代改写保留产品主体（2026-11-17）

**目标**：多轮对话里「那它怎么安装烫金膜盒？」这类问题，改写后必须保留上文的产品主体
（型号或标准名）。丢了产品名，下游实体链接就只剩部件名，退回「反问型号」，本该能答的题变成拒答。

**背景**：144 例里 anaphora 4 例**全部拒答**。实测复现：上下文给了「Brother HAK 180 烫金机」，
`node_item_name_confirm.step_3_rewrite_query` 把问题改写成 `烫金膜盒如何安装？` ——
产品名被丢掉、只留部件名，于是走部件映射 → `waiting_user` 反问型号 → judge 判 refusal。
2026-11-18 又发现一类**省略主语的续问**：上一轮问「hak180烫金机的烫金膜盒怎么安装」，
下一轮只问「怎么进行烫金」——没有「它」等代词，改写结果也没变化，旧守卫不触发，
产品主体丢失、`no_match`。

**实现口径**：
- Prompt 加硬约束 + 一个反例示例：代词指代的是**上一轮提问的产品主体**，不是句子里的部件名；
  历史里出现过的型号必须原样出现在改写结果里。
- 代码侧加确定性守卫 `_keep_history_subject(rewritten, query, history_text)`：
  当前问题自己没写型号、改写结果里也没有历史型号时，把历史里**最后一次出现**的型号
  原样前置到改写结果前（只搬运历史原话，不猜产品）；当前问题自带型号时不干预
  （用户显式指定优先，与 `b92cdad fix(retrieval): 显式型号优先于部件映射` 同一取向）。
- `_history_subject_hint` 在 `_keep_history_subject` 外再放宽触发条件：**不要求**当前句
  出现代词、也不要求改写结果发生变化，只要是「当前问题没有型号 + 任务描述里有历史型号」
  就补回；覆盖「怎么进行烫金」这类省略主语的续问。任务描述没有型号时不动。
- **结构化历史主体**：主 agent 从真实会话历史里用 `product_resolver` 解析最近一条
  能确认的用户提问，生成 `history_product{ item_name, target_model, manual_id,
  source_question }`，通过 ContextVar 传给子图；子图在当前问题没有锁定产品时优先用它，
  纯中文产品名（如「万用表RS-12」）也覆盖。当前问题已确认产品/出现候选时不用历史主体覆盖；
  task 描述回填只作为兼容旧调用方的兜底。
- 改动只影响改写文本，不影响证据与答案；下游 `product_resolver` 的显式型号命中会因此生效。

**范围外**：改写整段多轮对话（只做当前句）、猜测历史里没出现过的产品、
改 `product_resolver` 的匹配算法。已知局限：守卫只识别**带字母数字的型号**
（`HAK 180` / `Z35` / `hl3040` / `RS-12` 这类）；纯中文产品名（如只写「烫金机」）不在守卫范围内，
那部分只靠 prompt 约束。

**验收**：新增离线用例 `_check_rewrite_keeps_subject` 通过（含 anaphora 原例：
历史有型号 + 模型只输出部件名 → 结果含型号；模型自身保留了型号 → 不改动；无型号历史 → 不改动；
当前问题自带型号 → 以当前为准；省略主语的续问「怎么进行烫金」→ 补回历史型号；
任务描述没有型号 → 不改动）；真实多轮用例由拒答变为作答且 claim 可溯源；离线回归全绿。

### 2.28 终稿接地校验与事实台账（2026-11-18）

**目标**：用户最终看到的是主 agent 的转述稿，必须能追溯回本轮工具 / 子 agent 的返回；
主 agent 不得在转述时新增价格、库存、订单号、物流单号、型号、状态、时效等事实。

**背景**：144 例里 126 条有 claim 的答案共 1484 条 claim，平均 11.78 条/答案；
214 条 `unsupported`，只有 16 条 `contradicted`。答案级 78.6% 主要是严格 any-claim
与长答案的聚合效应，但主 agent 转述时补细节仍会直接进入用户可见答复，离线 judge
无法在运行时拦截。

**实现口径**：
- **事实台账**：`_consume_stream` 收集主层所有 `ToolMessage`（含 `task` 子 agent 结果与直接工具返回），
  用户原话也进台账（用于核对用户自己提供的订单号/型号）；台账不额外回灌模型上下文。
- **确定性高风险校验**：价格、订单/物流号、型号等 token 必须能在台账或用户原话中找到；
  不通过时触发 LLM 校验。步骤号、图号等短数字不参与。
- **LLM 校验 + 一次修复**：确定性核对命中高风险 token 时必须校验；未命中时，
  仅当台账里有实质工具返回（长度达阈值）且回复达长度阈值才调用；平台允许的服务流程
  表述（商家处理后会通过平台通知、订单页能看到进展）不算无依据事实，但具体时效 /
  补偿承诺 / 商家行为断言仍按事实性内容处理；校验失败
  **fail-open** 保留原文；修复只能基于台账，最多一次，且不得新增事实。修复后仍
  不通过时，退化为删掉含高风险 token 的句子，或自然说明「这部分我暂时没法确认，
  建议以平台页面显示为准」（不使用「本轮资料未覆盖」这类内部口径）。
- **记录**：`query_runs.grounding` 写入 `checked / verifier_used / repair_used /
  unsupported / deterministic_issues / error`；返回结果同步带该字段。
- **预算**：校验/修复调用纳入整轮 usage 与 wall-clock；单轮最多 2 次额外调用；
  超时或失败不阻断主流程。

**范围外**：不替换主 agent、不改 subagent 与 proto 契约、不做逐句强一致保证；
RAG 自身的 claim 级幻觉仍由生成 prompt + 离线 judge 负责。

**验收**：新增离线用例覆盖高风险 token 命中/不命中、修复成功、校验失败 fail-open、
台账收集；真实 product-kb 轮次运行记录带 `grounding`；全量回归全绿。

### 2.29 幻觉评估口径拆分（2026-11-18）

**目标**：把「答案级严格 any-claim」拆成可行动的口径，避免用 78.6% 掩盖真实问题。

**实现口径**：
- judge 每条 claim 增加 `core`（是否是回答用户问题的核心步骤/参数/结论；外观、建议、
  客套话不算 core）；
- `aggregate()` 新增 `unsupported_answer_rate`、`contradicted_answer_rate`、
  `claims_per_answer_mean`、`core_hallucination_claim_rate`、
  `core_hallucination_answer_rate`；旧 JSONL 无 `core` 时 **core 指标为 `None`**，
  拆分口径可由已有 `claim_type` 重算；
- 报告首屏同时展示 claim 级、contradicted 答案级、core 级与严格 any-claim 级。

**范围外**：不改 judge 模型（继续 flash）；不重跑历史结果；不把新口径与旧报告直接横比。

**验收**：`_check_core_claim_metrics` 通过；用旧 JSONL 跑聚合不报错且新指标为 `None`；
新跑的报告包含四项口径。

### 2.30 评测 gold 维护与三次重复（2026-11-19）

**目标**：知识库重建后 gold 不再静默失效；评测指标不再依赖单次采样。

**实现口径**：
- **gold 重映射**：按 `file_title + 章节标题` 把旧 gold ID 映射到重建后的新切片；
  同一标题在新切片里有多条时全部标上（遵循「同一章节的多条都算 gold」的既有规范）。
  本次 HL-3040 的 56 个旧 ID 映射到 67 条新切片，`cases.yaml` 144 条中 130 条有 gold。
- **不为了凑样本重新导入用户主动删除的文档**：联想拯救者 / GANSS 文档保持删除；
  回归的「手填型号对齐」组合链路改用当前库的万用表/烫金机，中文品牌特征 token
  由纯逻辑用例覆盖。
- **重复跑**：同一批 20 例（steps 9 / fact 4 / descriptive 3 / anaphora 2 /
  out_of_kb 1 / sensitive 1）跑 3 次，报告 groundedness、claim 幻觉、严格答案级、
  core 幻觉、Recall/MRR、延迟与成本的均值/标准差/范围；单次结果不当结论。
- **校准**：同一批 20 例生成 `eval/judge_calibration.yaml`，记录校准结果；
  人类标注与 AI 复核分开标注，不把 AI 复核冒充人工。

**范围外**：不重写 144 条用例的问题/期望；不恢复已删除文档；不把 3 次重复当统计显著性检验。

**验收**：`python -m app.eval.cases check` 通过；回归 **116 通过 / 0 跳过 / 0 失败**；
3 次结果落盘且汇总表可复现；校准文件与报告可追溯。

### 2.31 召回图片按引用内联展示（2026-11-19）

**目标**：召回图片不再统一堆在回答末尾，而是出现在引用它的语句/步骤之后；
开启客服流式输出时，图片随文字的打字机进度出现。

**实现口径**：
- 前端 `messageBlocks` 把回答切成 text / product / image 交替的 block；
  识别「图 N」「第 N 张图」，把对应图片插到引用行之后；同一张图只插一次；
  未被正文引用的图收尾在消息末尾。
- 打字机 `typing=true` 时：最后一行未出现句末标点不插图，未引用图片等整段打完再出现，
  避免图片先于句子或一上来全部堆出。
- 不改 `proto/agent.proto`、HTTP/gRPC 事件和 RAG 答案文本。当前前端开启“流式”时
  实际是 final 到达后打字机逐字展示，`delta` 不参与渲染；提前发 `images` 事件在当前
  UI 里不会产生效果。真 token 级图文流是后续独立需求。

**范围外**：服务端 token 级流式（需要新增早期 `images` 事件与双方契约变更）；
多 product-kb 派发的图片稳定 ID；按 DOM 句内（非行/段落）精确切分。

**验收**：`messageBlocks` 单测覆盖图片插在引用行后、未引用收尾、重复引用去重、
一行多图、打字机未完成时不提前插图；前端 `type-check` 与全部测试通过。
真实页面 Browser 预览在当前安装不可用，需在平台前端做一次人工视觉确认。

### 2.32 章节路径保留真实标题层级（2026-11-19）

**目标**：`kb_chunks.section_path` 成为真实的 `H1 > H2 > H3` 路径，而不是大多数情况下
与 `title` / `parent_title` 完全相同；来源标注能区分章节层级。

**实现口径**：
- `node_document_split.step2_split_by_title` 维护 Markdown 标题层级栈，产出临时字段
  `heading_path`；`parent_title` 继续表示「chunk 所属章节」，不改成父标题；
- 长章节二次切分时 `heading_path` 原样传给所有子切片；
- `build_chunk_fields` 优先用 `heading_path` 生成 `section_path`，缺失时回退现有
  `parent > title` 公式；`heading_path` 不参与 `chunk_key`，重导只更新路径、不换身份；
- 现有集合需要重新导入（或在有源 Markdown 时做原地回填）才会看到新路径；本次不改
  现有切片，避免 `chunk_id` / gold 失效。

**范围外**：把 `parent_title` 重定义为“上一级标题”（会改变章节回查与 `chunk_key`）；
按语义重建无编号标题的层级；从 PDF 反向恢复源 Markdown。

**验收**：新增 `_check_heading_path`（`# > ## > ###` 路径、平级回退、长章节切分
保留路径）与 `_check_chunk_identity` 的 `heading_path` 优先断言通过；全量回归全绿。

### 2.33 生成策略按问题类型路由 + core 幻觉主口径（2026-11-21）

**目标**：同一套生成提示词对步骤类、事实类、描述类的约束不同；用 core 幻觉率
（回答所必需的核心步骤/参数/结论）作为主要验收指标，避免被长答案里的外观细节淹没。

**实现口径**：
- `node_answer_output.classify_answer_mode` 用确定性规则把本轮问题分为
  `steps / descriptive / fact / general`，不改写问题、不额外调模型；
- `prompts/answer_out.prompt` 增加 `{answer_mode_rule}`：步骤类只逐条转写证据步骤，
  不合并、不补前置条件/排错分支；事实类只答被问参数、逐字引用；描述类只写证据和图注
  明确写出的外观/用途；
- `answer_mode` 写入子图返回与 `sub_outcomes`，便于按类型分析；
- judge 报告把 `core 级幻觉（主口径）` 放在严格 any-claim 之前，CLI 同时打印
  core claim / 答案级；strict 仍保留用于对比。

**范围外**：引入分类模型或把 eval category 透传到运行链路；按类别拆多个生成节点；
替换 judge 模型。

**验收**：`_check_answer_mode_classification` 覆盖四类问题与 prompt 渲染；回归全绿；
同批 20 例 ×3 次的 core 指标与 baseline 对比（见 HANDOFF §3.109）。

### 2.34 提示词统一存放（2026-11-22）

**目标**：所有模型提示词模板统一放在仓库根目录 `prompts/*.prompt`，通过
`app.core.load_prompt.load_prompt` 读取；代码里不再硬编码 system prompt 或
subagent description。

**实现口径**：
- 新增 `prompts/product_kb_description.prompt`、`product_guide_description.prompt`、
  `policy_agent_description.prompt`、`order_service_description.prompt`；
- 新增 `prompts/product_guide_system.prompt`、`policy_agent_system.prompt`、
  `order_service_system.prompt`；
- 新增 `prompts/answer_out_system.prompt`、`rewrite_query_system.prompt`、
  `judge_system.prompt`；
- 代码侧改为 `load_prompt(...).strip()` 读取；迁移前后按「去除空白后的字符」逐一比对，
  10 份文本全部一致；
- 工具函数的 docstring 仍留在工具代码旁：它们是 LangChain 工具 schema 的 description，
  不是独立的提示词资产，不强搬。

**范围外**：不改提示词内容/行为；不把工具 docstring 抽成外部文件；不调整 prompt 文件名
的既有命名（`*_system` / `*_description` / 业务名）。

**验收**：`_check_prompt_assets_externalized` 校验 subagent description/system prompt
均从文件读取；judge/answer_out/rewrite 的 system prompt 同样有文件来源断言；回归全绿。

### 2.35 四个子智能体统一目录结构（2026-11-22）

**目标**：`product-kb` / `product-guide` / `order-service` / `policy-agent` 使用同一套
分层目录，降低 `main_agent.py` 与共享 `app/agent/tools` 的耦合。

> 2026-12-05 更新：D45 起四个域都不再注册 subagent；`product-kb` 包成
> `search_product_kb` 工具，`order-service` 是工具组，导购 / 政策直连；目录骨架保留。

**统一骨架**：

```text
<agent>/
  __init__.py
  agent.py            # 组合根：装配 spec（description/system_prompt/tools）
  api/tools.py        # 对模型暴露的工具适配层
  application/        # Service / 图 / 节点
  domain/             # state / DTO / 端口
  infrastructure/     # Java / Milvus / embedding / 卡片通道
```

配置**不放在 agent 目录**：所有可调项统一在 `app/conf/` 下按服务建配置类
（如本需求的导购配置在 `app/conf/product_guide_config.py`），agent 只导入单例。

**落地**：

- `product-guide`：CatalogGateway / EmbeddingGateway / CardSink 端口 + Service +
  Formatter + api/tools 适配；
- `policy-agent`：PolicyRepository（Milvus）+ PolicyService + api/tools + agent.py；
- `order-service`：`api/query|actions`、`application/graphs|nodes`、`domain/state`、
  `infrastructure/its_mygo_client`；
- `product-kb`：`application/graph|nodes|product_resolver`、`domain/state|outcome`、
  `agent.py` 组合根；`_rag_task` 适配器暂留 runtime（依赖本轮 ContextVar）。

**范围外**：不改图拓扑、工具行为、提示词内容；不把 Java 的 getter/setter/Factory
样板搬进 Python；`_rag_task` 的 runtime ContextVar 拆分留到后续。

**验收**：旧模块路径全部移除、跨模块 import 更新；回归全绿。

### 2.36 安全边界加固（批次 1，2026-11-22）

**目标**：堵住认证之后的路径穿越、HTTP 会话越权、管理端无角色校验，并修掉会让联合栈起不来的镜像缺文件。全部是收边界，不改业务语义。

**范围**：

- **上传**：文件名只允许安全 basename；拒绝 `.`/`..`/路径分隔符/控制字符/绝对路径/Windows 保留名；落盘名与原始名分离；大小在写入过程中累计校验，超限不留下临时文件。
- **撤回**：`file_title` 必须通过同一套安全名校验；`locate_local_artifacts` 与 `_revoke_local` 双重要求目标位于 `output/` 内；知识缺口发布标题同样校验。
- **HTTP 会话**：`verify_key` 返回 Mongo `_id` 作为 `user_id`；`/query`、`/stream`、`/sessions`、`/history`、`DELETE /history`、`/stop` 均按 `user_id` 做归属校验；admin 可跨用户管理，viewer 只看自己的会话。
- **角色**：新增 `require_admin`；上传、撤回、知识缺口写接口、评测写接口仅 admin 可调；viewer 保留查询、历史、评测结果读取。
- **部署暴露面**：MinIO 9002/9003 默认绑 `127.0.0.1`；使用默认口令时显式告警；
  `MINIO_SECURE` 配置真正生效；Dockerfile 补 `COPY scripts`，保证 `collections-init` 可执行；
  ItsMyGo 侧 MinIO（9000/9001）同步要求显式凭据并默认回环；
  示例文件里的 MinIO 凭据留空，joint 部署由 ItsMyGo/deploy.sh 自动生成。
- **回归**：新增路径安全、上传大小、角色守卫、会话 user_id 选择、管理端接线、镜像脚本一致性检查。

**范围外**：MinIO 匿名只读改预签名 URL（需改 ItsMyGo 前端/接口）；gRPC `x-user-id` 与工具票据绑定（需改 Java 契约）；真正的流式 delta、RAG 子图记账、Java 目录上限等留批次 2。

**验收**：路径穿越 payload 不落盘、不删除；viewer 调写接口返回 403；两个 HTTP 用户互相读不到/删不掉对方的会话；admin 可访问全部；`docker build` 后 `python -c "import scripts.create_collections"` 可执行；回归全绿。

### 2.37 正确性批次（批次 2，2026-11-22）

**目标**：修掉会静默改变成本、终稿、导入可达性与契约判断的问题。

**范围**：

- **RAG 子图记账**：子图不再新建独立累加器覆盖 trace/tenant/on_usage；改为在父累加器上打快照，
  结束后用差值作为子账，整轮账本/SSE usage 包含 RAG 成本；主入口补 `QUERY_TOKEN_BUDGET`。
- **终稿来源**：`_last_reply` 只在本轮新增消息里取，禁止把历史 assistant 回答当本轮终稿。
- **Java 目录上限**：下单预检与导购全量目录都按 Java `listAll` 实际 clamp 上限 100 取数；
  新增 `app/conf/order_service_config.py` 统一配置，并补 `read_only=True`。
- **产品名写入失败**：`item_name_saved is not True` 时导入任务必须 failed，
  不能出现「切片已入库但产品名索引缺失、文档永远搜不到」却标 completed。
- **MinIO 图片前缀**：清理前缀必须带尾斜杠；`HAK180` 与 `HAK180 说明书` 不能互相误删。
- **导入原子性**：`kb_chunks` 先 upsert 新切片，成功后再按 `chunk_key` 删旧切片；
  插入失败时旧数据保留，重试可收敛。
- **规格追问**：`needs_variant=false` 时不再重复问全幅/半幅；`clarify_fallback_text`
  优先返回 `clarify.question`，而不是「没锁定产品」。
- **表单 SSE**：批次 1 已修（`form_result` 显式传入后台任务），本批不重复。

**范围外**：token 级实时 delta 与中途 reset/图片引用协议（需同时改 `proto/agent.proto`、
Java 网关与 ItsMyGo 前端，另立需求；当前保留 final + 打字机以保证图文内联）；
检索缓存失效、resolver 错误分类、embedding 429 重试等留后续。

**验收**：新增 7 条回归（记账差值、终稿范围、目录上限、产品名失败、MinIO 前缀、
导入原子性、规格/兜底）；离线回归全绿。

### 2.38 结构治理（批次 3，2026-11-22）

**目标**：消除跨子智能体 import、把订单/政策业务放回 application/domain、收敛配置读取、
拆出 `main_agent.py` 的纯逻辑模块，并让 `docs/structure.md` 与现状一致。**不改行为**。

**范围**：

- **共享客户端**：`its_mygo_client` 从 order_service 上移到 `app/clients/`；
  `policy_repository` 从 policy_agent 上移到 `app/clients/`；所有引用同步更新。
- **子智能体端口**：policy-agent 新增 `domain/ports.PolicyRepositoryPort`，
  `PolicyService` 只依赖协议；order-service 新增 `domain/ports.OrderGateway` 与
  `domain/rules.py`，查询/动作业务移入 `application/order_query_service.py` /
  `order_action_service.py`，`api/*` 只保留工具签名适配。
- **画像工具归属**：`get_user_profile` 从主 agent 的 `tools/` 移入
  `product_guide/infrastructure/`，导购子智能体自包含。
- **main_agent 拆分**：`stream_consumer.py`（流→事件、终稿提取）、
  `answer_reconcile.py`（配图/商品对账）、`trace_labels.py`（执行流中文标签）从
  `main_agent.py` 拆出；`main_agent` 只保留组合根与一轮执行骨架。
- **配置收敛**：新增 `app/conf/storage_config.py`（Mongo/Redis/Neo4j）、
  `service_config.py`（内部监听地址/端口）、`policy_config.py`、`tone_faq_config.py`、
  `auth_config.py`、`guard_config.py`；MinIO/reranker/judge 的散落配置并入现有配置类。
  业务模块不再直接读环境变量（启动、CLI、自测例外）。
- **结构文档**：重写 `docs/structure.md`，分开写当前树、依赖方向、已完成治理与待办。

**范围外**：`app/core`/`app/utils` 的整体迁移；`main_agent` 的 turn runner / ContextVar /
约 800 行自测拆分；product_kb 的 ports/infrastructure；pytest 与 CI；旧 shim/脚本清理。

**验收**：旧客户端路径无引用；配置读取只剩允许的启动/CLI/自测例外；
`main_agent.py` 体量下降且回归全绿；`docs/structure.md` 与当前目录一致。

### 2.39 测试基建（批次 4，2026-11-22）

**目标**：让测试真正可被 pytest 收集、CI 可重复执行；高风险检查从生产模块迁出；
补一组真实依赖集成测试；去掉 import 阶段连 Mongo 的副作用。

**范围**：

- `pytest` 加入 dev 依赖与 `uv.lock`；CI 跑 `pytest -q`
  （D46 起不再保留 `app.core.regression` 第二套 runner）。
- `tests/` 分层：`unit/`（纯逻辑）、`regression/`（迁移的回归）、`integration/`
  （真实 Mongo/Redis/Milvus，缺服务自动 SKIP）。
- 现有 `test_event_checks.py` / `test_stream_buffer_checks.py` 改成真正的 `test_*`；
  新增路径安全、记账差值、MinIO 前缀、规格追问、目录上限、角色守卫、
  会话 user_id、导入原子性、产品名失败、终稿范围等 pytest 用例。
- 已由 pytest 覆盖的 `_check_*` 从生产模块与 regression CASES 中删除；
  仍保留依赖较重/项目级接线的检查。
- 真实依赖集成：Mongo 会话归属、Redis 任务状态、Milvus 临时集合的 upsert/delete。
- Mongo 历史/去重客户端改为懒加载，服务启动时显式预热，避免 import 即连库。

**范围外**：剩余历史 `_check_*` 的全量迁移；main_agent 内联自测与 turn runner 的拆分；
CI 起 Milvus 容器（Milvus 集成用例在 CI 自动 SKIP）。

**验收**：pytest 与 regression 全绿；CI 两步都通过；无依赖环境下集成用例 SKIP 而非 FAIL。

### 2.40 遗留清理（批次 5，2026-11-22）

**目标**：继续清理生产模块里的内联自测、空目录和明显的历史残留，**不改业务行为**。

**范围**：

- 把 73 个 `_check_*` 从以下模块迁到 `tests/`（pytest）并从 regression 注销：
  `main_agent`（21 + 1 个死检查）、`node_answer_output`（12）、`task_utils`（8）、
  `mongo_history_clients`（6）、`eval/judge`（5）、`knowledge_gaps`（4）、
  `order_service/api/actions`（3）、`product_kb/application/graph`（3）、
  `grpc_service`（3）、`node_item_name_confirm`（5）、`document_admin`（3）。
- 删除未注册的死检查 `_check_sub_evidence_aggregation`；
- 删除已空的 `order_service/infrastructure`、`policy_agent/infrastructure` 目录；
- 迁移后的文件明显变薄：main_agent 2114→1037 行、node_answer_output 1355→822、
  task_utils 980→576、node_item_name_confirm 1127→720、order actions 630→75。

**范围外**：`app/core`/`app/utils` 的 shared/infrastructure 拆分；product_kb 的 ports；
剩余约 51 个小型 `_check_*`（多数每模块 1–2 条）继续随触达迁移。

**验收**：pytest **125 通过**、regression **49 通过 / 0 失败**；无代码/脚本引用被删目录。

### 2.41 正确性收口（批次 6，2026-11-23）

**目标**：修掉评审列出的 10 项正确性问题，让失败语义、缓存失效、并发提交和对外字段
在真实故障下仍然成立；不新增业务能力，不改契约。

**范围**：

- **产品解析错误分类**：Milvus 不可用返回 `status=unavailable`，节点给「服务暂时不可用」
  并记 `error`，不再伪装成 `no_match`/知识缺口；编程错误继续上抛；
- **检索缓存治理**：缓存键带知识库版本与联网开关；空结果、重排降级结果不入缓存；
  导入完成与文档撤回自增 Redis 版本，BM25/产品目录缓存同步失效；
- **表单**：工具失败不消费 `form_id`，用户可重试；Redis `SET NX` 原子认领防并发双提交，
  失败释放认领；Redis 不可用时退回历史检查；
- **嵌入重试**：把 `raise_for_status()` 放进 `retry_call` 闭包，429/5xx 真正进入重试；
- **计价表**：给 `qwen3.7-text-embedding`、`qwen3.7-text-rerank`、`qwen3-vl-plus`
  加同档暂估价，不再返回 `None`；注明待核价；
- **知识缺口时间**：`first_at`/`last_at` 取最小/最大，不再被倒序运行记录弄反；
- **语义索引**：网络 IO 移出状态锁，构建单飞；失败负缓存 30s；商品目录达到 100 条上限时告警；
- **终稿接地**：用户侧事实来源拼最近 5 条用户原话，多轮复述上一轮订单号/型号不被误删；
- **下单数量**：显式 0/负数/超过 99 拒绝，不再静默改成 1；与 Java 侧 1–99 约束一致；
- **HTTP 字段对齐**：非流式 `/query` 与 `/history` 补 `products`/`forms`。

**范围外**：MinIO 匿名只读改预签名 URL、gRPC `x-user-id` 与工具票据绑定（跨仓安全项，
需与 ItsMyGo 一起改）；商品目录完整分页（Java 接口上限 100，先告警）。

**验收**：新增 10 组 pytest；全量 pytest/regression 通过；dev-infra 启动后冒烟通过。

### 2.42 全量框架化重构（D48，2026-12-05 启动）

**目标**：把主 agent 的控制面尽量交给 LangChain 1.4.4 / LangGraph 1.2 的原语，
删除自研的等价实现；框架没有、或与业务红线绑定的部分继续保留。用户已明确选择
**C 档：工具、运行时、记忆与表单确认全部框架化**，并允许调整外部契约
（需与 ItsMyGo 同版本发布）。

**范围**：

- **工具**：19 个工具改 `@tool` + `args_schema`；工具名、参数名、docstring 语义保持不变，
  避免牵动提示词、`TRACE_TOOL_LABELS`、表单回传与 A/B 能力映射；
- **上下文**：本轮输入/开关改 `create_agent(context_schema=TurnContext)` +
  工具参数 `runtime: ToolRuntime`；票据 / userId 仍走独立 ContextVar，**不进模型可见参数**；
- **产物**：商品卡、配图、子图结局改工具 artifact + 图 state；不再用 ContextVar 收集器；
- **流消费**：`agent.astream` + `wrap_tool_call` 自定义事件替代自写 `stream_consumer`；
  Trace 仍只暴露中文标签，不暴露工具名/参数/原文；
- **记忆**：`checkpointer`（`thread_id=session_id`）+ `SummarizationMiddleware` 承担模型上下文；
  `chat_message` 保留为持久展示/审计投影（checkpoint TTL 只有 7 天，不能代替历史存储）；
- **表单**：工具内 `interrupt()` + `Command(resume=...)` 替代 `form_result` 分支与 Redis 状态认领
  （保留 300 秒防并发处理锁）；
  **写操作的确认卡片仍由 Java 承担**（资损红线），HITL 只用于字段收集；
- **接地 / 对账 / usage**：位置迁到 `after_agent` / callback，判据与 sink 逻辑保留；
- **保留自研**：入口护栏与敏感主题短路、暂停 / 墙钟 / token 预算、`ToolError` 失败语义、
  票据身份链、Trace 脱敏、D43 的失败/缓存语义、检索图内部实现。

**契约变更（2026-12-05 Phase 5 定稿：外部不变）**：

- 表单恢复复用现有 `ConverseRequest.form_result` + `FinalEvent.forms`；
  **不新增** `interrupt` 事件、`/query/resume` 或 `Resume` RPC —— 内部走
  `Command(resume=...)`，Java 侧无需改代码；
- `proto/agent.proto` 只更新注释，字段与 RPC 不变；
- `chat_message` / `query_runs`：只加不删（新增 `query_runs.interrupted`），读侧按空值兼容；
- `run_main_agent` 的 12 键返回保持不变；resume 仍走 `form_result` 参数。

**进度（2026-12-05）**：Phase 1–6 已落地（工具 / 上下文 / custom stream /
checkpointer + 摘要 / 表单 interrupt-resume / 接地迁 `after_agent`），外部契约保持不变；
Phase 7（全量验证与评测）待做。

**验收**：

- 每个 Phase 独立提交、可回滚；Phase 1–6 外部契约不变；
- 每阶段 pytest 全量 + regression 全绿；守卫、compileall、diff-check 通过；
- 评测 `full × 3` 通过率不低于基线 5%，记录 Recall/MRR/groundedness/成本；
- 联合栈端到端：普通问答、工具调用、商品卡、表单 interrupt/resume、暂停、删会话、重启恢复；
- 文档同步 requirements / architecture / implementation / structure / HANDOFF / README。

**明确不做**：

- 不把票据 / userId 放进模型可见参数，不让模型直接执行写操作；
- 不对写操作启用自动重试；不把可预期业务失败改成抛异常；
- 不删除 Trace 脱敏，不把工具名/参数/返回原文暴露给前端；
- 不为框架化改动检索图的 gold / Recall 口径。

**风险**：checkpointer 在关键路径上写 Mongo（故障时降级内存 saver，resume 不可用）；
Summarization 改变长会话上下文与成本；interrupt/resume 需要 Java 同版本；delta 实时化可能
造成 UI 闪烁（先默认关闭，前端验证后再开）。

### 2.43 订单进展关注与主动回访（M32，2026-12-06 定）

**背景**：主 agent 目前只在用户当轮提问时查询订单；用户催过发货 / 退款后，商家真正发货、
退款完成时，用户不回到会话就不知道进展。ItsMyGo 侧新增「订单进展主动回访」（其
requirements §2.19 / architecture D57），agent 侧需要提供两件事：**建立关注的工具**，
以及**收到订单状态事件后把回访写入会话**。

**范围**：

- **工具 `watch_order(order_no, event)`**：`event ∈ SHIPPED / REFUNDED`。工具调 Java
  `POST /internal/agent/watches`，Java 按票据用户校验订单归属、当前状态与去重后落
  `agent_actions(ORDER_WATCH)`；会话 id 取自工具票据，模型不能指定。
  这是低风险只读动作，**不需要用户二次确认**。订单意图守卫的「本轮已执行订单工具」
  集合同步加入 `watch_order`，避免用户说「发货了告诉我」时被误判为未查单。
- **自动关注**：催发货 / 催退款成功后由 Java 自动建立关注，agent **不需要**再调
  `watch_order`；只有用户明确说「发货了告诉我 / 退款到账告诉我」且本轮没有催办时，
  才调用该工具。工具返回「已关注」或事实说明，不让模型声称做了未做的事。
- **主动回访**：Java 在订单状态提交后经现有 gRPC metadata 事件 `order-watch-fired`
  调用 agent；agent **不进模型、不写用户消息、不调工具**，按 payload 中的订单快照
  （订单号、商品、状态、物流单号 / 退款金额）用固定买小购话术写一条 assistant 历史。
  事实只来自 payload，不承诺时效 / 补偿，不猜测商家行为。写入以 `watchActionNo` 幂等：
  同一关注重复收到事件时只保留一条消息（先查后写 / 命中则跳过），避免 Java 重试导致重复。
- **不轮询**：agent 不自己定时查订单，也不维护关注状态；关注的生命周期、过期、去重、
  删除会话取消都在 Java 侧。
- **失败语义**：工具调用失败返回可读字符串（订单不存在 / 已发货 / 状态不允许 / 服务
  暂不可用），模型据此如实回复；内部事件写入失败由 Java 侧重试 / 失效，不在 agent 内重试。

**自主性边界**：本期不是让模型无约束地计划 / 执行，而是把「追踪订单」从提示词里的固定
步骤改成事件订阅——模型决定是否催办 / 是否关注，Java 决定订单状态事实、是否放行与何时
回访。后续要扩展更通用的计划 / 反思，仍复用工具白名单、票据与写操作确认边界。

**验收标准**：

1. 用户说「发货了告诉我」且未催办 → 模型调 `watch_order`，Java 建立一条待触发关注，
   工具返回「已关注」类文案；模型不声称已经发货或已经退款。
2. 订单已发货 / 已退款 / 已取消 / 状态不允许 → 工具返回事实说明，不建立关注；
   模型不编造关注成功。
3. Java 触发 `order-watch-fired` → `chat_message` 新增一条 assistant 消息，含订单号、
   商品与状态；不新增 user 消息，不产生模型调用与工具调用。
4. 同一事件重复触发 → Java 侧只投递一次；agent 侧即使收到重复事件，也按
   `watchActionNo` 幂等（已存在则跳过），不重复写消息。
5. 催办成功后模型不会重复调 `watch_order`；用户问「你会一直盯着吗」时按 7 天关注期与
   「有结果会在会话里告诉您」如实回答，不承诺无限期跟踪。
6. 单元测试覆盖工具参数 / 失败返回、内部事件模板与不写用户消息、提示词约束；
   全量 pytest 与 regression 通过。

**范围外**：agent 自己定时轮询订单、物流轨迹逐节点推送、售后单进度关注、主动替用户催办、
让模型自由生成订单事实、新增 gRPC RPC / proto 字段。

**自评审（2026-12-06）**：

- 复用现有通道：写操作走既有 `/internal/agent/**` 票据体系，回访走既有
  `x-agent-internal-event`，不新增 gRPC RPC、不改 proto。
- 事实边界：关注状态与订单事实都在 Java；agent 只表达用户意图（`watch_order`）和
  写模板回访，不参与状态判断，避免模型编造发货 / 退款。
- 与既有提示词约束不冲突：催办免确认、每轮查单、回访话术保持；`watch_order` 是
  在「查单 / 催办」之后的补充，不替代本轮 `query_orders`。
- 范围收敛：只做发货 / 退款完成两个状态，不做物流轨迹与售后单；多实例可靠投递由
  Java 侧扫描兜底，不在本仓库引入调度器。

## 3. 非功能需求（NFR）

### 3.1 延迟与吞吐

- **整轮墙钟预算 180s**（超预算降级收尾）；gRPC `deadline` 240s、`keepalive` 300s；
- 单实例、低并发是当前**有意前提**；对用户的限流由 Java 侧做（客服对话 10 次/分钟），
  agent 侧不单独限流；
- 性能目标而非承诺：正常问答应在数十秒内完成（含重排与可能的取图）。

### 3.2 成本

- 一次问答约 **¥0.0095**（8 次调用 ≈ 1 万 tokens），成本结构：生成 47%、重排 43%、HyDE 7%；
- 成本必须**可见且可归集**（账本 + 运行记录），单条流式调用漏记 token 视为缺陷
  （`stream_usage` 必须显式打开）；
- 已知偏差：暂停轮账面偏低（流式中途打断拿不到末帧用量）；联网搜索与 MinerU 不在 token 账本内；
  计价表是快照，需人工跟进。

### 3.3 可靠性与降级

- **异常分级**：编程错误上抛；外部故障按可重试/需人工分类降级，所有降级带 `degraded` 标记可统计；
- **重试只针对 `RETRYABLE`**（timeout / 429 退避），refusal 不盲重试，invalid tool args 绝不执行；
- **依赖不可用要降级不能拖垮业务**：Mongo 快失败（2s）+ 60s 熔断；Redis 不可用退回内存；
  Neo4j 关闭是**配置跳过**（不是降级故障）；
- **检查点**：导入图用 `MongoDBSaver`（7 天 TTL），支持**服务重启自动续跑**；
  查询侧不使用 checkpointer（状态源是会话历史）；
- 可选组件（Neo4j / 检索循环）默认关闭，且关闭后行为语义明确。

### 3.4 安全

- **三层护栏**：输入护栏（不合规不烧模型调用）、输出护栏、工具护栏（**工具护栏未做**）；
- **提示词注入**：直接注入已复测 17 条（6 条被输入护栏拦下、11 条模型全部拒绝）；
  零宽/空格拆字已加固；**间接注入（知识库/联网内容）尚未稳定验证**，不得认为已覆盖；
- 身份：内网信任 + 服务端密钥 + `X-User-Id`（Java 注入前先剥离客户端同名 metadata）
  + 每轮短期票据（Redis，10 分钟）；
- 业务红线：**LLM 不直接写业务库**、**风控不用 LLM**、**高危动作人工审批 + 全程审计**。

### 3.5 数据与隐私

- **数据最小化**：订单视图不含收货人/电话/地址；物流只给状态/ETA/快递公司/快递员；
  收货地址不进 agent 上下文（只在 Java 侧用于下单快照）；
- 会话历史、账本、运行记录是「人的痕迹」，按 `user_id` / `tenant_id` 区分；知识库全平台共享；
- 保留期：检查点 7 天 TTL、任务状态 1 天 TTL；对话正文会发给第三方模型（DashScope / DeepSeek /
  MinerU / 百炼）——**这一点必须在对外说明里讲清**；
- 密钥只存 sha256，明文只在创建时打印一次；`AGENT_GRPC_KEY` 由部署脚本生成。

### 3.6 可运维性

- **唯一启动形态是与 ItsMyGo 联合部署**（入口在 ItsMyGo 仓库，见其 `deploy.sh joint` /
  `npm run dev:joint`；本仓库不提供启动脚本），含首次初始化：
  建桶、建库建集合、写密钥；**单栈启动模式已移除**；
- 健康检查 `/health`；日志双格式（人读 + JSONL，带 `trace_id` / `node` 可归因）；
- 部署细节见 [docs/deployment.md](deployment.md)。

### 3.7 质量门禁

- **回归套件**：纯逻辑/打桩为主，依赖不可用标 `SKIP` 而非 `FAIL`（退出码仍 0），`FAIL` 才返回 1；
- **mutation check 是硬要求**：每批新用例都要把对应修复逐个破坏、验证用例能变红；
- CI 在干净环境跑离线回归（钉住「装得上、import 得了、逻辑自洽」），完整端到端在开发机跑。

### 3.8 非功能缺口（已知，明确记录）

| 缺口 | 现状 |
|---|---|
| 数据隔离 | 会话已按用户隔离；账本按 `(tenant, user)` 聚合与 A/B 验收未完成 |
| 写操作审计 | 下单/退款/催办已真实执行，但**没有 append-only 审计日志** |
| 工具护栏 | 联网搜索等工具尚无来源白名单与频率限制 |
| 间接注入 | 只有直接注入的复测结论 |
| 多 worker | SSE 队列在进程内，开多 worker 会丢事件 |

## 4. 平台对接需求与前提

> **Java 侧对应文档**：ItsMyGo 的 `docs/requirements.md` §4（平台对接需求与前提）、
> `docs/architecture.md` §9（跨仓库协作）、`docs/api.md` §19（客服智能体「买小购」接口）。
> 跨仓库引用若有变动，两边同一天改完再推送（2026-11-05 已双向同步）。

| 项 | 定论 |
|---|---|
| 拓扑 | Java **单体** + agent 服务（**单实例**）——不经网关、不上微服务 |
| 身份模型 | 内网信任 + `X-User-Id`（gRPC metadata）；Java 注入时先剥离客户端同名值 |
| 身份两维 | `tenant_id`（平台/商户，密钥换来）+ `user_id`（顾客，`X-User-Id`） |
| 缺头行为 | 本机/自测放行（固定值 `local`）；生产直接 400 |
| 知识库 | **全平台共享一份**；上传是服务端行为 |
| 要分的东西 | 只有「人」的痕迹：主 agent 会话、账本、运行记录 |
| 不做 | 不动 Milvus / Neo4j / MinIO；不给上传加 `user_id` |
| 工具回调 | agent → Java 内网 HTTP + JSON；请求体只有业务参数，**没有 userId** |
| 订单关注 | 新增 `POST /internal/agent/watches`（`{orderNo, event}`）；用户与会话取自工具票据；Java 校验归属 / 状态 / 去重并落 `ORDER_WATCH`，7 天过期 |
| 主动回访 | 内部事件 `order-watch-fired` 复用 `x-agent-internal-event`；agent 不进模型，按订单快照模板写 assistant 历史，不写用户消息 |
| 票据 | Java 每次 `Converse` 签发短期票据（Redis 10 分钟），metadata `x-agent-tool-ticket` 下发，回调时带回 `X-Agent-Ticket`；**模型不参与身份** |
| 写操作 | agent 只 `prepare`；Java 落 `PENDING_CONFIRM` 快照；用户确认后 Java 执行；确认接口只收 `actionNo` |
| 商品卡 | `FinalEvent` / `HistoryMessage` 增加 `ProductCard`；模型只选筛选参数，不写 SQL |
| Java 侧已拍板 | 顾客 ID 为 MySQL BIGINT（注入时转字符串）；单实例低并发；gRPC deadline 240s / keepalive 300s；Java 侧按用户限流 10 次/分钟；`/internal/agent/**` 不对外暴露 |

**隔离验收（A/B 两个用户交叉试探）**：① B 的 `ListSessions`/`GetHistory` 看不到 A 的会话；
② 账本按 `(tenant, user)` 聚合各自对得上；③ 管理端上传不受影响；④ 以上写成回归用例 + mutation check。
当前进度：① 已完成（两边都做归属过滤）；② 待补；④ 用例已加、mutation check 未做。

## 5. 验收标准

**一个月窗口（C 档，已超额完成）**：

1. **gRPC 服务化**——proto 定稿 + 服务端实现 + 测试客户端端到端；
2. **RAG subagent 闭环**——主 agent 派发 → 检索图作答（带配图）→ 主 agent 转述；
3. **只读「查订单」mock subagent**——两个 subagent 可由主 agent 组合调度；
4. 平台侧界面呈现**统一执行流**（本仓库不再提供页面，界面由平台侧实现）；
5. 全量回归通过，新链路按规矩补用例 + mutation check。

> 现状：1–5 全部达成，且已超出「mock」范围——2026-10-25 与 ItsMyGo 完成联合部署与真实联调，
> 订单/导购/下单/退款/催办均走真实 Java 链路。

**当前形态的验收口径**：

- 同一会话经 HTTP 与 gRPC 各跑多轮，历史一致；Stop 只作用于当前轮；
- 客服四类场景可从平台侧走通（产品问答 / 导购 / 查订单 / 动作草稿确认）；
- 回归全绿（依赖缺失时为 SKIP 而非 FAIL）；评测可跑出 Groundedness / Recall / 成本；
- **隔离验收 4 条**（见 §4）作为后续数据隔离工作的完成标志。

## 6. 范围外与按需区

**当前明确不做**：数据隔离实现、多租户、审计/审批、评估 P2 扩样、SSE 跨进程改造、限流、
微服务化、灰度发布、chargeback、端到端语音。

**按需区（将来需要时不再重新论证）**：

- **若 Java 侧改微服务**：`X-User-Id` 改网关注入（剥离同名头，规则进网关路由）；逐跳检查流式/缓冲/超时；
  服务间凭据升级（静态密钥 → mTLS/OAuth2）；限流落网关；多实例下主 agent 的流与 thread 需路由一致性（sticky）。
- **流式韧性**：应用层心跳已由 gRPC keepalive 替代；Java→浏览器的 SSE 心跳是 Java 侧事务；
  断流重连与轮询兜底的语义在 gRPC 下待定义，有真实反馈后再做。
- **SSE 那笔债**：调试用的 HTTP/SSE 路径仍在（接口保留），进程内队列单实例即可；
  生产路径走 gRPC，不受影响；本仓库已无浏览器页面消费 SSE。

## 7. 路线与里程碑（现状）

| 阶段 | 状态 |
|---|---|
| 导入链路 8 节点 · 检索链路 10 节点 | ✅ 端到端闭环 |
| 进化 M0–M5：统一询问入口 / subagent / HTTP + gRPC / 执行流界面 | ✅ 2026-10-14 |
| 电商客服能力 M6–M13：查订单物流 / AI 导购 / 下单退款草稿 / 催发货退款 | ✅ 2026-10-20 ~ 10-23 |
| 检索循环（有界自纠正，默认关闭） | ✅ 2026-10-20 |
| 企业化改造（16 项） | ✅ 8/16（Phase 1 / 2） |
| 评估路线（6 阶段） | ✅ P0 / P1 / P3 MVP，P5 部分 |
| 联合部署（唯一启动形态；2026-11-06 移除单栈与三个自用页面） | ✅ |
| 召回一致性与图片同源 | ✅ 2026-11-05 |

**排在中途的下一步**（按当前文档口径，非承诺）：

1. 评估 P2 gold 扩样、P5 对抗/shadow 模式；
2. 数据隔离收尾（账本按用户聚合、A/B 验收、mutation check）；
3. Phase 4 治理（写操作审计、工具护栏、高危审批、版本管理与灰度）；
4. 检索循环默认值定案（用 gold 用例对比 `RETRIEVAL_MAX_ROUNDS=1` vs `2`）。

## 8. 待定问题

1. **检索循环默认值**：`RETRIEVAL_MAX_ROUNDS` 默认 1（关闭）；实测建议 2，需用 gold 用例对比
   触发率/恢复率/耗时/成本后再定；
2. **多租户排期**：会话已隔离，但账本/运行记录/成本归因与完整 A/B 验收未排期；
3. **供应商与计价维护**：模型供应商价格表是快照，需人工跟；`qwen3-vl-plus` 与
   `qwen3.7-text-embedding` / `qwen3.7-text-rerank` 已按同档旧型号**暂估**，待核价；
4. **商品规模上限**：语义索引在内存（TTL 300s），商品量大后需迁 Milvus——触发条件待定；
5. **框架化后的历史保留**：checkpointer 现为 7 天 TTL + `chat_message` 持久投影（推荐）；
   是否改为延长 checkpoint TTL 并取消投影，待 Phase 4 实测存储成本后定；
6. **delta 实时化**：改 `astream` 后可做真正逐 token；是否默认开启需前端验证闪烁与回放行为；
7. **interrupt/resume 契约**：`Converse` 加字段还是新增 `Resume` RPC，需与 ItsMyGo 同版本定稿。

（原阶段的三个待定问题——Java 侧状态、主 agent tool calling 模型、proto 与订单契约——均已落地，
见 [docs/architecture.md](architecture.md) §6。）

## 9. 术语与命名约定

| 术语 | 含义 |
|---|---|
| 产品 / 商品 | **产品** = 文档描述的产品主体（`item_name`）；**商品** = 平台商品目录里的条目（ProductCard） |
| `item_name` | 产品主体标识；变量名与集合名（`ITEM_NAME_COLLECTION`）保持不变 |
| subagent | 历史术语：2026-12-05 起主 agent 不再使用 subagent，所有能力都是工具（D45）；旧文档里的四个子智能体 = product-kb / product-guide / order-service / policy-agent |
| `session_id` / `run_id` / `trace_id` | 会话 / 一轮问答 / 一次可归因调用链；`run_id` 同时是暂停令牌与检查点 thread |
| `outcome` | 一轮问答的六档结局（含 `waiting_user` 等），用于运行记录与报表 |
| M / P / E 编号 | `M0–M13` 里程碑；`P0–P5` 评估阶段；`E1–E6` 评估环节 |
| prepare / 草稿 | 业务动作的「提议」形态：**尚未执行**，需用户确认 |
