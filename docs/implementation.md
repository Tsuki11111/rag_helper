# 技术实现详解 · 买小购（一次买够平台客服智能体）

> **命名**：产品名「买小购」，隶属于「一次买够」平台的客服智能体；
> 仓库/包名仍为 `rag_helper` / `rag-helper`，代码标识符不随品牌改。

> 本文回答两个问题：**每个技术细节是怎么实现的**，以及**为什么这么做、代价是什么**。
>
> 定位（文档归并后）：`docs/requirements.md` 是**需求与范围**权威，
> `docs/architecture.md` 是**选型与总体架构**权威，`HANDOFF.md` 是**状态/坑/操作**权威，
> `evaluation-plan.md` 是评估方案，`proto/agent.proto` 是契约源码。
> **本文是「怎么实现」的权威**：机制、状态字段、数据表、命令与代价。
> 选型结论与理由的**汇总版**在 architecture §2 / §5，本文给的是**实现细节**；
> 两者冲突时以实现为准，并回头修 architecture。
> 文中历史引用「evolution-plan §X」「decisions-evolution Dn」按以下映射理解
> （§1/§2/§5/§6 → architecture；§0/§4/§7/§8 → requirements；Dn → architecture §6）；
> 这两份旧文件已删除，别再引用其路径。
>
> 代码基线：2026-11-05，`master`（`1805344`，检索缓存 / 答案锚点 / 召回图片同源之后）。
> 约定：文中路径均相对仓库根；「为什么」优先引用代码注释与既有文档，不做事后合理化。

---

## 目录

0. 系统总览
1. 技术栈与选型理由
2. 配置体系与运行时约定
3. 导入链路：从 PDF 到 Milvus + Neo4j
4. 检索链路：product-kb 子图
5. 主 agent 与多 agent 编排
6. 服务层：HTTP / SSE / gRPC
7. 状态、存储与一致性
8. 平台基础设施：记账、预算、重试、日志、护栏
9. 部署与运维
10. 测试与评估
11. 关键设计取舍汇总
12. 已知限制与后续方向
13. 文件地图与常用命令

---

## 0. 系统总览

### 0.1 这个系统是什么

两条 LangGraph 流水线 + 一层 agent 编排：

```
导入（管理端，HTTP 8001）
  PDF/MD → 解析/读图 → 图片入 MinIO → 切分 → 产品主体识别
        → 向量化 → 入 Milvus → 抽取实体关系入 Neo4j

询问（对外，HTTP 8002 / gRPC 8003）
  用户消息 → 主 agent（LangChain create_agent）
               ├─ search_product_kb（检索图：确认 → 五路召回 → RRF → 重排 → 判定 → 作答）
               └─ 订单 / 导购 / 政策 / 表单 / 报告 / 话术（工具）
```

主 agent 是**唯一对用户说话的「嘴」**；工具只干活、只回结果。这是 RAG 无状态化的根据，
也是「两张嘴打架」红线的落地（见 [docs/architecture.md](architecture.md) §1 / §6 D3）。

### 0.2 为什么是「两条图 + 一层 agent」

- 导入和查询的**生命周期完全不同**：导入要跑几分钟、可续跑、失败重试成本高；
  查询要求秒级响应、可暂停、有整轮预算。硬塞进一张图会让预算、检查点、重试策略互相污染。
- 查询链路原本就是一张成熟的 DAG（五路召回 + 融合 + 重排），包成 `search_product_kb` 工具，
  可以**不重写检索资产**就接入 agent 编排。
- 主 agent 只用 `create_agent` 负责「调工具、转述、澄清」，不直接碰 Milvus/Neo4j；
  检索细节留在检索图里，边界清晰。

### 0.3 部署形态

全本地 Docker，单实例：

| 服务 | 端口 | 说明 |
|---|---|---|
| 导入服务 | 8001 | FastAPI，管理端 HTTP（由 Java 代理；**无页面**） |
| 问答服务 | 8002 | FastAPI + SSE，管理端评测接口与会话调试接口（由 Java 代理；**无页面**） |
| gRPC 服务 | 8003 | 给一次买够平台（Java 侧 ItsMyGo）的接口 |
| Attu | 8000 | Milvus 管理界面（占用了 8000） |
| MinIO | 9000/9001 | 对象存储 + 控制台 |
| Milvus | 19530/9091 | 向量库 + 健康端点 |
| Mongo | 27017 | 会话/账本/运行记录/检查点 |
| Neo4j | 7474/7687 | 知识图谱（**可选，默认关闭** `NEO4J_ENABLED=false`） |
| Redis | 6379 | 任务进度/暂停标志 |

> 上表是**传统 venv + 手工容器**方式的端口。`docker-compose.yml` 全栈为避免与
> ItsMyGo 冲突，宿主机端口改为 8001–8003、9002/9003、27018、6380、19530，
> 容器名与网络见 §9.1.1。

---

## 1. 技术栈与选型理由

| 层 | 选型 | 为什么 |
|---|---|---|
| 语言/包管理 | Python 3.12 + uv | 项目依赖重（LangChain/LangGraph/Milvus SDK），uv 的锁与安装速度明显好于 pip；`.venv` 是硬约定 |
| 图编排 | **LangGraph 1.x** | 显式状态图、条件边、检查点、子图流式事件；五路并发与「中断/续跑」都用得上 |
| 主 agent | **LangChain `create_agent`** | 提供 model↔tools 循环与流式，底层编译成 LangGraph；deadline / stop / usage / 表单 / 票据留在业务层，不用自写 agent loop |
| LLM 客户端 | **langchain-openai** | 百炼与 DeepSeek 都提供 OpenAI 兼容端点，一套 `ChatOpenAI` 通吃 |
| 主 agent 模型 | **DeepSeek 官方 API**（`deepseek-flash`） | 派发可靠性：qwen-plus 同一提示词下实测 4/6 会跳过检索；DeepSeek 7/7 全派发（HANDOFF §3.44） |
| 检索链路模型 | 通义千问 `qwen-plus` | 生成/改写/HyDE/产品名提取都在百炼；成本与质量平衡 |
| 嵌入 | DashScope `qwen3.7-text-embedding` | 1536 维 dense + sparse；切片集合混合检索，其他集合只用 dense |
| 重排 | DashScope `qwen3.7-text-rerank` | 原生端点（非 OpenAI 兼容），对候选做交叉编码打分 |
| 向量库 | **Milvus 2.5** standalone | HNSW + COSINE；schema 简单、本地 Docker 易起；`auto_id` 适合切片 |
| 对象存储 | MinIO | PDF 原文与图片；S3 兼容，Milvus 的 binlog 也用它 |
| 会话/账本/运行记录/检查点 | **MongoDB** | 文档型 schema 适合消息、账目、运行记录；官方 `MongoDBSaver` 直接做检查点 |
| 知识图谱 | Neo4j 5.26 Community（**可选，默认 `NEO4J_ENABLED=false`**） | 实体/关系多跳召回；只存 chunk_id 与关系，不存正文 |
| 任务状态 | **Redis 7** | 进度/结果/停止标记跨进程可读；不可用时降级进程内存（见 README 技术栈表） |
| PDF 解析 | MinerU 云端 API | 免本地重依赖；VLM 解析版面/表格/图片，产出 Markdown |
| 联网搜索 | 百炼 MCP `EnhancedSearch` | 五路召回之一；`mcp<2` 是硬约束（协议版本） |
| 对外接入 | **gRPC**（Java 平台）+ 管理端 HTTP（导入/评测，Java 代理） | gRPC 契约稳定、支持流式；管理端沿用 HTTP + 访问密钥 |
| Web | FastAPI（**只提供 HTTP API，无前端页面**） | 页面已于 2026-11-06 移除，界面全在平台侧 |
| 图谱可视化 | ECharts 5.4.3（CDN） | 导入页展示文档图谱；三源回退 + 文本降级 |

**没有引入的东西（同样是取舍）**：

- **没有前端页面/框架**：三个自用页面（聊天 / 导入 / 评测台）已于 2026-11-06 删除，
  界面全部由平台侧实现；本仓库只提供 gRPC 与管理端 HTTP 接口。
- **没有消息队列**：导入用 FastAPI `BackgroundTasks`，查询用后台线程；单实例自用，不值得上 Celery/RabbitMQ。
- **没有评估框架**（Langfuse/LangSmith/Ragas）：当前用自建回归 + gold 集 + Mongo 运行记录；
  详见 §10.4。
- **没有向量数据库之外的检索框架**：RRF/重排/HyDE 都是手写，便于按节点调试与记账。
- **没有存储级多租户隔离**：鉴权已到「认证 + 角色 + HTTP 会话 user_id 归属」，
  但 Milvus / Neo4j / MinIO 仍未按租户隔离；那一层排在一个月后（evolution-plan §6/§7）。

---

## 2. 配置体系与运行时约定

### 2.1 配置分层

所有运行时可调参数集中在 `app/conf/`：

| 模块 | 负责 | 典型变量 |
|---|---|---|
| `lm_config.py` | 百炼 qwen / 视觉模型；主 agent 的 DeepSeek 端点与密钥 | `OPENAI_API_KEY`、`LLM_DEFAULT_MODEL`、`DEEPSEEK_API_KEY`、`MAIN_AGENT_MODEL` |
| `embedding_config.py` | DashScope 嵌入 | `EMBEDDING_MODEL`、`EMBEDDING_DIM`、`EMBEDDING_BATCH_SIZE` |
| `reranker_config.py` | DashScope 原生重排 | `RERANK_MODEL`、`RERANK_API_KEY`（可复用百炼 key） |
| `milvus_config.py` | Milvus URL/库/集合 | `MILVUS_URL`、`MILVUS_DB_NAME`、`CHUNKS_COLLECTION`、`ITEM_NAME_COLLECTION` |
| `budget_config.py` | 客户端超时、整轮预算、重试参数 | `LLM_TIMEOUT_SEC`、`QUERY_WALL_CLOCK_BUDGET_SEC`、`RETRY_MAX_ATTEMPTS` |
| `pipeline_config.py` | 检索/重排/切片/识别的调参 | `DENSE_TOP_K`、`BM25_*`、`RRF_K`、`RERANK_GAP_RATIO`、`RETRIEVAL_MAX_ROUNDS` |
| `pricing_config.py` | 价格表（元/百万 token） | 模型名 → 单价；DeepSeek 峰谷 × 缓存命中四档 |
| `minio/mineru/bailian_mcp_config.py` | 对象存储、MinerU、MCP | `MINIO_*`、`MINERU_*`、`MCP_DASHSCOPE_BASE_URL` |
| `storage_config.py` | Mongo / Redis / Neo4j 连接 | `MONGO_URL`、`REDIS_URL`、`NEO4J_*` |
| `service_config.py` | 进程内部监听地址/端口 | `SERVICE_HOST`、`GRPC_HOST`、`SERVICE_*_PORT` |
| `product_guide_config.py` | 导购条数 / 语义索引 | `PRODUCT_GUIDE_*`、`PRODUCT_SEMANTIC_*` |
| `order_service_config.py` | 订单目录分页上限 | `ORDER_CATALOG_PAGE_LIMIT` |
| `policy_config.py` / `tone_faq_config.py` | 政策库 / 话术库集合与 Top-K | `PLATFORM_POLICY_COLLECTION`、`TONE_FAQ_*` |
| `auth_config.py` / `guard_config.py` | Cookie 安全、提问长度上限 | `COOKIE_SECURE`、`MAX_QUESTION_CHARS` |
| `grounding_config.py` / `judge_config.py` | 终稿接地 / judge 模型与开关 | `GROUNDING_*`、`JUDGE_*` |

### 2.2 约定

1. **默认值与旧硬编码一致**：`pipeline_config` 的每个默认值都对应改造前的硬编码，
   不配 `.env` 时行为不变。这是「配置只覆盖、不改变默认语义」的原则。
2. **坏值回退**：`_num` / `_int` / `_bool` 对空值、非数字、非法布尔一律退回默认，
   不让一个笔误把整条管道搞挂；`_int` 下限为 1。
3. **密钥分域**：主 agent 走 `DEEPSEEK_API_KEY`（与百炼 `OPENAI_API_KEY` 是两把钥匙）；
   嵌入/重排未单独配 key 时复用百炼 key，避免多一套密钥管理。
4. **`.env.example` 与 HANDOFF §8.3 同步**：模板是机械生成的，细节以 §8.3 为准。
5. **`PROJECT_ROOT` 解析**：优先 `.env` 所在目录，其次 `pyproject.toml` 上溯；
   CI 干净环境靠它，不依赖当前工作目录。

### 2.3 关键参数（查询侧）

| 参数 | 默认 | 作用 |
|---|---|---|
| `DENSE_TOP_K` / `HYDE_TOP_K` / `SEARCH_EF` | 10 / 10 / 64 | 向量路召回数 / HyDE 路召回数（两路分开调）/ HNSW ef |
| `BM25_TOP_K` / `BM25_K1` / `BM25_B` | 10 / 1.5 / 0.75 | BM25 召回数 / 词频饱和 / 长度归一 |
| `RRF_WEIGHT_BM25` | 0.2 | BM25 在 RRF 中的权重（低于向量/HyDE；产品识别已拆到 resolver） |
| `KG_TOP_K` | 10 | 图谱路返回切片数 |
| `RRF_K` / `RRF_MAX_RESULTS` | 60 / 20 | RRF 平滑常数 / 融合后上限 |
| `RERANK_MAX_TOPK` / `RERANK_MIN_TOPK` / `RERANK_GAP_RATIO` | 10 / 3 / 0.25 | 重排上限 / 断崖硬地板 / 相对跌幅阈值（2026-11-17 曾收到 5，当天又改回 10：收窄会让 gold 落在第 6–10 位的题直接丢） |
| `WEB_MAX_SLOTS` | 2 | 联网结果最多补几条 |
| `MAX_CONTEXT_CHARS_PER_DOC` | 2048 | 单个切片拼进上下文的上限（实测 893 条中 50 条超过 1200） |
| `RETRIEVAL_MAX_ROUNDS` | 1 | 检索循环总轮次；`<=1` 即关闭。2026-11-17 曾默认开 2 轮，当日实测无收益后回退（HANDOFF §3.102） |
| `RETRIEVAL_JUDGE_ALWAYS` | false | 是否每轮都调用充分性判定。默认关；打开循环（=2）时建议同时置 true，否则只看结构红灯会漏掉「证据像但不覆盖」 |
| `RETRIEVAL_RETRY_MIN_REMAINING_SEC` | 45 | 剩余预算不足则不重试 |
| `RETRIEVAL_RETRY_SKIP_HYDE` | false | 重试轮是否跳过 HyDE |

导入侧参数见 §3.3–§3.8。

---

## 3. 导入链路：从 PDF 到 Milvus + Neo4j

### 3.1 图的拓扑

```
node_entry
  ├─ PDF → node_pdf_to_md ─┐
  ├─ MD  ──────────────────┴→ node_md_img → node_document_split
  └─ 其他 → END
       → node_item_name_recognition → node_dashscope_embedding
       → node_import_milvus → node_import_kg → END
```

实现见 [app/importing/graph.py](../app/importing/graph.py)。

#### 3.1.1 节点职责速查

| 节点 | 输入 | 输出 | 关键动作 |
|---|---|---|---|
| `node_entry` | 上传文件路径 | `is_pdf_read_enabled` / `is_md_read_enabled` / `md_path` | 判断文件类型；MD 直接进图 |
| `node_pdf_to_md` | PDF | `md_content` / `md_path` | MinerU 批量解析、下载解压、选 Markdown |
| `node_md_img` | Markdown | `_new.md`（MinIO URL） | 图片上传 + 视觉描述 + 引用替换 |
| `node_document_split` | Markdown | `chunks` / `split_path` | 标题切分 + 递归二次切 + 短段合并 |
| `node_item_name_recognition` | `chunks` | `item_name` / `item_name_embedding` | LLM 识别 + 写 `kb_item_names` |
| `node_dashscope_embedding` | `chunks` | `chunks`（附 dense/sparse 向量） | 16 条/批生成 dense + sparse 向量 |
| `node_import_milvus` | `chunks` | `kb_chunks` + `chunk_id` 回填 | 先收集旧 `chunk_key`，按主键 upsert 新切片，成功后再删陈旧 key（不再先删后插） |
| `node_import_kg` | `chunks` + `chunk_id` | Neo4j 图 | 实体/关系抽取 + `MERGE` |

两个容易问「为什么」的顺序：

- **PDF 也要经过 `node_md_img`**：MinerU 产出的 Markdown 里是本地相对路径
  `![](images/xxx.jpg)`。如果直接切分入库，检索到的图片地址是本地文件路径，前端打不开。
  必须先由 `node_md_img` 上传 MinIO、替换成公网 URL，并用视觉模型生成 alt 描述。
- **`node_import_kg` 必须排在 `node_import_milvus` 之后**：图谱的 `APPEARS_IN` 边指向
  `Chunk` 节点，`Chunk` 仍用兼容字段 `chunk_id` —— 这个 id 只有 `node_import_milvus`
  生成并回填后才知道。反过来的话图谱里全是无主边。`kb_chunks` 的真正主键是
  `chunk_key`，`chunk_id` 只为旧接口/图谱兼容保留。

### 3.2 状态

`ImportGraphState`（[state.py](../app/importing/state.py)）分四组：

| 组 | 字段 | 说明 |
|---|---|---|
| 路由标记 | `is_pdf_read_enabled` / `is_md_read_enabled` | 入口根据文件类型置位 |
| 路径 | `local_dir` / `local_file_path` / `pdf_path` / `md_path` / `split_path` | 中间产物路径 |
| 内容 | `md_content` / `chunks` / `item_name` / `item_name_embedding` | 解析与识别产物 |
| 续跑 | `file_hash` / `tenant_id` | 服务重启续跑时收尾用；**必须在 TypedDict 声明**，否则 LangGraph 静默丢弃（HANDOFF §4.4） |

`chunks` 的形状见 `app/importing/state.py` 的 `Chunk`（`total=False`，按切分 /
产品名 / 向量 / 稳定键 / 政策五组声明）。这是**节点之间的字段全集**，不等于
Milvus payload：`kb_chunks` 只写 12 个字段，`part` 落库时映射为 `section_index`，
`heading_path` / `embedding_text` 与政策字段不入库。后续向量化与图谱导入都消费它。

### 3.3 PDF 解析（MinerU）

`node_pdf_to_md` 调 MinerU 云端：

1. `POST /file-urls/batch` 拿预签名上传 URL（`model_version=vlm`）；
2. `PUT` 文件时 `trust_env=False`，防止本机代理把请求拦掉；
3. 轮询 `GET extract-results/batch/{id}`，间隔 3 秒、总超时 600 秒；
   5xx 继续等，业务 code 非 0 / 非 200 / 超时则抛错；
4. 下载 zip、清空旧输出目录、解压，取 `<pdf名>.md` / `full.md` / 第一个 md；
5. 读入 `md_content`，把 `md_path` 指向 Markdown。

**为什么用云端 VLM**：本地部署 PDF 版面解析 + OCR 依赖重（模型、CUDA、镜像都大），
MinerU 的 VLM 解析质量对说明书类文档足够，代价是外部依赖与 600 秒上限。
**没有本地兜底**：MinerU 挂了就是整单失败；这是已知限制（§12）。

MD 输入路径：`node_entry` 直接置 `md_path`；`node_md_img` 若发现 `md_content` 为空，
再读一次文件。这样 MD 与 PDF 共用后续所有节点。

### 3.4 图片处理（MinIO + 视觉模型）

`node_md_img`：

1. 扫描 Markdown 同级的 `images/` 目录；按文件名（含 URL 编码）定位正文引用；
2. 对每张图取**前后各 100 字上下文**，连同 base64 图片、`image_summary.prompt` 一起
   交给视觉模型（`lm_config.lv_model`），生成 alt 描述；
3. `_sanitize_alt_text` 清掉描述里的嵌套 Markdown，防止 alt 里再出现图片语法；
4. **先清空 MinIO 的 `upload-images/<文档名>/` 前缀**，再逐图上传，避免重导入残留旧图；
   前缀必须带尾斜杠（`HAK180/` 不能匹配 `HAK180 说明书/`）；历史对象名可能带/不带
   前导斜杠，列/删时两种写法都查；
5. 把 `![描述](URL)` 写回 Markdown，输出 `_new.md`。URL 统一由
   `minio_config.public_image_url()` 拼接：
   - `MINIO_PUBLIC_ENDPOINT` 是绝对地址（`http://host:9002`）→ 生成完整 URL；
   - 是相对前缀（`/rag-images` 或 `/`）→ 生成同源路径，由前端 Nginx 反代到 MinIO；
   - **不要在导入节点里手写 `http://{endpoint}/...`**：地址随部署变化，
     统一入口方便以后切换；
   - 输出给前端时 `normalize_image_url()` 还会把历史数据里固化的旧主机名
     改写为当前配置（见 HANDOFF §4.24）。

失败语义：

- 没有 `images/` 目录 → 跳过；
- 单图上传失败 → `degrade` 跳过这一张，其余继续；
- 视觉模型调用失败 → 抛出，整单失败（图片描述是检索质量的一部分，静默降级会留下无法解释的坏切片）。
- **图片角色过滤（根因修复）**：
  - **尺寸 + 体积双条件**：`image_filter_utils.is_tiny_image` 直接读 JPEG/PNG/GIF/BMP
    像素尺寸与文件体积，**最长边 ≤ 120px 且文件 ≤ 8KB** 视为装饰图 / 步骤徽标 /
    小图标，**不调视觉模型、不上传、从 Markdown 删除引用**。
    HAK 180 实测：步骤徽标 46~62px / 1.3~1.7KB、小图标 87~93px / 1.5~1.7KB、
    真实插图 273~1453px / 10~170KB。双条件是为了避免误删「小但信息量大」的线框图
    （例如 100×100 但体积 20KB 的图）。
  - **语义兜底**：视觉描述命中 `is_meaningless_step_marker`（蓝色圆形/背景 +
    数字/编号 + 步骤/序号/章节）时同样删除，用于尺寸异常的大图。
  - 规则宁漏勿错：电源图标、操作面板示意图、部件分解图不会命中。

### 3.5 切分

`node_document_split` 当前只实现 **normal** 一种：

- 按 ATX 标题（`#`~`######`）切段，跳过代码块内的 `#`；
- **维护标题层级栈**，给每个 section 附带临时字段 `heading_path`（如
  `# 手册 > ## 3 安装 > ### 3.1 全幅`）；`parent_title` 仍是章节分组键，不改成父标题；
- **第一个标题之前的前言单独成段**：历史上这里丢过 79% 的正文（HANDOFF §3.19），
  现在显式保留；
- 段长 > `SPLIT_MAX_CONTENT_LENGTH`（默认 2000）时，用
  `RecursiveCharacterTextSplitter` 二次切，`overlap=100`；
- 段长 < `SPLIT_MIN_CONTENT_LENGTH`（默认 500）且同一 `parent_title` 的短段并入前段，
  但合并后不得超过 2000（防止 embedding 的 2048 token 截断）；
- 备份文档目录的 `chunks.json`，方便排查。

**为什么标题切分**：说明书天然按章节组织，标题边界比固定窗口更贴近语义；
代价是依赖 Markdown 结构，MinerU 解析质量差时切分会退化。

**四个切分开关是死配置**：`state.py` 里有
`is_normal_split_enabled` / `is_silicon_flow_api_enabled` / `is_advanced_split_enabled` /
`is_vllm_enabled`，但 `node_document_split` 完全不读它们，仓库其他位置也没有读取。
它们是从教程/早期设计留下的预留位，**不要以为改开关会切到另一种策略**（§12 已知限制）。

### 3.6 产品主体识别（item_name）

`node_item_name_recognition`：

- 取前 5 个切片、每片截 800 字、总上下文上限 2500 字；
- prompt 带上 `file_title`，要求输出「品牌 + 型号 + 名称」（如
  `Brother HAK 180 烫金机`），不要求 JSON；
- 输出命中「空字符串 / 无 / 未知 / unknown…」或调用异常 → **用 `file_title` 兜底**；
- 回填到 `chunks[].item_name`（已有值不覆盖），再生成 `item_name_embedding`；
- 写 `kb_item_names`：先按 `file_title` 删掉 item_name 不同的旧行，再按主键 upsert，
  最后回查确认。

**双层幂等**：

- 主键 `item_name` 防止同一产品重复插入；
- 按 `file_title` 清旧，防止 LLM 两次识别出不同名字，导致一篇文档在 `kb_item_names`
  里留下多行（这会让按产品过滤时串到别的文档）。

**同名产品「先来先占」（2026-11-07，HANDOFF §4.26）**：写 `kb_item_names` 前先查该
`item_name` 是否已有行、且归属别的 `file_title`；若那份文档**还有切片**（在 `kb_chunks`
里查得到），就**保留先来映射、不 upsert** —— 本次文档的切片仍按 `item_name` 可检索，
只是产品名目录里的「选了用哪份手册」仍指向先来文档。只有先来文档已删（孤儿行）才允许接管。
判据抽成纯函数 `decide_item_name_write()`，回归用例守着。

### 3.7 向量化与入 Milvus

嵌入文本的模板是：

```
产品：{item_name}，介绍：{content}
```

**为什么把产品名前置**：BERT 类嵌入模型对前 128 token 的注意力更强，产品名放在前面
能让「同一产品的切片」在向量空间更靠近；这也是查询侧按 `item_name` 过滤能生效的前提。

`embedding_utils.generate_embeddings`：

- 16 条/批，单条截 2048 字；
- 按接口返回的 `text_index` 排序，保证与输入顺序一致；
- 每批独立重试；原生 DashScope 接口同时返回 dense（1536 维）与 sparse，sparse 的 `{index,token,value}` 在客户端转成 `{token_id: weight}` 再写 Milvus；
- 默认 `output_type="dense"` 保持旧调用不变；只有导入和正文检索显式请求 `dense&sparse`。

`create_collections.py` 建两张表：

| 集合 | 主键 | 字段 | 索引 |
|---|---|---|---|
| `kb_chunks` | `chunk_key` VARCHAR(64)（`auto_id=False`，无 dynamic field） | `chunk_id` / `file_title`(256) / `title`(256) / `parent_title`(256) / `section_path`(512) / `section_index` / `chunk_index` / `content`(8192) / `item_name`(256) / `dense_vector` / `sparse_vector` | dense HNSW/COSINE；sparse `SPARSE_INVERTED_INDEX`/IP |
| `kb_item_names` | `item_name` VARCHAR(512) | `item_name` / `file_title` / `dense_vector` | HNSW，COSINE；有意保持 dense-only |

`kb_chunks` 的稳定身份由 [chunk_identity.py](../app/utils/chunk_identity.py) 生成
（2026-11-17 精简：只产出下面 5 个字段，中间量不落盘）：

- `doc_id = sha1(file_title)[:16]`；`section_id = sha1(doc_id|parent_title|part)[:16]`；
  `section_path` 优先用切分阶段的真实 `heading_path`，没有时回退
  `parent_title`（有 `title` 时再拼一层）；`heading_path` 不参与 `chunk_key`。
- `chunk_key = sha1(doc_id|section_id|章节内 ordinal)[:32]`，**不含正文**：正文修订时
  `chunk_key` 不变；新增/删除切片才改变章节内 ordinal。
- `section_index = part`（同名标题的第几段），`chunk_index = 章节内 ordinal`
  （证据扩展的排序依据，不再拿 `chunk_id` 数值当顺序）。
- `chunk_id` 优先复用旧值，新文档用 `int(chunk_key[:15], 16)` 生成；保留它是为了
  图谱边和旧接口不立即断链。
- schema 只留被读的 12 个字段（见 requirements 2.24 / architecture D25）；`doc_id`、
  `section_id`、`content_hash`、`doc_version`、`product_id`、`merchant_id`、`page_no`、
  `part`、`source_type`、`is_active`、`embedding_model`、`metadata` 已删除。

**集合归一**：2026-11-17 迁移期曾并存「旧 `kb_chunks`（auto_id）+ `kb_chunks_v2`（精简 schema）」，
schema 精简完成后用 `scripts/consolidate_chunks_collection.py` 归一到单一名字 `kb_chunks`：
校验两集合 893 行且 `chunk_id` 完全一致 → drop 旧集合 → 按精简 schema 重建同名集合 →
从 v2 分批拷回 12 个字段（复用向量，不重新 embedding）→ 校验 → drop v2。
Milvus 不支持 rename，所以顺序不能改；脚本带 `--dry-run`，可直接再跑一次复核状态。
`scripts/migrate_chunks_v2.py` 已完成使命并删除（旧集合不存在后，它只会把 v2 名字重新造出来）。

**混合检索**：`node_search_embedding` / `node_search_embedding_hyde` 一次拿到查询的 dense + sparse，走 `hybrid_search`：dense 用 `COSINE`、sparse 用 `IP`，`RRFRanker(60)` 融合；两边都带同一个 `item_name` 过滤表达式，因为 `hybrid_search` 没有全局 `filter` 参数。sparse 为空、hybrid 抛错或结果为空时回退 `dense_search`，保证稀疏索引没建好也不阻断问答。

`node_import_milvus` 的入库流程：

1. 校验字段与向量维度；
2. 由 `build_chunk_fields` 为每条切片生成稳定身份与结构字段（`chunk_key/doc_id/section_id/...`），
   按 `(file_title, parent_title, part)` 计数章节内 ordinal；
3. 只保留 12 个白名单字段（防止把内部字段写进库）；
4. **先查旧 `chunk_key`**（按 `file_title`，只查询不删除）；
5. 200 条/批 **`upsert`**（`chunk_key` 是主键，正文修订覆盖同 key）；
6. 新数据全部写成功后，按主键删除本次不再存在的陈旧 key；
7. `flush` + `load`；
8. 不再依赖 Milvus 自增，直接把生成的 `chunk_id` 回填成字符串，写回 `chunks`；
   数量不符则部分回填并告警（后续图谱会缺边，但不至于整单失败）。

**为什么先 upsert 后删**：旧实现先按 `file_title` 删除再插入；插入中途失败时旧切片
已经没了，文档会从知识库消失。现在插入失败时旧数据仍在，重试可收敛；成功后才删
stale key，删除失败则整单失败，重试同样可收敛。

**幂等清理按 `file_title`，绝不按 `item_name`**：

- `item_name` 是 LLM 输出，会抖动；
- 不同文档可能描述同一产品，按 `item_name` 删会连带删掉别的文档的切片；
- `file_title` 才是文档身份。

这条是项目的硬约束，见 [CLAUDE.md](../CLAUDE.md) 与 HANDOFF §4.1。

### 3.8 知识图谱导入

**总开关**：`NEO4J_ENABLED=false`（默认）时 `node_import_kg` 直接跳过，不建连、
不算 degraded；只有设成 true 才走下面的抽取与写入。

`node_import_kg`：

1. `is_neo4j_available()` 不可用 → `degrade_dependency` 整段跳过（图谱只是五路之一，
   缺了不影响其他三路）；
2. 建唯一约束（`Chunk.chunk_id`、`Entity(name, file_title)`）；
3. 取有 `chunk_id` 的切片，5 片/批、单片截 800 字；
4. LLM 输出 JSON `{entities, relations}`，实体类型白名单 5 种、关系类型白名单 7 种；
5. 单批失败只丢该批；按 `chunk_index` 对齐；
6. 关系端点未登记实体 → 补成「其他」，否则 Cypher 写边时会静默丢；
7. `write_doc_graph` 单事务：先按 `file_title` 删旧的关系与节点，再 `MERGE`
   `Chunk`、`Entity`、`APPEARS_IN`、`REL`，最后回读对账。

模型：

```
(:Chunk {chunk_id, title, file_title})
(:Entity {name, file_title, type})
(:Entity)-[:APPEARS_IN]->(:Chunk)
(:Entity)-[:REL {type}]->(:Entity)
```

Neo4j **不存正文**；查询时拿 `chunk_id` 回 Milvus 取 `content`。
旧集合是 `auto_id`，重导入会生成全新 `chunk_id`；现在的 `kb_chunks` 由 `chunk_key` 派生，
同一文档同一章节内序号可复用。2026-11-17 归一后的 893 条切片保留了旧 `chunk_id` 数值，
所以现有图谱边仍然对得上；但只要重导某本手册，该文档的 `chunk_id` 就会换派生号，
需要同步重建它的图谱边。

### 3.9 去重、检查点、续跑

**文件去重**（`mongo_dedup_clients.py`）：

- 上传时流式计算 SHA-256（1 MB/块），写 `imported_documents`，哈希唯一索引；
- 只拦 `processing` / `completed`；`failed` 允许重传；`force=true` 绕过；
- 先写 `processing` 再排任务，第二个并发上传会被唯一索引挡住。

**检查点**（`mongo_checkpoint_clients.py`）：

- `MongoDBSaver`，TTL 7 天；
- Mongo 不可用 → `InMemorySaver` + 60 秒熔断；恢复后惰性重编译；
- 导入 thread_id = `import_<task_id>`，前缀刻意与查询侧（纯 hex `run_id`）区分。

**重启续跑**：

- 服务启动时扫 `checkpoints` 里以 `import_` 开头且 `get_state().next` 非空的线程；
- 清掉幽灵 `running`、保留 `done`；
- 以 `stream(None)` 从断点续跑；
- 失败线程调用 `_abandon_import_thread` 删除，避免重启后反复重试、重烧 MinerU 配额。

**已知代价**：检查点只在节点完成时写，所以续跑会重跑「被杀那一刻正在跑」的节点；
杀在 MinerU 阶段就会重烧一次解析配额（HANDOFF §8.11）。

### 3.10 导入 API 与进度

`app/importing/api.py`（写接口要求 admin，读接口走 `current_tenant`）：

| 路由 | 作用 |
|---|---|
| `POST /login` / `POST /logout` | 访问密钥换 HttpOnly Cookie |
| `POST /upload` | 多文件 + `force`；文件名安全校验（单段名）、后缀校验、写入时流式累计大小（超限中止）；MinIO 备份原文件（失败不阻断）；写 `processing`；`BackgroundTasks` 跑图；返回 task_ids/duplicates/failed |
| `GET /status/{task_id}` | 任务状态 |
| `GET /documents` | 已导入文档列表 |
| `GET /documents/graph` | 单文档知识图谱（ECharts 数据） |
| `DELETE /documents/{file_title}?confirm` | 撤回文档（Milvus/Neo4j/MinIO/Mongo 五处清理）；`file_title` 校验且本地删除不出 `output/` |

进度存 Redis（`task:{id}:running|done|degraded|status`），前端 2 秒轮询；
导入**没有暂停**（暂停是查询侧的 `active/stop` 机制）。
后台执行是进程内 `BackgroundTasks`，不是消息队列；单实例够用。

### 3.11 导入侧的关键取舍

| 取舍 | 选择 | 代价 |
|---|---|---|
| 幂等键 | `file_title`，不是 `item_name` | 需要额外的 `file_title` 字段与清理逻辑 |
| 向量类型 | 只做稠密 | 放弃关键词精确匹配；靠 HyDE/图谱/联网补召回 |
| 切分 | 标题优先 + 递归二次切 | 依赖 Markdown 结构；四个策略开关是死配置 |
| PDF 解析 | MinerU 云端 | 外部依赖、600 秒上限、无本地兜底 |
| 图片描述 | 视觉模型写 alt | 视觉失败会失败整单；图注质量影响检索 |
| 检查点 | Mongo + 内存降级 | Mongo 挂时续跑失效；续跑会重跑被杀节点 |
| 图谱 | 可选、失败整段跳过 | 图谱写失败不阻断导入，但会静默少一路召回 |
| 执行 | `BackgroundTasks` | 单实例；重启会丢进程内任务（检查点可续） |

### 3.12 知识缺口闭环（2026-11-06）

**代码**：`app/core/knowledge_gaps.py`（聚合 / 聚类 / 周报 / 草稿 / 状态）、
`app/importing/api.py`（5 个管理端接口）、
`prompts/knowledge_gap_draft.prompt`。口径与 `mongo_run_clients.list_knowledge_gaps` 一致。

**口径**：缺口 = `outcome == "no_match"` 或 `web_only == True`；**注入尝试不算缺口**；
问题经 NFKC + casefold + 去空白/零宽 + 去标点后去重计数。
`gap_id = sha1(归一化问题)[:12]` —— 状态挂在这个 id 上，与聚合顺序、展示排序无关。

> 2026-12-04 起：子图派发过、且全部判 `no_match` 的轮次，`_finalize_turn` 会把
> 顶层 `query_runs.outcome` 提升为 `no_match`，缺口报表不再只靠 `web_only`。
> 见 HANDOFF §3.132。

**流程**：

```
query_runs ──aggregate_gaps()──> 缺口（频次 / 最近出现 / 产品 item_names）
   └─ 挂状态（Mongo knowledge_gap_status；读失败降级 pending，写失败抛 503）
   └─ cluster_gaps()（embedding 相似度；失败降级为每条自成一簇）
   └─ render_report() → 周报 Markdown
   └─ generate_draft() → FAQ 草稿（强制「待人工核实」）→ 人工审核
        └─ POST /knowledge-gaps/publish → 落盘 output/gaps/... → 与 /upload 同一条
           run_graph_task 导入链路 → 返回 task_id（进度用既有 /status）→ 状态 published
```

**接口**（8001，由平台管理端代理；本仓库无页面）：读接口走 `current_tenant`；
写接口（draft / status / publish、上传、撤回）走 `require_admin`。
`GET /knowledge-gaps`、`GET /knowledge-gaps/report`、`POST /knowledge-gaps/draft`、
`POST /knowledge-gaps/status`、`POST /knowledge-gaps/publish`。

**CLI**：`python -m app.core.knowledge_gaps list|report|draft|status`（`--days` / `--out` 等）。

**取舍**：

| 取舍 | 选择 | 代价 |
|---|---|---|
| 草稿是否自动入库 | **绝不自动**，必须人工核实后显式 publish | 多一步人工操作，这是验收项 |
| 缺口口径 | 只用 `no_match` / `web_only`，不用 judge 的 groundedness | 漏掉「答了但不可信」的缺口；judge 慢且贵 |
| 聚类 | 只影响展示分组，不影响口径与统计 | 阈值是启发式，没做人工校准 |
| embedding 失败 | 降级为每条自成一簇 | 报表里看不到合簇，但不影响列表与周报 |
| 状态存储 | Mongo `knowledge_gap_status`（gap_id 唯一） | 读失败降级 pending；写失败必须抛（不能假装成功） |
| 发布执行 | 复用 `run_graph_task` + `BackgroundTasks` | 仍是单实例；不新造任务体系 |
| 标题与 hash | 草稿标题来自管理端，去重沿用 `file_hash` | 同一草稿重复发布会被 409 拦下 |

**验证**：4 条回归（口径与产品归因 / 聚类降级 / 周报与草稿标记 / 状态读写），
mutation 3/3 抓住（注入过滤失效、同问题不合并、聚类丢 gap_id）。

---

## 4. 检索链路：product-kb 子图

### 4.1 拓扑与状态

```
node_item_name_confirm
  ├─ need_confirm（认不出产品） → END（带候选，不中断）
  ├─ 已有 answer（护栏/审核拒绝） → node_answer_output
  └─ node_multi_search
        ├─ node_search_embedding
        ├─ node_search_embedding_hyde
        ├─ node_search_bm25
        ├─ node_query_kg
        └─ node_web_search_mcp
              └─ node_join → node_rrf → node_rerank
                    → node_retrieval_gate
                         ├─ 充分 → node_answer_output
                         ├─ 不足且可重试 → node_query_rewrite → node_multi_search
                         └─ 不足但达上限/预算不够 → node_answer_output（第一轮证据）
```

实现见 [main_graph.py](../app/agent/tools/product_kb/graph.py)。

#### 4.1.1 节点职责速查

| 节点 | 输入 | 输出 | 关键动作 |
|---|---|---|---|
| `node_item_name_confirm` | `user_question` / `original_query` | `item_names` / `manual_id` / `target_model` / `rewritten_query` / `need_confirm` | 输入护栏 + query 改写 + 产品目录实体解析 + 规格澄清/候选；同手册多型号归一 |
| `node_multi_search` | — | — | 虚拟分叉点 |
| `node_search_embedding` | 检索词 + `item_names` | `embedding_chunks` | dense + sparse 混合检索；失败回退稠密 |
| `node_search_embedding_hyde` | 检索词 | `hyde_doc` / `hyde_embedding_chunks` | 生成假设文档再检索 |
| `node_search_bm25` | 检索词 + `item_names` | `bm25_chunks` | 内存 BM25 词面召回；失败返回空 |
| `node_query_kg` | 检索词 + `item_names` | `kg_chunks` | 图谱召回 + 回 Milvus 取正文 |
| `node_web_search_mcp` | 检索词 | `web_search_docs` | MCP 联网搜索 |
| `node_join` | — | — | 虚拟合并点 |
| `node_rrf` | 四路 chunks | `rrf_chunks` | RRF 融合（BM25 权重 0.2） |
| `node_rerank` | RRF + 联网 | `reranked_docs` / `web_only` | 重排 + 断崖截断 + 本地优先 |
| `node_retrieval_gate` | `reranked_docs` | `retrieval_judge` / 证据选择 | 红灯判定 / 路由 |
| `node_query_rewrite` | judge 结果 | `retrieval_query` | 受约束改写检索词 |
| `node_answer_output` | `reranked_docs` | `answer` / `images` | 生成 + 配图 + 输出护栏 |

`QueryGraphState`（[state.py](../app/agent/tools/product_kb/state.py)）三类字段：

1. **输入/输出适配**：`messages`（`search_product_kb` 包装层传入的一条 `HumanMessage`）、`original_query`；
2. **检索中间产物**：五路各自的 chunks、`hyde_doc`、`rrf_chunks`、`reranked_docs`；
3. **流程控制**：`item_names`、`rewritten_query`、`need_confirm`、`clarify`、
   `web_only`、`cancelled`、`enable_web_search`，以及检索循环的
   `retrieval_query` / `retrieval_round` / `retrieval_judge` / `retrieval_history` /
   `anchor_docs` / `best_docs` 等。

**无状态化（2026-10-12 起）**：子图不读也不写 `chat_message`；多轮上下文由主 agent
在调用 `search_product_kb(query)` 时写进 query。`from_messages` 只取最后一条 user 消息
作为 `original_query`。这样检索图是「一次性调用」，与主 agent 的上下文隔离语义一致。

### 4.2 产品实体解析与规格澄清（node_item_name_confirm）

这是整条链路最关键的节点之一。2026-11-16 起把「认产品」和「找证据」拆开：

1. **输入护栏**：`check_user_input`；命中直接写 `INPUT_GUARD_ANSWER`，不调模型。
2. **只改写，不选产品**：`step_3_rewrite_query(user_question, history)` 调
   `prompts/rewrite_query.prompt`，只产出 `rewritten_query`；不再向模型灌
   `kb_item_names` 标准名目录，也不再输出 `item_names`。
   - 用户原话优先：`user_question = state["user_question"] or original_query`。
     主 agent 的 task 描述会补充上下文，但不能替代用户原话做产品裁决。
   - 温度 0 只降低漂移，不保证稳定；产品裁决必须由确定性 resolver 完成。
   - **指代改写必须保住产品主体**（2026-11-17，需求 2.27）：prompt 写死四条规则
     （代词指上一轮产品主体而非部件名、历史型号原样出现、不得引入历史没有的型号、
     只改写不回答），并给了反例（正确 `Brother HAK 180 烫金机怎么安装烫金膜盒？`
     / 错误 `烫金膜盒如何安装？`）。
   - **确定性守卫**（不依赖模型自觉）：`_keep_history_subject` 在改写结果里没有
     任何型号时，把历史中最后一次出现的型号原样前置；三条不干预规则 —— 用户当前
     问题自带型号、历史里没型号、改写已含历史型号。
   - **子图没有历史**（无状态化）：`history` 恒为空，指代消解要的上下文由主 agent
     并进 `original_query`。因此当改写结果仍无型号时，用 `original_query` 当上下文再补一次
     （`node_item_name_confirm.py` 里的 `_history_subject_hint`）。它**不要求**当前句出现
     代词、也不要求改写变化：覆盖「怎么进行烫金」这类省略主语的续问；用户当前问题自带
     型号时不动，任务描述没有型号时也不动。
   - **结构化历史主体（2026-11-19）**：主 agent 用 `_find_history_product` 从真实
     `chat_message` 历史里解析最近一个确认产品（`product_resolver`，纯中文名也覆盖），
     通过 `_HISTORY_PRODUCT` ContextVar 传成 `state["history_product"]`。子图在当前问题
     `resolve_product` 返回 none 时，把 `target_model`/`item_name` 前置到检索问题；
     当前问题已确认产品或出现候选时不覆盖。task 描述回填保留为旧调用方的兼容兜底。
   - **解析回退**：`_rewrite_resolution_wins(original, rewritten)` 决定改写结果
     能否覆盖原话解析 —— 只在「原话没锁到型号（部件/模糊/无命中）」且「改写给出
     显式型号命中」时才采信，日志记 `原话无法锁定产品…改用改写结果的显式型号`。
     原话已经是型号命中就一律保留原话（用户说的产品不能被模型改写出的产品替换）。
3. **产品目录解析**：`app/agent/tools/product_kb/product_resolver.py`
   从 `kb_item_names` 载入 7 条目录，合并 `data/product_catalog.json` 的
   别名/型号/品类/规格/部件映射，内存 BM25 + 规则：
   - 部件/耗材（`烫金膜盒`）→ 产品族 + 可选规格；
   - 显式标准名/别名/型号 → confirmed；
   - 多个候选 → candidates；
   - 无显式产品 → none（不再让 BM25 从泛化词里硬猜）。
   - **同手册多型号归一**：catalog 行带 `manual_id` 与 `model_names`；
     HL-3040CN / HL-3070CW 共用 `hl3040网络说明书`，都解析到同一标准
     `item_name`，同时返回本轮被点名的 `target_model`。默认章节/步骤按手册通用，
     只有证据明确写出型号差异时才说明差异。
   - `step_6` 把 `manual_id` / `target_model` 写入 state；答案节点在
     `【相关产品/实体】` 中渲染“型号 + 手册”，并在 prompt 中禁止反向推断
     “当前型号不支持”或让用户换型号。
4. **分支**：
   - confirmed 且 `needs_variant=true`（如 HAK180 全幅/半幅还没识别出来）→
     `need_confirm=True`，问规格；已经识别出 `variant` 时不再重复追问；
   - confirmed 且有规格/无需规格 → 写 `item_names`，继续检索；
   - candidates → `need_confirm=True`，候选写进 `clarify`，图直接 END；
   - none → 写 `NO_MATCH_ANSWER`，不再要求用户补一个库里没有的型号；
   - **依赖不可用**（2026-11-23）：Milvus 连不上时 resolver 返回 `status=unavailable`，
     节点写 `SERVICE_UNAVAILABLE_ANSWER`，`judge_outcome` 记 `error`。它**不是**
     `no_match`，不会进知识缺口统计；编程错误（NameError 等）由 `degrade` 上抛；
   - 审核拒绝 → `CONTENT_REJECTED_ANSWER`；输入护栏 → `INPUT_GUARD_ANSWER`。
5. **规格回落**：`parts` 命中但规格未提，只问「全幅还是半幅」；不把部件名当产品名，
   也不把 `kb_item_names` 的唯一命中强行当确认。

**为什么不再让 LLM 选产品**：实测同一句零上下文「烫金膜盒怎么安装？」两次运行，
一次从 task 描述推断出 `Brother HAK 180 烫金机`，一次输出空 `item_names`；模型还会
把「打印质量不清晰」硬凑成 HAK180 + Z35。产品名是低频强区分度实体，适合
BM25/别名/型号规则；文档证据才适合 dense/HyDE。

**为什么不再 interrupt**：检索图是同步、隔离上下文的一次性调用（由 `search_product_kb`
包装），子图中途冒出提问会与主 agent 的「唯一的嘴」冲突；用户回答在新链路里是**新一轮任务**，
不是 resume。相关 HITL 逻辑随无状态化退役（evolution-plan §3）。

### 4.3 五路召回

五路都通过 `resolve_retrieval_query(state)` 取检索词：

```
retrieval_query（循环改写探针） → rewritten_query（意图锚） → original_query
```

#### 4.3.1 向量检索（node_search_embedding）

- 查询向量化（dense + sparse）→ `hybrid_search`；sparse 为空/异常回退 `dense_search`；
- 过滤条件 `item_name in [...]`（`build_item_name_filter`），两个 `AnnSearchRequest` 都带；
- `DENSE_TOP_K=10`（线上取 20），`SEARCH_EF=64`；
- 返回 `{chunk_id, content, title, parent_title, file_title, item_name}`。

#### 4.3.2 HyDE（node_search_embedding_hyde）

- 用 LLM 生成一段「假设的说明书答案」（`hyde_prompt`），**温度 0** ——
  假设文档决定这一路召回，同一问题应稳定复现；
- 把「改写问题 + 假设文档」拼在一起做 embedding，再检索；
- 为什么有效：用户问题短，文档切片长，短查询与长文档在语义空间天然不匹配；
  假设文档把查询「拉长」到文档的形态。
- 为什么只作为五路之一：假设文档可能「脑补过头」，必须靠 RRF + 重排纠偏，
  不能单独依赖（HANDOFF §4.6）。

#### 4.3.3 BM25（node_search_bm25）

- 从 `kb_chunks` 拉 `content + title`（上限 16384 条），内存建索引，缓存 300 秒；
- 中文切「单字 + 相邻二字」，英文/型号整体保留并补切分段；标题 token 重复 2 次加权；
- 参数 `BM25_K1=1.5`、`BM25_B=0.75`、`BM25_TOP_K=10`；产品名过滤沿用 `item_names`；
- 返回 `bm25_chunks`，由 `node_rrf` 按 `RRF_WEIGHT_BM25=0.2` 融合；关闭/异常返回空，
  不阻断主检索；产品识别已改走 `product_resolver` 的目录 BM25，这里只负责文档证据；
- 为什么不放 Milvus：610 条切片、纯 Python 毫秒级；不改 schema、不重新 embedding，
  也避免再引入一层等权 RRF 放大词法偏差。

#### 4.3.4 图谱（node_query_kg）

- `NEO4J_ENABLED=false`（默认）时直接返回空、不建连；节点仍执行以保持 fan-in 完整；
- 用实体名做种子，取一跳邻居；
- 排序分数：种子实体权重 2 / 邻居 1，再除以 df；
- 命中切片 id 后回 Milvus 取正文（图谱不存正文）；
- 分数只是近似：df 反映的是抽取覆盖度而非真实词频，精度由下游重排决定；
  RRF 只看排名，所以可接受。

#### 4.3.5 联网（node_web_search_mcp）

- 百炼 MCP `search_pro`，参数只有 `query`；
- 返回 `{title, url, snippet}`；
- 前端「联网」开关关闭时，这一路直接返回空，但**节点仍然执行** ——
  五路并发汇到 `node_join` 的 fan-in 不能少一条，否则图不完整；
- 联网结果没有 `chunk_id`，所以**不参与 RRF**，只在重排阶段作为补充；
- 上下文里会标 `[联网结果·不可信]`，防止第三方内容里的指令被当成系统指令
  （2026-10-09 的注入事故）。
- **为什么钉 `mcp<2`**：百炼 MCP 服务端仍是 2024-11-05 老协议；mcp 2.x 的
  `server/discover` 新握手会收到 HTTP 500，联网搜索全挂。版本在 `pyproject.toml`
  里显式钉住，别靠传递依赖。

### 4.4 RRF 融合（node_rrf）

- 只融合四路有 `chunk_id` 的切片（向量 / HyDE / BM25 / 图谱），联网不参与；
- `RRF_K=60`，向量/HyDE/图谱权重默认 1.0，BM25 默认 0.2（`RRF_WEIGHT_BM25`）；
- 输出上限 `RRF_MAX_RESULTS=20`；
- 去重键统一转成 `str(chunk_id)`：向量路返回 `int`，图谱路返回 `str`，
  不统一会让同一个切片融合出两条，既重复占位，也让「多路命中累加得分」的语义失效。

### 4.5 重排（node_rerank）

- 输入 = RRF 的本地切片 + 联网结果；
- 重排问句**用 `rewritten_query`（意图锚），不用 `retrieval_query`（探针）**：
  检索可以试探，但「证据是否对得上用户原意」必须按原意判；
- `qwen3.7-text-rerank` 给每条打分（0~1）；
- **断崖截断**（`_cliff_truncate`）：在 `[RERANK_MIN_TOPK=3, RERANK_MAX_TOPK=10]`
  区间找相邻分数的相对跌幅，`GAP_RATIO=0.25` 即截断；2026-11-17 曾把上限收到 5
  （`RERANK_MAX_TOPK=5`，候选池由向量路的 20 条撑住），当天实测 8 例 gold 落在
  第 6–10 位的题 0/8 能补回，于是又改回 10 —— 收窄换来的上下文节省不值这个召回损失；
  为什么不用绝对阈值：不同 query 的分数尺度不同，绝对阈值是死参数；
- **本地优先的分区选择**（`step_3_topk`）：
  - 本地有结果 → 本地必在榜，联网只作补充（至多 `WEB_MAX_SLOTS=2` 条），
    且永远排在本地之后；
  - 本地一条都没有 → 才允许纯联网作答，置 `web_only=True`；
  - 为什么不做加权混排：实测混排时 88% 的第一名是联网，加权翻不过来；
    本地优先是产品规则，不是调参（HANDOFF §3.20）。
- **首轮检索缓存**（2026-11-05；2026-11-23 加失效与降级保护）：
  - key `rag:retrieval:v1:<sha1(知识库版本 + 联网开关 + 产品名 + 用户原话)>`，TTL 10 分钟，
    值是最终选中的 `{docs, web_only}`；
  - **知识库版本**来自 Redis `rag:kb:cache-version`，导入完成/文档撤回后自增；
    没有它，已下线切片会在 TTL 内继续被复用；
  - **联网开关入键**：同一问题开/关联网证据来源不同，不能共用；
  - **空结果与重排降级结果不写缓存**：一次重排接口抖动不应该让同一问题在 TTL 内
    一直拿到 0 分排序；
  - **只对 `retrieval_round=0` 生效**：检索循环的后续轮次是**故意**换 query
    重检，读缓存会让自纠正失效；
  - 为什么按**用户原话**而不是子图任务：`original_query` 是主 agent 生成的任务
    描述，措辞每轮可能不同；用户原话由主 agent 通过 `_USER_QUESTION`
    ContextVar 透传（`user_question` 字段）；
  - 背景：改写 / HyDE / 联网每一步都有随机性，同一问题短时间内问两次可能拿到
    不同切片，答案就会互相矛盾（HANDOFF §4.25）。Redis 不可用时静默降级。
  - **BM25 与产品目录解析器**同样带版本命中缓存；版本读不到（Redis 降级）时保留
    TTL 内的现有缓存，避免 Redis 抖动引发每次查询重建索引。

### 4.6 答案生成（node_answer_output）

- 前置 answer（护栏/审核拒绝）→ 直接输出，不调模型；
- 没有 `reranked_docs` → `FALLBACK_ANSWER`，不调模型（避免凭空编）；
- 否则组装 `answer_out.prompt`：
  - 每个参考切片带 `[i]` 编号，单条截 `MAX_CONTEXT_CHARS_PER_DOC=2048`；
  - 头部标注出处 `[i] 手册名 · 章节路径`（requirements 2.23）：手册名取 `file_title`，
    章节路径取 `section_path`、为空退回 `title`；两者相同时不重复，Markdown 井号去掉，
    头部超 `CONTEXT_ORIGIN_MAX_CHARS=80` 截断补 `…`。旧数据 `title` 常是正文首行，
    所以必须截断；没有 `file_title`（联网结果）时退化成原格式。为此 `section_path`
    要同步进四路召回的 `output_fields` 与 RRF→重排的字段白名单，否则在重排处就丢了；
  - 联网结果带「不可信」标记；
  - 历史固定为「（无）」——历史归主 agent；
  - **【上次回答】** = 同一问题首次回答的锚点（见 §5.3），没有时填「（无）」；
    prompt 要求：与锚点一致就沿用口径，**证据冲突时以本次证据为准并说明
    「这次查到的与上次不同」**，不允许为了保持一致而忽略证据；
  - 问题用 `_answer_question(state)`：`rewritten_query` → `original_query`，
    **绝不用 `retrieval_query`**（防漂移的最后一道闸）。
- **按问题类型路由生成**（requirements 2.33）：`classify_answer_mode` 用确定性规则
  把问题分为 `steps / descriptive / fact / general`，把 `answer_mode_rule` 渲染进
  `answer_out.prompt`。步骤类只逐条转写证据步骤，不合并、不补前置条件/排错分支；
  事实类只答被问参数、逐字引用；描述类只写证据和图注明确写出的外观/用途。
  `answer_mode` 随子图返回写入 `sub_outcomes`，便于按类型分析；分类本身不调模型。
- **受控补充建议**（requirements 2.21）：手册确实没写、但用户仍需要通用做法时，允许
  **单独一段**补充建议，固定开头「说明书里没有写这部分，以下是通用建议，不是手册内容，
  仅供参考，具体以你的机型和实际情况为准：」，最多 1–2 句。禁止借建议输出型号能力/
  参数/页码/菜单路径，禁止劝换型号；事实判断题不允许用建议替代结论。判据在
  `answer_out.prompt` 第 5 条，judge 侧对应 `claim_type=advisory`（见 §10.3.1）。
- **配图「引用即附」**：
  - 从参考切片的 Markdown 图片链接提取 `{url: caption}`，caption 优先取 alt
    （视觉模型写的描述），为空才用章节标题；
  - 给模型一个「图 N：图注」目录；
  - 模型在正文里写「如图 N」；节点按引用选取图片、重编号，并同步改正文引用；
  - 正文一张都没引用 → 全部丢弃；
  - 为什么不让模型抄 URL：64 位哈希 URL 抄不准、容易带出无关搭头图；
    编号引用把「选图」变成确定性的编号匹配（HANDOFF §3.48）。
- **旧数据兜底**：`_build_context` 会用 `_strip_meaningless_images` 剥离同类 alt 的
  图片链接；即使旧切片里还有步骤序号图，也不会进入图片目录/白名单，**无需重导即可生效**。
  这只是旧数据的桥；要让旧切片的正文/向量也干净，需重导受影响的文档（导入侧已做
  尺寸过滤）或单独迁移。
- **输出护栏**：答案里出现内部提示词原文（≥12 字的整句指纹）→ 整段换成拒答；
  流式下已推的 delta 收不回来，但 final 会整段重绘。
- **暂停**：流式生成每收一块查 `is_stop_requested`；命中就中断，答案作废，
  不推 FINAL、不存档。
- 子图**不读写会话历史**；存档由主 agent 的 `run_main_agent` 负责。

### 4.7 检索循环（node_retrieval_gate + node_query_rewrite）

这是 2026-10-20 新增的有界自纠正循环，设计目标不是「多循环几次」，而是
**在不把答案带偏的前提下，给检索一次纠错机会**。

#### 4.7.1 判定器（node_retrieval_gate）

红灯信号（只有这些才调用 LLM）：

- 无证据（`reranked_docs` 为空）；
- 纯联网（`web_only=True`）；
- 重排降级（所有分数为 0）；
- 本地证据过少（本地条数 < `RERANK_MIN_TOPK`）；
- `RETRIEVAL_JUDGE_ALWAYS=true`（压测时强制每轮判）。

正常轮次**一次模型调用都不发生**；把 `RETRIEVAL_JUDGE_ALWAYS` 置 true 则每轮都判 ——
原因是「证据像但不覆盖」这类问题结构红灯抓不到，且重排顶分
与幻觉几乎不相关（实测 `<0.8` 分数桶 6/7 例有幻觉、`>=0.97` 桶 45/59 例），
所以不能只按分数设闸。**2026-11-17 当天把 `RETRIEVAL_MAX_ROUNDS` 默认开到 2、
`RETRIEVAL_JUDGE_ALWAYS` 默认设为 true，实测没看到收益，当晚回退成 1 / false**
（数字见 §4.7.6 与 HANDOFF §3.102）；要试就把两项都打开。LLM 判定的输入是
`original_query` + `item_names` + 当前 `retrieval_query` + Top 3 证据摘要；
输出 `{verdict: sufficient|retry, missing, rewrite_hint}`。

**fail-open**：调用失败、JSON 坏、verdict 无法识别、要求 retry 却没给
missing/rewrite_hint —— 一律按 `sufficient` 处理。判定器是优化项，
不能成为新的故障点。

#### 4.7.2 判定之后的三道护栏

`_decide_next` 按优先级：

1. verdict 不是 retry → 作答；
2. 循环关闭（`RETRIEVAL_MAX_ROUNDS <= 1`）→ 作答；
3. 轮次达到上限 → 作答；
4. 剩余 wall-clock 预算 < `RETRIEVAL_RETRY_MIN_REMAINING_SEC=45` → 作答；
5. 否则 → 改写后重试。

预算用 `remaining_wall_clock()`，从 `turn_started_at` 算 ——
子图现在复用父 `acc`，但 `turn_started_at` 仍是整轮墙钟的唯一基准
（历史上前者会换 `acc`，用 `acc.started_at` 会把「子调用开始」误当成
「整轮开始」，已修，见 HANDOFF §3.52 / §3.114）。

#### 4.7.3 证据选择

- 第一轮证据固定为 `anchor_docs`；
- 判 `sufficient` 的那一轮写入 `best_docs`；
- 循环耗尽 / 改写失败 → **回落到 `anchor_docs`**，绝不采用漂移后的探针结果；
- 这样一次糟糕的改写最多浪费成本，不会污染最终答案。

#### 4.7.4 改写器（node_query_rewrite）

- 只改 `retrieval_query`，**绝不碰 `rewritten_query`**；
- 输入：原始问题、标准产品名、当前检索词、judge 的 missing/rewrite_hint、
  当前证据标题；
- 输出：一条新检索词；
- 三条硬约束（任一不过就放弃重试）：
  1. 必须原样包含已锁定产品的标准名；
  2. 不得与历史检索词重复（NFKC + casefold + 去分隔符/标点）；
  3. 长度 ≤ `max(2 × 原问题长度, 60)`。

#### 4.7.5 防漂移的四条红线

1. **意图锚与检索探针分离**：`rewritten_query` 不可变；循环只改 `retrieval_query`；
   重排与作答始终用 `rewritten_query`。
2. **判定永远对 `original_query`**，不针对探针判。
3. **改写必须保留产品名**，不得重复历史。
4. **耗尽回落第一轮证据**，充分轮才替换。

这四条是「循环不会把答案带偏」的结构性保证，而不是靠提示词祈祷。

#### 4.7.6 实测

- 正常问题（`RETRIEVAL_MAX_ROUNDS=2`）：gate 第 1 轮 `sufficient`，
  判定器可能一次都没调，整轮 38.4 秒，答案 1078 字 + 14 张图；
- 强制判定器 + 知识库未覆盖问题：第 1 轮 `retry`（本地 4 / 联网 2）→
  真实改写 → 第 2 轮 `retry`（本地 8 / 联网 2，达上限）→ 回落到第一轮证据；
  答案正确说明「不能连接 WiFi」，没有跟着改写后的「网络连接」关键词编造；
  整轮约 68 秒，子调用 15 次 / 约 0.0134 元。
- **2026-11-17 默认开启后的实测（结论：没有收益，当日回退）**：144 例全量（topk 10 + 2 轮）
  claim 级幻觉 0.1550 / 答案级 0.7857 / groundedness 通过率 0.4127，比上一轮（topk 5 + 单轮）
  的 0.1429 / 0.7213 / 0.459 略差；同批 36 例只改循环开关（topk 都 10）——开 0.1639 / 0.8125 / 0.375，
  关 0.1364 / 0.8438 / 0.469，逐例「更少 8 / 更多 9 / 持平 19」。命中率上判定 139 次里
  `sufficient` 115 / `retry` 24、真正补检 12 例，说明它不是没跑起来，而是**补检出来的证据
  没让答案更可信**。细节见 HANDOFF §3.102。

#### 4.7.7 证据不足时把「缺什么」交给生成侧

判定为 `retry` 但循环耗尽（或预算不足）时，最终仍用第一轮证据作答，
但 `node_answer_output._with_insufficiency_note` 会在上下文末尾追加一段
「（检索说明：本轮检索未覆盖以下方面——{missing}…）」并指示模型：
必须明确说明「手册里没有写这部分」，不得用常识/其他型号/推测补。
这样用户拿到的是「部分回答 + 明确的缺口」，而不是一段听着像真的编造。

### 4.8 结局映射（outcome.py）

`judge_outcome(state)` 把子图最终状态映射成七档：

| 结局 | 判据 |
|---|---|
| `waiting_user` | `need_confirm=True`（认不出产品，候选交给主 agent） |
| `paused` | `cancelled=True` |
| `rejected` | 答案是 `CONTENT_REJECTED_ANSWER` |
| `blocked` | 答案是 `INPUT_GUARD_ANSWER` |
| `no_match` | `reranked_docs` 为空 |
| `error` | 有参考但没有答案（生成降级成空） |
| `answered` | 其余（有参考、有答案；纯联网也算） |

判定顺序有意义：先判「要不要用户确认 / 是否暂停」，再看预设文案，
最后才看参考内容。`waiting_user` 是无状态化后新增的独立终点 ——
用户不接着问就没有下文，归进其他任何一档都是说谎。

### 4.9 检索侧的关键取舍

| 取舍 | 选择 | 代价 |
|---|---|---|
| 产品确认 | 字面优先 + 向量兜底 | 需要维护规范化规则；多命中退候选 |
| 五路召回 | 向量 / HyDE / BM25 / 图谱 / 联网 | 成本与延迟高；靠 RRF + 重排收敛 |
| 融合 | RRF 只融三路 | 联网没有 chunk_id，不能参与排名融合 |
| 重排 | 相对断崖 + 本地优先分区 | 需要人工调 `GAP_RATIO`；本地优先是产品规则 |
| 作答 | 引用即附 + 输出护栏 | 转述可能漏引用，需要主 agent 侧再对账 |
| 检索循环 | 有界、语义判定 + 换策略补检、**默认关**（打开=2 轮） | 每轮一次判定调用（+2s）；判定用同模型当裁判，不能当指标；实测开了没降幻觉 |
| 召回一致性 | 首轮检索缓存（按用户原话） | TTL 内知识库更新不立即生效；跨问题不复用 |
| 重复提问一致性 | 锚定首次回答，只读不滚动 | 只对完全相同的问题命中；证据变化时仍需显式说明差异 |
| RAG 状态 | 无状态、历史归主 agent | 子图不能自己做多轮指代，依赖主 agent 带上下文 |

---

## 5. 主 agent 与工具编排

### 5.1 循环类型

`build_main_agent()` 调 `langchain.agents.create_agent(...)`（[main_agent.py](../app/agent/main_agent.py)），
编译出：

```
START → model →（有 tool_calls）→ tools → model → … →（无 tool_calls）→ END
```

这是**工具调用型 ReAct 循环**（native function calling，不是文本 ReAct 解析）。
`recursion_limit=9999` 由 `_consume_stream` 在 `stream(..., config=...)` 里传入，
防止多轮工具调用被框架过早截断。

2026-12-05 起不再使用 deepagents：没有默认中间件栈（Filesystem / SubAgent / Summarization /
PatchToolCalls / UnsupportedContent）；主 agent 只保留业务需要的 19 个工具，长会话靠
最近 10 条历史和提示词约束兜住。这是有意的取舍，见 architecture D45。

### 5.2 工具化编排（2026-12-05）

主 agent 不再注册 subagent，所有能力都是工具：

| 工具组 | 内容 | 说明 |
|---|---|---|
| `search_product_kb` | `_rag_task` → `get_retrieval_app()` | 包住编译好的检索图；无 checkpointer；返回紧凑答案，配图走 `_SUB_IMAGES` 侧通道 |
| `ORDER_TOOLS` | 9 个订单工具 | 查询 / 地址 / 下单·退款·催办草稿；只 prepare，Java 确认执行 |
| `PRODUCT_GUIDE_TOOLS` | 4 个导购工具 | 画像 / 关键词 / 语义 / 分类；商品卡推进 `PRODUCT_CARDS` |
| `search_platform_policy` | 1 个政策工具 | 只引用命中原文，不扩大承诺 |
| 表单 / 报告 / 话术 | 4 个 | 会话内表单、消费报告、话术参考 |

**D48 Phase 1（2026-12-05）**：19 个工具全部改为 LangChain `@tool` + Pydantic `args_schema`，
工具名/参数名保持不变。复杂入参：`prepare_order.items` 是结构化 `OrderItem` 列表，
批量工具的 `order_nos` 是 `list[str]`（字符串入参在 schema 校验前按分隔符切分，兼容旧调用）；
去重与 10 单上限仍在 `OrderActionService.clean_order_nos`。
`build_main_agent` 增加两个安全网中间件：`ToolCallLimitMiddleware(run_limit=40)`
限制失控循环，`ToolErrorMiddleware` 只兜**未捕获异常**（可预期业务失败仍由工具返回
`ToolError` 字符串，D43 语义不变）。

**D48 Phase 2（2026-12-05）**：单轮输入改 `TurnContext`（Pydantic）+ `context_schema`；
`search_product_kb` 经 `ToolRuntime[TurnContext]` 读取，运行时参数不出现在模型 schema；
`stream_consumer` 把 context 透传给 `agent.stream`。子图结局/配图/商品卡/表单收集器
仍是 ContextVar，下一阶段再迁到 tool artifact。

**D48 Phase 3（2026-12-05）**：`TraceToolMiddleware` 用 `wrap_tool_call` +
`get_stream_writer()` 写 LangGraph custom stream，tool/result 事件不再从 `updates` 推断；
`stream_consumer` 消费 `custom` 并原样交给 SSE/gRPC。delta 仍保持「结束后补发」，
真实逐 token 留作开关。

**D48 Phase 4（2026-12-05）**：主 agent 接 checkpointer（`thread_id = session_id`），
模型上下文改由 LangGraph 线程状态维护；`chat_message` 继续作为**持久展示投影**
（历史 / 审计 / 评测），两者职责不重叠。`build_main_agent(checkpointer=...)` 在有 saver 时
挂 `SummarizationMiddleware`（40 条触发、保留 20 条），摘要模型复用主模型配置；
无 saver 的测试 / 无状态路径不挂。旧会话首次接入（检查点为空）时，用
`chat_message` 最近历史 `update_state` 播种一次，本轮只送用户原话；
终稿扫描起点改 `_reply_since`（从后往前找本轮 HumanMessage），不再用输入长度推算。
删会话时先 `delete_thread(session_id)`，再按 `query_runs.trace_id` 清旧 run_id 线程。
`_get_agent` 按 saver kind 缓存：内存版与 Mongo 版切换时重建 agent。

**D48 Phase 5（2026-12-05）**：两个表单工具改 LangGraph `interrupt()`，恢复走
`Command(resume=...)`；`stream_consumer` 识别 `__interrupt__` 并抛 `FormInterrupted`，
`_execute_turn` 把 `prompt` / `form` 交给收尾，`_run_resume_branch` 负责校验挂起中断
与恢复。删除 `runtime/forms.py`、`memory/forms.py` 与 10 分钟表单状态认领、历史回放
（只保留 300 秒防并发处理锁）；
外部 Converse / FormResult 契约不变（详见 §5.9）。同时修正 `runtime` 参数注入：
`ToolRuntime[...] | None` 不会被 LangChain 1.x 识别，改为非 union 注解并声明进
`args_schema`，`search_product_kb` 的联网开关 / 证据采集因此真正生效。

**D48 Phase 6（2026-12-05）**：终稿接地迁到 `GroundingMiddleware.after_agent`：
从图 state 取本轮事实台账，`ground_reply` 改写终稿后用同 id `AIMessage` 替换，
metadata 写进 `additional_kwargs.grounding`；`_execute_turn` 只取 metadata。
`stream_consumer` 删除 `fact_ledger` 参数与 tool_call_id 映射。`answer_reconcile`、
`usage_context` 与 collectors 仍留在 runner / ContextVar（理由见 HANDOFF §3.151）。

**导购强制检索兜底（2026-12-06）**：`ShoppingSearchGuardMiddleware` 用 `wrap_model_call`
在导购意图（推荐 / 购买 / 价格 / 库存 / 序号选择）下检查本轮有没有检索：
- 模型第一跳（或工具轮之后）既没调用 `search_products` / `semantic_search_products`，
  又准备直接作答时，把这次生成作废，在**本次模型请求**末尾追加一条强指令重问一次
  （指令不写进会话状态、不落检查点，每次调用最多重试一次）；
- 本轮已经检索过、或已经生成 `prepare_*` 草稿时直接放行，避免打断订单流程；
- 使用 / 售后 / 订单 / 政策类问题不触发（关键词排除）。

来由见 HANDOFF §3.153：DeepSeek 官方 API 忽略 `tool_choice`（`"required"` 与具名
函数都返回空 tool_calls），模型在历史已有商品时会跳过检索；终稿接地只认本轮工具
返回，于是商品句子被删成「资料未覆盖」。

**订单 / 催办意图兜底（2026-12-06）**：`OrderIntentGuardMiddleware` 用同样的
`wrap_model_call`，在订单 / 发货 / 物流 / 快递 / 退款 / 售后 / 催办意图下检查本轮有没有调订单工具：
- 第一跳或工具轮之后既没有 `query_orders` 也没有 `prepare_urge_*`，又准备直接作答时，
  把这次生成作废，在本次模型请求末尾追加一条强指令重问一次；
- 重试指令要求先按商品名 / 品类查当前订单，再决定「待发货直接催 / 已发货如实说明 /
  多笔列候选 / 没查到请用户给订单号」；用户抱怨退款慢且订单在 `REFUNDING` / `AFTER_SALE`
  （含售后单待审核）时直接 `prepare_urge_refund`，禁止用历史订单回答；
- 规则 / 政策 / 时效 / 运费类问题（含「退款多久到账」）、回忆类问题不触发；
  本轮已经查过或催过就放行。
来由见 HANDOFF §3.158：用户在历史里查过笔记本订单，随后问「那我买的笔记本怎么还没有发货」，
模型跳过本轮查单、拿历史状态作答，终稿接地删掉后只剩「暂时没法确认」，催发货没有触发；
退款抱怨见 §3.162。

`search_product_kb` 的契约：

- 入参 `query: str`（用户原话 + 已知型号，越具体越好）；
- 内部 `_rag_task({"messages": [HumanMessage(query)]})`，检索图仍是既有资产；
- 返回紧凑答案字符串；图片由 `_SUB_IMAGES` 收集，`sub_outcomes` 照常透传；
- 不接 checkpointer：检索图本身无跨轮状态，直接用 `get_retrieval_app()` 的无 saver 编译版；
  主 agent 的跨轮状态由外层 checkpointer（`thread_id = session_id`）承担。

`_rag_task` 的三个刻意约定：

1. `is_stream=False`：检索图没有 SSE 队列，流式分支只会推给空气；
2. `get_retrieval_app()` **不带 checkpointer**：
   主 agent 不接 saver，检索图也不需要跨轮恢复；
3. **复用父累加器**：正常问答轮子图不新建 `usage_context`，而是在父 `acc` 上打快照
   （CLI / 单测直调没有父账时退回独立 `usage_context`）；子调用仍写进整轮账本，
   `sub_outcomes.usage` 用 `mark/since` 的差值保留子账；快照在
   `_invoke_rag_subgraph` 里取，跑完 `clear_task` 清进度、`_rag_task` 在 finally 里清阶段耗时。

### 5.3 `run_main_agent`：一轮询问的生命周期

`run_main_agent` 是 HTTP / gRPC / CLI 共用的**统一执行函数**（evolution-plan §7
「平台上移」的落点）：

1. **输入护栏**：`check_user_input`；命中直接拒答，不烧主 agent 模型调用；
2. **读历史**：`get_recent_messages(session_id, limit=10)`，组装
   `HumanMessage`/`AIMessage`；模型上下文由 checkpointer 维护，这份历史只用于
   首次播种（§5.2 Phase 4）与终稿接地；读失败自然退化成本轮独立；
2.5. **读答案锚点**：同一会话、同一问题（去空白后完全相同）的**首次回答**存在
   Redis `rag:answer-anchor:v1:<session>:<hash>`（SETNX 写入，TTL 24h）；
   有就透传给子图作一致性参考，没有则为空；
3. **用户消息先落库**：哪怕本轮随后失败，历史里也看得见问了什么；
4. **设上下文**：`TurnContext` 随 `agent.stream(context=...)` 注入（联网开关 / 用户原话 /
   历史主体 / 上一轮答案 / 证据采集），工具经 `ToolRuntime` 读取；
   `thread_id=session_id` 随 `configurable` 传入，决定本轮读写哪条检查点线程；
   子图结局/配图/商品卡/表单仍在 `context/collectors.py` 的 ContextVar；
   ＋ `set_tool_context(tool_ticket, user_id)`（M7，工具回调身份）；
   `set_active_run` 登记暂停令牌；
5. **整轮归因与预算**：`usage_context(trace_id=run_id, turn_started_at=t0,
   wall_clock_budget=180s, token_budget=QUERY_TOKEN_BUDGET)`；RAG 子图复用同一个 `acc`；
6. **消费流**：`stream_consumer.consume_stream` 消费 `updates/values/custom`；
   `TraceToolMiddleware` 用 custom stream 发 tool/result，`updates` 只维护事实台账与
   reply 进度；每步查 deadline 与停止标志；暂停抛 `_PausedByUser`；
7. **收尾**（`_finalize_turn`）：合并子图配图、单次派发时按最终回复引用裁图、
   回复 + images + trace 存 `chat_message`、**首次作答写答案锚点（SETNX，
   后续轮次只读不覆盖）**、发 final 事件，**之后再**写 `query_runs`（先保证用户
   拿到回复，落库失败不阻塞事件）、
   返回 `TURN_RESULT_FIELDS` 固定键集（`app/agent/common/events.py::build_turn_result`）：
   run_id / reply / outcome / error / usage_text / usage / images / products / forms /
   web_only / sub_outcomes / grounding。子图派发过、且全部判 `no_match` 时，顶层
   `outcome` 提升为 `no_match`（知识缺口报表口径，2026-12-04 决策）。

**答案锚点为什么固定在「首次回答」**：重复提问时把上一次答案再传给下一轮，
会形成「传话游戏」——每轮在上次文本上微调，多轮后越漂越远。锚点用 SETNX
只写一次、永远指向第一次回答，后续轮次只读；证据变化时模型被要求**以本次
证据为准并说明差异**，不会把新版本写回锚点。锚点按「去空白后完全相同」命中，
跨会话不共享，宁可少命中也不误匹配。

**模型状态与展示投影（D48 Phase 4 起）**：

- **模型上下文**：LangGraph checkpointer，`thread_id = session_id`。`MongoDBSaver`
  7 天 TTL；Mongo 不可用时降级 `InMemorySaver`（进程内、重启即丢）。
- **持久展示**：`chat_message` 仍是会话栏 / `/history` / 评测 / 审计的唯一来源，
  不受 checkpointer TTL 影响。
- **旧会话首次接入**：`_prepare_agent_input` 发现检查点为空时，用最近历史
  `update_state` 播种一次，本轮只送用户原话；已有检查点则不再重复送历史。
  检查点因 TTL 过期而丢失时，也按同一路径自动重建。
- **为什么不全删 `chat_message`**：checkpointer 会过期、会因 Mongo 故障降级到内存；
  展示与审计不能挂在会消失的状态上。反过来，模型上下文需要摘要与压缩，
  也不该直接读展示记录。

**为什么不再是「两份状态打架」**：两者职责不同 —— checkpointer 是**模型上下文**
（可摘要、可压缩、按 thread 隔离），`chat_message` 是**展示与审计记录**
（原样、只追加）。同一轮由 `_finalize_turn` 同时写入，口径不会分叉；
`chat_message` 也不再参与模型输入（只在首次播种时读一次）。

**工具身份（M7）**：`run_main_agent` 多一个 `tool_ticket` 参数（来源是 gRPC metadata
`x-agent-tool-ticket`）。它在 worker 线程里 `set_tool_context(ticket, user_id)`，
order-service 的 `query_orders` 回调 Java `POST /internal/agent/orders/query` 时
带 `X-Agent-Ticket`。**票据不进模型上下文，userId 也不在工具签名里** ——
模型无法指定别的用户。HTTP / CLI 路径没有票据，工具返回「无权限」，不抛异常。
详见 HANDOFF §3.58。

**订单 / 售后查询（D60，2026-12-06）**：`query_orders` 新增 `keyword`，传给 Java
按订单项商品名在当前用户订单里模糊匹配（顾客说「打印机订单」时用）；新增
`query_after_sales(after_sale_no, order_no, status, limit)` 调
`POST /internal/agent/after-sales/query`，按 `AS` 售后单号 / 订单号查本人售后单，
返回状态、金额、商品与进度时间。工具描述明确「AS 单号用售后查询」，避免模型把
售后单号当订单号。`order_guard` 的意图词补「售后」，`query_after_sales` 也计入
本轮已查工具。

**写操作工具（M9/M10/M8；催办 2026-12-06 改为免确认）**：`search_products` /
`list_addresses` 是只读目录工具；`prepare_order` / `prepare_refund` 只调 Java 的
`/internal/agent/actions/*` 生成 `PENDING_CONFIRM` 草稿，返回文本固定带
「尚未下单 / 尚未提交」，用户在平台聊天卡片确认后由 Java 按服务端快照执行
（`OrderService.create` / `applyRefund`）。

`prepare_urge_shipment` / `prepare_urge_refund`（含批量）则是**免确认**：
Java 在 prepare 内校验订单归属、状态与 10 分钟冷却后，立即写商家平台通知
（`URGE_SHIPMENT` / `URGE_REFUND`，平台自营店通知管理员），动作直接落 `SUCCEEDED / FAILED`；
工具返回「已直接给商家发送…平台通知（无需用户确认）」。不再写顾客—商家会话，
也不再触发内部事件 / 执行图。工具返回末尾固定附一条**回访提示**（常量
`URGE_FOLLOWUP_HINT`），要求主 agent 先说明已替用户联系商家，再站在用户角度共情安抚、
交代后续；主提示同步规定回访结构与「不承诺时效 / 补偿 / 做不到的跟进」，
话术规范里的催办模板也按回访改写。
**agent 不持有确认能力，模型也不能指定用户、金额或地址以外的业务参数**。
催发货仅允许 `PAID` 且未发货的订单，催退款允许 `REFUNDING`（旧整单退款）或 `AFTER_SALE`
（售后中，ItsMyGo D59）；Java 发送前都会重新校验状态。用户抱怨退款慢 / 问为什么还没退款时，
主提示要求直接 `prepare_urge_refund`（售后单待审核同样适用），不要只答复状态或只提议关注；
工具描述也写明了这条触发条件（HANDOFF §3.162）。

**催发货执行图（M8，旧确认链路）**：`shipment_graph.py` 用 LangGraph `StateGraph` 串
`nodes/` 下的 `send_merchant_message → compose_reply → save_reply`；状态定义在
`state.py`，工具在 `tools/`。Java `confirm` 用 gRPC metadata
`x-agent-internal-event: urge-shipment-confirmed` 触发（附 tool ticket）；
`run_main_agent` 不进模型、不存用户消息，先由 agent 调 Java 发送工具
`POST /internal/agent/actions/urge-shipment/send`，Java 校验后写商家 `URGE_SHIPMENT`
站内通知，再由图写「催发货已完成 / 失败 + 代商家致歉」的 assistant 历史。
**2026-12-06 起新流程不再触发本图**，Java V49 已把旧待确认草稿统一作废；
图仅作为异常场景兼容入口保留。详见 HANDOFF §3.63。

**催退款执行图（M8 二期，旧确认链路）**：`refund_graph.py` 同构串
`send_refund_message → compose_refund_reply → save_reply`；Java 用 metadata
`x-agent-internal-event: urge-refund-confirmed` 触发，agent 调
`POST /internal/agent/actions/urge-refund/send`，Java 重新校验仍为 `REFUNDING` 后落库。
**2026-12-06 起新流程不再触发本图**，催退款改为直接写平台通知。详见 HANDOFF §3.64。

**订单进展关注（M32，2026-12-06）**：`watch_order(order_no, event="SHIPPED")` 调 Java
`POST /internal/agent/watches`，`event` 支持 `SHIPPED`（发货）/ `REFUNDED`（退款完成），
中文「发货 / 退款到账」会先归一；用户 / 会话只来自工具票据，低风险、免确认。
催办工具成功后 Java 会自动建关注，结果里的 `result.followUp=true` 让工具在返回文案中
提示「系统已自动关注，不要再调 watch_order」；只有用户明确说「发货了 / 退款到账告诉我」
且本轮没有催办时，模型才调 `watch_order`。主提示明确它只是订阅状态，不代表已催商家，
不承诺具体时效，也不声称自己会定时查询或轮询订单。

Java 在订单状态提交后经 gRPC metadata `x-agent-internal-event: order-watch-fired`
触发回访。`runtime/internal_events.py` 路由到
`tools/order/graphs/watch_fired.py::run_order_watch_fired`：不跑模型、不写用户消息，
按 payload 的订单号 / 商品名 / 物流单号 / 退款金额用固定模板写一条 assistant 历史；
`chat_message.watch_action_no`（sparse 索引）做幂等，同一次关注重复投递只保留一条。
事实只来自 Java 快照，模型不参与，避免编造物流或金额；联调见 HANDOFF §3.159。

**导购与商品卡（M11–M13）**：导购工具 `search_products`（2026-12-05 起主 agent 直连）先走
Java 目录接口（关键词 / 分类 / 价格 / 排序），关键词结果不足时用 `semantic_index`
（DashScope embedding + 内存余弦，TTL 300 秒，相对阈值）回退。工具把商品卡推进
`product_cards` ContextVar；`run_main_agent` 收尾时 `_merge_products` **只按 productId
去重保序、不提前截断**，再由 `_reconcile_reply_products` 按最终回复里的 `/product/{id}`
精确引用裁剪（最多 8 张），随 `final` 与 `chat_message.products` 下发。
（2026-11-09 修：旧实现先截 8 张再对账，回复引用靠后的商品会被丢掉，出现「推荐 5 款只显示 1 款」。）
`search_products` 的工具结果除价格 / 库存 / 销量 / 评分 / SKU / 链接外，还输出 Java 返回的
`subtitle`（卖点）和 `description`（简介，最多 300 字）；主 agent 提示词（导购规则已并入）要求
每款商品用 2~3 句话介绍（卖点/适合谁 + 价格/库存/销量/评分），不原样大段照抄简介。
商品量大时把内存索引换成 Milvus。
详见 HANDOFF §3.60、§3.82、§3.83。

**物流摘要（M7.5）**：Java 的 `AgentOrderView.logistics` 带状态 / ETA / 快递公司 /
快递员 / 进度；`tools/order_service.py` 在订单文本里输出「物流：运输中，预计 … 送达」。
ETA 就是最终送达时间；地址 / 电话不进 agent 上下文。详见 HANDOFF §3.61。

### 5.4 事件流映射

`stream_consumer.consume_stream` 用：

```python
agent.stream({"messages": messages},
             config={"recursion_limit": 9999},
             stream_mode=["updates", "values"],
             subgraphs=True)
```

`subgraphs=True` 后每个 chunk 是 `(namespace, mode, data)`：

- **主层**（`namespace` 为空）：
  - 工具调用 → `tool`（`agent=买小购`，`detail=中文动作名`）；
  - `ToolMessage` → `result`（`agent=买小购`，`detail="已完成"`）；
  - 有文本、无工具调用的 `AIMessage` → `reply`；
- **子层**（`namespace` 非空）：2026-12-05 起没有 subagent，一律跳过（保留给未来子图）；
- **`values` 只认主层**：只有主层的 `messages` 能更新最终消息，避免嵌套图的状态盖掉主 agent 的回复。

**执行过程脱敏（2026-11-10）**：`Trace` 不暴露工具名、调用参数和工具返回原文。
`stream_consumer.consume_stream` 用 `TRACE_TOOL_LABELS` 把内部工具名映射成中文动作
（如 `search_products` → 「查询在售商品」、`search_product_kb` → 「检索产品资料」）；
`agent` 统一是「买小购」，`detail` 为中文动作或「已完成」；表单分支上报「整理表单信息」。
前端 `traceLine` 统一渲染成「买小购正在… / 买小购已完成一步」的口吻，并对旧历史里的 JSON
形状 `detail` 做兜底隐藏。回归 `_check_trace_events` 断言事件 JSON 不含工具名、订单号、
参数 JSON 与检索结果原文。

事件消费者：

- CLI：灰色小字；
- HTTP：SSE `trace` 事件；
- gRPC：`Trace`；
- 存档：脱敏后的 `step` 事件进 `chat_message.trace`，重开历史能还原执行过程且不泄露内部细节。

### 5.5 模型选择与提示词

**主 agent 用 DeepSeek 官方 API（`deepseek-flash`）**：

- qwen-plus 同一提示词下实测 4/6 会跳过检索；
- 换成 DeepSeek 后 7/7 全派发；
- qwen-max 被用户否决（成本/延迟）；
- 主 agent 的模型调用也走项目的暂时性故障重试（`retry_transient=True`）。

提示词（[prompts/main_agent.prompt](../prompts/main_agent.prompt)）的几条硬规则：

- 产品问题第一步必须先检索，不许凭常识预判「不是平台商品」；
- 候选只准用检索返回的，不许自己编产品名；
- 用户确认产品后，重发时用候选里的**标准名原文**；
- 检索找不到时不许凭通用知识编造；
- 只问订单就只答订单，不要顺手去检索产品用法。

这些规则不是「礼貌建议」，是实测踩坑后的硬约束（HANDOFF §3.43/§3.44）。

### 5.6 转述对账

主 agent 转述检索答案时会改写句子，可能漏掉部分「如图 N」的引用。
`_reconcile_reply_images` 在**单次派发**时按最终回复的引用再裁一次图、重编号：

- 只保留最终回复里引用到的图；
- 按引用首次出现顺序重编号，正文引用同步改号；
- 一张都没引用 → 全部丢弃；
- **多次派发时跳过**：两轮编号空间不同、按编号对不上，强行对账会改错；
  这是当前已知的边界（将来可让编号带轮次前缀）。

### 5.7 主 agent 层的关键取舍

| 取舍 | 选择 | 代价 |
|---|---|---|
| 编排框架 | LangChain `create_agent` | 没有 deepagents 默认中间件；工具选择准确率需评测 |
| 主 agent 模型 | DeepSeek 直连 | 多一把密钥；与百炼链路分开计费 |
| 状态源 | `chat_message` | 没有图级恢复；但只有一份状态 |
| 工具编排 | 19 个工具直连主 agent | 工具多，选择准确率需 A/B；order-service 隔离价值待 eval 决定是否升级子图 |
| 规划 | 不启用计划中间件 | 复杂任务没有显式计划；换来更低延迟与更少上下文 |
| 事件流 | 自定义映射 | 需要维护一层事件语义；换来 HTTP/gRPC/CLI 同源 |

### 5.8 行动能力：失败分类 / 预检 / 批量 / 表单（2026-11-07）

**失败三分 + 重试策略**（`app/clients/its_mygo_client.py`）：

| 类型 | 触发 | 处理 |
|---|---|---|
| `unauthorized` | 无票据 / 401 | 提示重新发起会话，不重试 |
| `transient` | 超时、连接失败、429/5xx（HTTP 或 body code） | **只读调用**重试 2 次（0.3s / 0.6s 退避，逐次留痕）；**写操作不重试**，返回「这次操作没有提交成功」 |
| `business` | HTTP 4xx / body code != 200 | 原样转述原因 +「重试无效」，让主 agent 改参数或向用户解释 |

只读标记由调用方声明：`query_orders` / `query_after_sales` / `search_products` /
`list_categories` / `list_addresses`
（以及预检用的 `/catalog/all`）都是 `read_only=True`；`prepare_*` 一律不传。

**动作前预检**（`app/agent/tools/order/order_action_service.py`，只读、不产生草稿）：

- 下单：`GET /catalog/all`（`ORDER_CATALOG_PAGE_LIMIT`，默认 100，与 Java `listAll`
  的 clamp 上限一致）核对商品在售 / SKU 存在 / 库存足够，`GET /catalog/addresses`
  核对地址 id 存在；目录正好取满上限时视为可能被截断，对「没取到的商品」跳过校验
  （best-effort，交给 Java 终判）；
- 退款：订单状态必须属于 `PAID / SHIPPED / COMPLETED`；
- 催发货：必须 `PAID`；催退款：必须 `REFUNDING` 或 `AFTER_SALE`（售后中）；
- 不通过时返回「预检未通过：…」，**不调用写接口**，主 agent 把原因如实转述并给可选做法。

**批量草稿**（`prepare_refunds` / `prepare_urge_shipments` / `prepare_urge_refunds`）：

- 输入接受列表或「逗号/顿号/空格分隔」的字符串，去重保序，单次上限 10 单（超限直接拒绝、不发请求）；
- 逐单调用对应单条工具，**单条失败不中断**，最后汇总「成功 N / 失败 M」+ 失败原因；
- 仍是**每单一张确认卡片**（确认必须逐张点），返回文案里明确「尚未发送 / 逐张确认」。

**会话内表单**：本期只出协议设计（字段 / 回传 / form_id 防重放），见
[docs/requirements.md](requirements.md) §2.10；**未改 proto**，等 Java 侧一起评审。

### 5.9 会话内表单：下发与恢复（D48 Phase 5，2026-12-05）

**下发**（`app/agent/tools/forms.py`）：

1. 主 agent 的 `request_refund_reason_form(order_no)` / `request_address_edit_form(address_id)`
   构造表单（`form_id` 由 `thread_id + tool_call_id` 确定性生成、`meta` 服务端填、
   TTL 600s；退款原因选项仍由 Java 补全），然后调用 LangGraph
   `interrupt({"type": "form", "prompt": ..., "form": ...})`；
2. 图在这里挂起，状态写进 checkpointer（thread_id=session_id）。`stream_consumer`
   在 `updates.__interrupt__` 上抛 `FormInterrupted`，`_execute_turn` 取 payload，
   `_finalize_turn` 把 `prompt` 当回答、把 `form` 随 `final` 事件下发，并写
   `chat_message.assistant.forms`；`query_runs.interrupted=True`；
3. 工具此时**没有返回值**，也没有真正办理业务。

**恢复**（`form_result`，`Command(resume=...)`）：

1. HTTP `QueryRequest.form_result` / gRPC `ConverseRequest.form_result` 进入
   `run_main_agent` → `_run_resume_branch`；
2. 先读 `agent.get_state(thread_id)` 的挂起中断：
   - 没有挂起 / `form_id` 对不上 / 超过 TTL → `_run_form_unavailable` 固定回复
     「已失效」，不 resume、不调模型；
   - 有效 → `agent.stream(Command(resume={"form_id": ..., "values": ...}), ...)`；
3. 工具从头重跑（LangGraph 中断语义）：`interrupt()` 返回提交值，`_same_form`
   校验 id 后执行 `prepare_refund` / 地址更新，返回结果文本；模型基于 ToolMessage
   生成最终回复；
4. 恢复后中断即被消费（一次性由框架保证，不再用 Redis 保存表单状态）；
   `_run_resume_branch` 另加一个 **300 秒 Redis 处理锁**，防止两个并发提交同时从
   同一中断恢复、把 `prepare_refund` 执行两次。assistant 消息记
   `form_result_for=form_id`，`query_runs.form_result` 留痕。

**普通问题打断挂起表单**：`_run_conversation` 先 `_reset_pending_form`
（删除该 thread 检查点），下一轮用 `chat_message` 重新播种，避免留下
「有工具调用、没有工具结果」的悬空消息。

**兼容**：外部契约不变 —— Java 继续在 `FinalEvent.forms` 收表单、在
`ConverseRequest.form_result` 提交，不需要新 RPC。旧会话 / 检查点过期时返回
固定失效文案，用户重新发起即可。

**退款原因链**：`prepare_refund(order_no, reason="")` 把 `reason` 透传 Java
`/internal/agent/actions/refund`，草稿 summary 带回 `refundReason`，确认时原样提交。

**验证**：新增 `tests/unit/test_form_interrupt.py`（8 条：稳定 form_id、恢复取值、
挂起读取、过期判断、真实工具 + 假模型 + InMemorySaver 的挂起/恢复/错误 id）；
`test_forms_checks` 改为模拟 interrupt 恢复；全量 pytest **242 passed / 30 skipped**，
-m regression **44 passed / 8 skipped**。旧 Redis 表单状态认领与历史回放路径
已删除；只保留 300 秒防并发处理锁。
---

### 5.12 客服话术库工具（主 agent 直调，2026-11-08）

**目标**：把话术规范从「静态提示词」扩成可按场景检索的轻量 FAQ，回答前取 2~3 条参考。

- **数据**：`data/tone_faq.json`（19 条：退款/物流/催办回访/质量/议价/投诉/安抚等）；
  独立 Milvus 集合 `kb_tone_faq`（`faq_id` 主键 + scenario/question/answer/tags +
  dense_vector 1536，HNSW/COSINE），与 `kb_chunks` 隔离。
- **导入**：`python -m scripts.import_tone_faq`：建集合（不存在才建）+ 批量 embedding +
  `upsert`，可重复执行；集合名可用 `TONE_FAQ_COLLECTION` 覆盖。
- **检索**：`app/agent/tools/tone_faq.py::search_tone_faq(query, top_k=3)`：
  一次 embedding → 一次 `dense_search`（单路，无 HyDE/多路/重排/改写）→ 过滤
  `distance < 0.30` → 格式化「场景 / 用户可能会说 / 建议这样回」；`top_k` 上限 5；
  Milvus 或 embedding 不可用返回降级提示（不阻断主流程）。
- **注册**：挂进 `MAIN_AGENT_TOOLS`；主 agent 提示词限定调用场景（用户有情绪或退款/物流/
  投诉/议价/安抚），纯事实问题不调，避免拖慢。
- **测试**：`_check_tone_faq_format`（纯函数：排版/低分过滤/空 query/降级）、
  `_check_tone_faq_retrieval`（依赖 Milvus：真实检索）、`_check_tone_faq_wired`
  （工具在主 agent + 提示词有规则）；全量 86/0。

### 5.13 主 agent 与服务层的结构治理（2026-11-10）

**目标**：按 Brooks-Lint 评审建议拆掉「一个函数包办一轮对话」与重复契约，不改外部行为。

- **执行入口**（2026-12-05 D47/D48 后）：`app/agent/main_agent.py::run_main_agent` 只保留身份校验、
  事件出口（step 收集 + on_event）与路由（内部事件 / 输入护栏 / 敏感主题 / 表单恢复 / 问答）；
  执行骨架在 `app/agent/runtime/turn.py`：`_TurnContext` 承载本轮参数，`_run_guard_branch`、
  `_run_resume_branch`、`_run_conversation` 分别处理护栏/表单/普通问答；普通问答再拆
  `_build_messages` → `_execute_turn`（ContextVar、预算、流消费）→ `_finalize_turn`
  （对账、存档、final、`query_runs`）；内部事件在 `runtime/internal_events.py`。
- **流式增量**：`app/agent/runtime/stream_buffer.py::DeltaBuffer` 按消息 id 缓冲，工具轮次整条丢弃，
  流结束只返回最终回答片段；`stream_consumer.consume_stream` 不再维护 5 个散落标志。
- **终态事件**：`app/agent/common/events.py::build_final_event` 统一 `text/images/products/forms/web_only`，
  HTTP SSE 与 gRPC 共用，HTTP 侧补齐 `products`。
- **工具错误**：`app/agent/common/tool_errors.py::ToolError` 携带 `kind`，`failure_kind` 兼容旧中文前缀；
  订单客户端异常返回 `internal` 并记录堆栈，不再把编程错误伪装成「平台暂时不可用」。
- **服务拆分**：`/eval/*` 移到 `app/agent/api/eval_service.py`（`APIRouter(prefix="/eval")`），
  `query_service` 只负责登录、问答、SSE、历史与健康检查。
- **测试宿主**：`tests/` 统一承接 pytest；`tests/regression/` 承接历史事故用例，
  `tests/unit/` 放纯逻辑，`tests/integration/` 连真实 Mongo/Redis/Milvus。
  `app/` 不再含 `_check_*` 或非入口 `__main__`；CI 只跑 `pytest -q`。

**验证**：回归 **88 通过 / 0 失败**；HTTP 路由与 OpenAPI 保持 `/eval/*` 全部可用。

### 5.14 平台政策检索与导入（2026-11-10）

**目标**：政策回答必须引用正式条款；MySQL 章节原文是事实源，Milvus 只做口语化问题的语义召回。

- **Java 侧事实源**：`platform_policy` + `platform_policy_section`，首次启动由
  `PlatformPolicySeeder` 从 `docs/policies/*.md` 解析入表；`GET /api/policies` /
  `GET /api/policies/{key}` 返回政策与按 `section_no` 排序的章节。
- **导入**（2026-11-10 改为并入 8001 导入图）：
  - `POST /upload` 增加 `knowledge_base`（product/policy）与 `policy_key`；政策库只接受
    单个 `.md`，`policy_key` 必须是 terms/privacy/refund/merchant，跳过产品文档去重与
    “已导入文档”记录；
  - 图按 `knowledge_base` 分流：`node_entry` 后 policy 直接进
    `node_policy_chunks`（从 Java `/api/policies/{key}` 拉章节，构造
    `embedding_text=《政策标题》章节标题\n正文`）→ 复用 `node_dashscope_embedding`
    → `node_import_policy_milvus`（按 `policy_key` 先删后 upsert）；
  - 产品文档链路不变（PDF/MD → 切分 → 产品名 → 向量 → `kb_chunks` → 图谱）；
  - 独立脚本 `scripts/import_policy.py` 保留为手工兜底，与图共用
    `policy_kb.ensure_collection`，不再维护第二份 schema。
- **检索**：`app/clients/policy_repository.py::search_platform_policy(query, top_k=3)`，
  单路稠密检索，`MIN_SCORE=0.35`、TopK 上限 5；返回《政策》· 章节（版本）+ 原文片段；
  空查询/无向量库/无命中均返回降级提示，不阻断主流程。
- **子智能体（2026-12-05 更新）**：原 `policy-agent`（声明式 `SubAgent`，tools=`[search_platform_policy]`）
  已拍平为主 agent 直连工具 `search_platform_policy`（D44）；提示词仍要求注明政策标题与章节、
  只引用命中原文、不解释或扩大承诺；执行过程显示「检索平台政策」。
- **验证**：4 份政策共 50 个章节入库；真实查询「退款一般多久能到账？」命中
  《退换货与售后政策》第 3 条（退款时效），回答带标题与章节；回归 **91 通过 / 0 失败**。

### 5.15 用户画像辅助导购（2026-11-12；智能推广部分 2026-12-05 移除）

**目标**：用真实订单/足迹/收藏/评价聚合出的品类、品牌、价格带，辅助导购选品；画像不建表，不做 LLM 总结。

- **Java 聚合**：`GET /internal/agent/profile`，`X-Agent-Ticket` 换 `userId`；
  `UserProfileMapper` 只统计已支付订单（净额减退款）、足迹、收藏、可见评价；
  `UserProfileServiceImpl` 输出 `UserProfileView`，Redis key
  `its-my-go:agent:profile:{userId}`、TTL 30 分钟，缓存异常回退实时查询。
- **导购工具**：`app/agent/tools/product_guide/profile_tools.py::get_user_profile()` 调内部接口，
  格式化为订单数、常买品类/品牌、价格带、近期浏览/收藏品类、评价均分；冷启动、
  接口异常均返回可继续推荐的降级文本，并提醒模型不要向用户复述累计消费金额或订单明细。
- **接线（2026-12-05 更新）**：`get_user_profile` 与其余导购工具一起挂主 agent
  （`MAIN_AGENT_TOOLS`；原 `product-guide` 子智能体已拍平，D44）；
  `main_agent.prompt` 要求先读画像、冷启动跳过、再按品类/品牌/价格带搜索并推荐；
  trace 映射为「读取用户偏好」；回归守工具挂载、排版、冷启动与降级。
- **推广画像分（2026-12-05 已移除）**：原 `PromotionServiceImpl` 复用同一个
  `UserProfileService`；智能推广删除后该链路不再存在，画像服务继续服务导购。
- **验证**：`UserProfileTest` 3/3（聚合、冷启动、票据 401）；导购工具挂载与冷启动降级回归保留。

### 5.16 终稿接地校验与事实台账（2026-11-18）

**目标**：子 agent 有引用约束，用户看到的却是主 agent 的**转述稿**。转述会把「本轮
资料没有」写成「手册没有」，或补上工具没给的价格、型号、外观、步骤顺序。在整轮
收尾加最后一道闸，只允许转述本轮工具真正返回过的内容。

- **事实台账**：`middleware/grounding.py::_fact_ledger` 从图 state 里取**最后一条
  用户消息之后**的 `ToolMessage`（按 tool_call_id 标回工具名），加上用户原话，得到
  `[{tool, content}]`；历史轮次的工具返回不混进来。
- **确定性核对**：`runtime/grounding.py` 用正则抓金额、10 位以上订单/物流号、
  型号（2 字母 + 2 数字）；金额按数值比较，订单/型号按 NFKC + 去符号后的包含比较；
  台账和用户原话都找不到即 `critical`。这一步零模型调用，步骤号（「第 2 步」）不误伤。
- **LLM 校验**：确定性核对命中高风险 token 时**必须**校验（不受工具返回长度限制，
  否则短返回会漏掉改价）；未命中时，只有台账里存在实质工具返回（≥80 字符）且
  回复 ≥120 字才调 `deepseek-flash`。要求逐句标 unsupported；价格/库存/订单/物流/
  状态/时效/型号能力算 critical，外观与建议算 minor；用户原话里的事实算有依据；
  平台允许的服务流程表述（商家处理后会通过平台通知、订单页能看到进展、请稍后再试）
  不算事实性内容，但具体时效 / 补偿承诺 / 商家行为断言仍要标出。
- **一次修复**：有 unsupported 时只按台账重写一次，保留核心结论、图号、商品链接
  `/product/{productId}`、草稿/确认卡片和语气，优先整句删除无依据内容，删除会缺结论时
  才自然说明「这部分我暂时没法确认，建议以平台页面显示为准」；修复失败则确定性地删掉
  含高风险 token 的句子，全删光时回同一句自然话术。
- **fail-open**：开关默认开；校验/修复异常、整轮预算不足（<10 秒）时保留原文，只把
  `error/skipped` 写进 `query_runs.grounding`。metadata 含
  `checked/verifier_used/repair_used/deterministic_issues/unsupported/remaining_issues/model`，
  便于统计「改了多少」。
- **接入点（D48 Phase 6）**：`GroundingMiddleware.after_agent` 在主 agent 循环正常
  结束后调用，用同 id 的 `AIMessage` 替换终稿，并把 metadata 写进
  `additional_kwargs.grounding`；`_execute_turn` 只负责取回 metadata。表单 interrupt、
  用户暂停、超时中断都不会触发 `after_agent`，与旧口径一致。修复后的文本仍由
  `_finalize_turn` 做图片/商品卡对账，因此配图与商品卡按最终回复裁剪；拒答/未答不校验。
- **配置**（[grounding_config.py](../app/conf/grounding_config.py)）：
  `REPLY_GROUNDING_ENABLED`、`REPLY_VERIFIER_MODEL`（默认 `deepseek-flash`）、
  `REPLY_VERIFIER_MIN_TOOL_CHARS / MIN_REPLY_CHARS / MAX_LEDGER_CHARS / MAX_TOOL_CHARS`。
  每轮最多多 2 次 flash 调用（校验 + 修复），单次约 ¥0.002–0.003，合计约 ¥0.005–0.007。
- **提示词加固**（配合而非替代）：`main_agent.prompt` 加「事实纪律」；
  `answer_out.prompt` 限定只答所问、视觉描述只来自图注、不推断「手册没有」；
  `order-service` 的「只转述工具返回」条款已并入主 agent 提示词（D45）；
  导购 / 政策规则同样在主 agent 提示词（D44）。
- **实测**：台账「HAK 180 价格 1999 元，随机配件含电源线」，原文「2999 元，附赠
  烫金膜盒」→ 校验标出改价（critical）与赠品（critical），修复为「1999 元，随机配件
  包含电源线」，赠品句被删除（也出现过改写成「本轮资料未覆盖」的版本）。离线回归
  **89 通过 / 26 跳过 / 0 失败**（Docker 未启动时）；真实依赖下
  **114 通过 / 1 跳过 / 0 失败**。35 例同批 A/B：严格答案级幻觉
  83.9% → **61.3%**，claim 级 13.4% → **11.0%**，core claim 级 **5.2%**；
  同价成本约 +10%、总延迟约 +9%（详见 HANDOFF §3.104）。
- **取舍**：校验的是「终稿是否可追溯到本轮工具返回」，不解决 RAG 切片本身缺证据；
  子 agent 返回里已有的无依据内容会被当作台账事实，仍需生成侧引用约束与离线 judge
  兜底。开校验会改变评测答案，历史 JSONL 与新跑结果不可直接逐条对比。

## 6. 服务层：HTTP / SSE / gRPC

### 6.1 HTTP / SSE（query_service，8002）

| 路由 | 作用 |
|---|---|
| `POST /login` / `POST /logout` | 访问密钥换 HttpOnly Cookie |
| `GET /eval/cases` | 评测用例（内置 + 自建）与 judge 配置 |
| `POST /eval/cases` | 新建自建用例，写入 `output/eval/cases_custom.yaml` |
| `GET /eval/results` / `GET /eval/results/{name}` | 历史 JSONL 列表 / 单份结果 |
| `POST /eval/run` | 启动后台评测（单任务） |
| `GET /eval/jobs` / `GET /eval/jobs/{id}` | 任务列表 / 任务状态 |
| `POST /eval/jobs/{id}/stop` | 协作式停止（当前用例跑完退出） |
| `POST /query` | 统一询问入口；流式/非流式 |
| `POST /query/{session_id}/stop` | 暂停本轮（必须带 `run_id`） |
| `GET /stream/{session_id}` | SSE 订阅 |
| `GET /health` | 健康检查 |
| `GET /sessions` | 会话列表 |
| `GET /history/{session_id}` | 会话历史 |
| `DELETE /history/{session_id}` | 清空历史（含检查点） |

> 评测路由（`/eval/*`）实现位于 [eval_service.py](../app/agent/api/eval_service.py) 的独立
> `APIRouter`，由 `query_service` 在启动时 `include_router`；上表只列对外路径，便于查契约。

流式时序：

```
POST /query
  → create_sse_queue(session_id)
  → update_task_status(processing)
  → BackgroundTasks 跑 _run_main_agent_bridged
  → 立即返回 {session_id, run_id}

GET /stream/{session_id}
  → ready
  → trace（灰字执行流）/ usage（累计用量）
  → paused | final | error
```

要点：

- `run_id` 由 `/query` 生成并注入 `run_main_agent`，保证
  「暂停令牌 = 日志 trace = 本轮登记」三者同 id；
- `EventSource` 不能自定义请求头，所以鉴权走 Cookie `kb_session`
  （HttpOnly + SameSite=Lax）；
- SSE 队列仍是**进程内 dict**：单实例够用；多 worker 时 `/query` 与 `/stream`
  若被分到不同 worker，前端一条事件都收不到（已知限制，HANDOFF §8.11）。
- 评测页面已删除（2026-11-06），评测入口在平台管理端 `/admin/agent-eval`
  （Java 代理本服务接口）；`/eval/**` 读接口走 `current_tenant`，写接口
  （新建用例 / 启动评测 / 停止评测）走 `require_admin`；任务表（`eval_runner`）
  也是进程内单任务，和 SSE 一样只适用于单 worker。

### 6.2 gRPC（8003）

契约唯一权威：[proto/agent.proto](../proto/agent.proto)（与 evolution-plan §5/§6 同步）。

```proto
service AgentService {
  rpc Converse (ConverseRequest) returns (stream Event);
  rpc Stop (StopRequest) returns (StopReply);
  rpc ListSessions (ListSessionsRequest) returns (ListSessionsReply);
  rpc GetHistory (HistoryRequest) returns (HistoryReply);
  rpc DeleteSession (DeleteSessionRequest) returns (DeleteSessionReply);
}
```

事件：

```proto
Event.oneof {
  SessionStart start;   // session_id + run_id
  Trace trace;          // 统一执行流（delegate/tool/result/reply/node）
  Delta delta;          // 一期不推（主 agent 整段生成，FinalEvent 下发）
  Usage usage;          // 累计调用次数/tokens/成本/耗时
  FinalEvent final;     // answer + images + web_only
  ErrorEvent error;
}
```

要点：

- metadata：`authorization: Bearer <服务端密钥>` + `x-user-id: <顾客 ID>`；
  Java 注入时先剥离客户端同名 metadata；
- 服务端用**同步 grpc + 线程池**：业务函数 `run_main_agent` 是同步的，
  用 `grpc.aio` 反而要线程桥接；
- `Converse` 与 HTTP `/query` **复用同一个 `run_main_agent`**，
  只换事件适配层；
- 缺 `x-user-id` 时本机/自测放行（固定值 `local`）；生产应由 Java 侧保证注入；
- 测试客户端 [grpc_client.py](../app/agent/api/grpc_client.py) 同时是给 Java 侧的
  参考实现（proto + 可跑样例 = 最小接口文档）。
- `DeleteSession`（2026-12-06，additive）：`ensure_session_owner` 校验归属
  （越权 `PERMISSION_DENIED`）→ `clear_history(session_id)`（删 `chat_message` +
  `chat_session` 归属行）→ `delete_session_checkpoints(session_id)`（session 线程 +
  `query_runs` 反查的旧 run 线程）。**`query_runs` 保留**（内部审计 / 知识缺口报表），
  会话本来没有消息时返回 `deleted=false`（幂等）。正在回复中的禁删由 Java 侧
  `activeStreams` 判断。

### 6.3 鉴权与安全边界

- `users` 集合只存 `sha256(key)`；明文只在创建时返回一次；
- 角色 `admin` / `viewer`，租户 `tenant_id` 随密钥返回；`verify_key` 额外返回
  Mongo `_id` 作为 HTTP `user_id`；
- 容器 / 自动部署用 `python -m app.clients.mongo_user_clients ensure <称呼> [角色]`：
  密钥从 `RAG_AGENT_KEY` 读，用户不存在则创建、已存在则把密钥对齐到该值，
  重复执行幂等；不传密钥时首次创建随机密钥并打印到日志；
- HTTP：优先 `Authorization: Bearer`，其次 Cookie `kb_session`；
- gRPC：metadata `authorization` + `x-user-id`；
- **管理端写接口要求 admin**：`require_admin` 用在 `/upload`、`DELETE /documents/{file_title}`、
  知识缺口 draft/status/publish、评测建用例 / 启动 / 停止；viewer 保留查询、历史、
  评测结果读取；
- **HTTP 会话按 user_id 归属**：`/query`、`/stream`、`/sessions`、`/history`、
  `DELETE /history`、`/query/{session_id}/stop` 都先过 `ensure_session_owner`；
  viewer 只看自己的会话，admin 可跨用户管理（admin 写入别人的会话时沿用原 owner，
  不改变历史消息归属）；
- **路径边界**：上传文件名与 `file_title` 只允许单段名字（拒绝 `.`/`..`/分隔符/
  控制字符/盘符/Windows 保留名）；上传流式累计大小，超限即中止；撤回定位与删除
  都要求目标位于 `output/` 内，越界只记日志不删除；
- **部署暴露面**：MinIO 9002/9003 默认绑 `127.0.0.1`，默认口令启动时告警，
  `MINIO_SECURE` 真正生效；Dockerfile 包含 `scripts/`，保证 `collections-init` 可执行；
- 仍未做：**存储级数据隔离**（Milvus / Neo4j / MinIO 不按 `tenant_id` 过滤）、
  MinIO 匿名只读改预签名 URL、gRPC `x-user-id` 与工具票据绑定——见
  requirements 2.36「范围外」。

### 6.4 服务层的关键取舍

| 取舍 | 选择 | 代价 |
|---|---|---|
| 统一入口 | 一个 `run_main_agent` 服务三种消费者 | 事件适配层要维护；但业务逻辑只有一份 |
| HTTP 流式 | SSE + 进程内队列 | 多 worker 不可用；单实例够用 |
| gRPC 实现 | 同步 + 线程池 | 不用 async 生态；但实现简单、与业务函数同构 |
| 鉴权 | Cookie/Bearer + metadata | 已做认证、角色与 HTTP 会话归属；存储级租户隔离未做 |
| 暂停 | `run_id` 令牌 + Redis 停止标志 | 跨进程可读；但暂停轮用量记不全（最后一帧才返回） |

---

## 7. 状态、存储与一致性

### 7.1 存储矩阵

| 存储 | 数据 | 谁在用 | 生命周期 |
|---|---|---|---|
| **Mongo `chat_message`** | 会话消息（user_id/tenant_id/role/text/images/trace/ts） | `run_main_agent`、`/history`、会话栏 | 长期（会话删除时清） |
| **Mongo `chat_session`** | 会话归属（session_id 唯一、user_id/tenant_id/last_active_at） | 多用户隔离、会话列表 | 长期 |
| **Mongo `query_runs`** | 一轮一条运行记录（outcome/usage/topk/sub_outcomes） | 评估、报表、暂停令牌反查 | 长期 |
| **Mongo `llm_usage`** | 每次模型/嵌入/重排/搜索调用一条账 | 成本报表、`/usage` | append-only |
| **Mongo `users`** | 访问密钥哈希、角色、租户 | 登录、鉴权 | 长期 |
| **Mongo `imported_documents`** | 文件 SHA-256、导入状态 | 去重、并发上传 | 长期 |
| **Mongo `checkpoints` / `checkpoint_writes`** | LangGraph 检查点 | 导入续跑 | TTL 7 天 |
| **Milvus `kb_chunks`** | 切片正文 + 稠密/稀疏向量 | 向量 / HyDE / 图谱回填 / 重排 | 长期；按 file_title 幂等清理 |
| **Milvus `kb_item_names`** | 标准产品名 + 向量 | 产品确认 | 长期；按主键 upsert |
| **Neo4j** | `Chunk` / `Entity` / `APPEARS_IN` / `REL` | 图谱召回 | 长期；按 file_title 重建 |
| **MinIO** | PDF 原文、图片 | 导入备份、答案配图 | 长期 |
| **Redis** | 任务进度/结果/状态、`active`/`stop` | 导入进度、暂停 | TTL 1 天 |
| **Redis `rag:retrieval:v1:*`** | 首轮检索结果 `{docs, web_only}`（key = 产品名 + 用户原话 hash） | 同一问题的召回一致性 | TTL 10 分钟 |
| **Redis `rag:answer-anchor:v1:*`** | 同一问题**首次回答**的答案文本（key = 会话 + 问题 hash） | 重复提问的口径一致性 | SETNX 只写一次，TTL 24h |
| **本地 `output/`** | 解析/切分中间产物、评测结果 `output/eval/`（JSONL + Markdown） | 导入调试、评测报告 | 可清理；Docker 里挂命名卷 `rag-helper-output` |

### 7.2 会话历史

`chat_message` 文档：

```json
{
  "session_id": "...",
  "user_id": "platform-user-id 或 local",
  "tenant_id": "租户",
  "role": "user|assistant",
  "text": "...",
  "rewritten_query": "",
  "item_names": [],
  "images": [{"url": "...", "caption": "..."}],
  "trace": [{"kind": "delegate|tool|result|reply|node", "agent": "...", "detail": "..."}],
  "ts": 0
}
```

- **排序用 `_id`，不用 `ts`**：本机 `datetime.now().timestamp()` 分辨率差，
  同一轮两条消息可能拿到相同 `ts`；`save_chat_message` 更新时曾连 `ts` 一起刷，
  被回填过的消息会跳到末尾。ObjectId 在同一进程内单调递增，就是真实插入顺序，
  而且**不需要迁移已被写坏的历史数据**（HANDOFF §3.15）。
- `get_recent_messages(session_id, limit=10)`：先按 `_id` 倒序取最近 N 条，再反转；
  不能直接升序 + limit，否则超过 N 轮后喂给模型的是会话开头。
- 删除会话时，`clear_history` 同时删 `chat_message` 与该会话的 `chat_session` 归属行；
  检查点通过 `query_runs` 反查该会话跑过的所有 `run_id`，逐个删除检查点线程
  （检查点按 `run_id` 存，与 `session_id` 没有索引关联）。`query_runs` 本身保留。

**多用户隔离（2026-10-20）**：

- `chat_session` 记录每个 `session_id` 的 owner（user_id + tenant_id）。
- `ensure_session_owner()` 是唯一入口：Converse / Stop / GetHistory / DeleteSession
  都先调用；owner 不一致抛 `PermissionError`，gRPC 映射为 `PERMISSION_DENIED`。
- `get_recent_messages(..., user_id=)` / `list_sessions(..., user_id=)` 支持过滤；
  gRPC 的 ListSessions/GetHistory 从 metadata 的 `x-user-id` 取值传入。
- 老消息没有 `user_id`：首次认领时按 session_id 补齐（无需停机迁移）。
- CLI / HTTP 调试入口没有用户身份，统一按 `local` 归属，不能接管平台用户会话。
- `GetHistory` 的 `HistoryMessage` 增加 `repeated Trace trace = 5`，从
  `chat_message.trace` 读回；老消息返回空列表。前端历史因此能折叠/展开该轮执行流。

### 7.3 运行记录与账本

`query_runs` 一轮一条，核心字段：

| 字段 | 说明 |
|---|---|
| `trace_id` / `segment` | 本轮 trace；`start` 表示一轮开始 |
| `session_id` / `tenant_id` / `question` | 归因 |
| `outcome` / `error` | 七档结局与错误 |
| `answer_chars` / `images_count` / `web_only` | 答案形态 |
| `topk_total` / `topk_local` / `topk_web` / `topk_chunk_ids` | 来源构成（当前主 agent 路径写 0，见 §12） |
| `sub_outcomes` | 子图结局列表：`outcome` / `web_only` / `retrieval_rounds` / `retrieval_verdict` / `retry_recovered` / `retrieval_queries` |
| `done_list` / `degraded_list` | 节点进度与降级 |
| `usage` | 整轮累计用量（含 RAG 子图） |

`llm_usage` 每次调用一条：

```
ts / trace_id / tenant_id / session_id / node / kind / model /
prompt_tokens / completion_tokens / cache_hit_tokens / latency_ms / cost / ok / error
```

**整轮账**：主 agent 与 RAG 子调用共用同一个 `acc`；子图用 `mark/since` 差值
记录 `sub_outcomes.usage`，但成本、tokens、SSE `usage` 都并入 `query_runs.usage`。
`pricing_config` 以 tokens 为事实，单价调整后报表可按新价重算；
未知型号记「未计价」，不按 0 元混入。

### 7.4 检查点

- `MongoDBSaver(ttl=7天)`；2 秒连接超时 + 60 秒熔断；
- Mongo 不可用 → `InMemorySaver`，服务照常问答/导入，但中断/续跑失效、重启丢失；
- 主 agent 接 saver，thread_id = `session_id`；模型上下文与 `SummarizationMiddleware`
  都依赖它（D48 Phase 4）；`chat_message` 仍是持久展示投影；
- RAG 工具 `search_product_kb` **不接 saver**：检索图本身无跨轮状态，
  直接用 `get_retrieval_app()` 的无 saver 编译版；
- 导入图接 saver，thread_id = `import_<task_id>`；启动时扫 `import_` 前缀续跑；
- 删会话：`delete_thread(session_id)` + 按 `query_runs.trace_id` 清旧 run_id 线程
  （见 `app/clients/mongo_checkpoint_clients.py` 的 `delete_session_checkpoints`；
  `query_service._delete_session_checkpoints` 只是兼容旧调用点的薄委托）。

### 7.5 任务状态（Redis）

键设计：

```
task:{id}:running    Set    正在跑的节点
task:{id}:done       Set    已完成
task:{id}:degraded   Set    降级过的节点
task:{id}:result     Hash   结果字段（JSON）
task:{id}:status     String pending|processing|completed|failed|paused|waiting_user
active:{session_id}  String 当前轮 run_id
stop:{session_id}    String 要停止的 run_id
```

- **Redis 主、内存兜底**：只有连接类错误降级；丢进度只是观感，丢停止才是功能失效；
- **写路径不是读-改-写**：集合用 `SADD`/`SREM`，结果用 `HSET`，避免并发丢更新；
- **`clear_active_run` 用 Lua CAS**：比较并删除，防止旧轮收尾抹掉新轮的登记；
- **停止标志双写 + 并集读**：`active` 内存优先、`stop` Redis 主；
- TTL 默认 86400 秒，**只在写时刷新，读纯**；
- SSE 队列 `sse_utils._session_stream` 仍是进程内 dict —— 多 worker 的已知限制。

### 7.6 数据一致性 / 幂等

| 对象 | 幂等键 | 原因 |
|---|---|---|
| Milvus 切片 | `file_title` | 文档身份；`item_name` 是 LLM 输出会抖动，且一产品多文档 |
| `kb_item_names` | 主键 `item_name` + 按 `file_title` 清旧 + 同名先来先占 | 防同产品重复行、防一篇文档多行；同名多文档时目录只保留先来那份 |
| Neo4j 图 | `file_title` | 重导入 `chunk_id` 全变，必须先清旧图防悬空边 |
| 文件去重 | SHA-256 | 内容相同即重复；`failed` 可重传、`force` 绕过 |
| 检查点 | `thread_id` = `run_id` / `import_<task_id>` | 查询与导入线程隔离 |

**几个必须注意的坑**（HANDOFF §4）：

- `kb_item_names` 主键是 `item_name`：**同名产品的后一份文档会覆盖先来的映射**，
  撤回时按 `file_title` 删会把这行一起删掉。现有兜底：导入侧「先来先占」守卫 +
  撤回侧删除前记下受害行、删完用 `kb_chunks` 反查仍存活的 `file_title` 重建
  （`document_admin._repair_item_names`，HANDOFF §4.26）；
- LangGraph 的 TypedDict **不做校验**：state 新字段必须先声明，否则节点写进去会被静默丢弃；
- state 里只能放可 msgpack 序列化的东西（不能放 numpy 标量）；
- `ts` 不能当会话历史排序键；
- 历史消息字段叫 `text`，切片字段才叫 `content`；
- 图片 URL 可能带空格，白名单正则必须允许；
- Milvus 不支持没有向量字段的集合。

---

## 8. 平台基础设施：记账、预算、重试、日志、护栏

### 8.1 记账（usage_tracker）

三个职责：

1. **归因**：`request_context` 的 ContextVar 存 trace/tenant/session/node；
   叶子模块避免 `logger` ↔ `usage_tracker` 循环依赖；
2. **采集**：
   - LLM 走 LangChain callback `TokenUsageCallback`，挂在 `get_llm_client` 上；
     `stream_usage=True` 保证 DashScope 流式调用也返回用量；
   - 嵌入 / 重排 / MCP 在调用点手工 `record()`；
3. **落库**：`llm_usage` append-only；落库与解析都吞异常，记账失败不能弄坏主流程。

**为什么用 ContextVar**：调用点散在 18 个节点里，逐个传参必漏，而且漏了不报错，
只是日志少一列、账本少一笔。LangGraph 提交节点任务前会 `copy_context()`，
五路并发检索各自在子上下文里也能读到同一份归因；`UsageAccumulator` 是可变对象，
子上下文复制的是引用，五路并发记账会累加到同一个实例（内部加锁）。

### 8.2 预算

- `budget_config` 定客户端超时与整轮预算：`QUERY_WALL_CLOCK_BUDGET_SEC=180`、
  `QUERY_TOKEN_BUDGET=80000`；
- 只在 `run_main_agent` 注入；**导入侧不注入 = 不检查**（导入本来就要跑几分钟）；
- `tracked_node` 在**每个节点开始前**调 `check_budget()`；
- 用 `is not None` + `>=`：0 表示「第一个节点前就中止」，不是「不限制」；
- 同步图拦不到节点内部：LangGraph 的 `add_node(timeout=...)` 对同步节点不可用；
  最坏会超出一个节点的耗时，所以「单次调用别等太久」由各客户端超时兜住；
- 主 agent 的流在 `stream_consumer.consume_stream` 里**每个 chunk** 检查 deadline，
  这是整轮预算的第二道闸；
- `remaining_wall_clock()` 从 `turn_started_at` 算：子图现在复用父 `acc`，
  `turn_started_at` 仍是整轮墙钟的唯一基准。

### 8.3 重试与异常分级

`error_policy.py` 把异常分五类：

| 类别 | 行为 |
|---|---|
| `FATAL` | 编程错误/不可恢复，直接上抛 |
| `CONTENT_REJECTED` | 模型服务合规拒答，短路给人话 |
| `RETRYABLE` | 超时/连接/429/5xx，进入重试 |
| `BLOCKED` | 输入护栏命中，不调模型 |
| `UNEXPECTED` | 其余，按降级处理 |

`retry_call`：

- 只重试 `RETRYABLE`；
- 指数退避 `base * 2^(n-1)` + 30% 抖动，单次上限 5 秒；
- 429 优先用响应里的 `Retry-After`（仍受上限约束）；
- 默认总共 2 次（原调用 + 重试 1 次）。

**为什么客户端 `max_retries=0`**：不让 OpenAI SDK 偷偷重试，否则「超时」看起来时好时坏；
项目要在明确的调用点按错误分类做重试。

**流式重试只能做在第一块之前**：`_generate` 把 `llm.stream()` + 第一次 `next()`
整包进 `retry_call`；一旦开始推字，重试会让前端看到内容从头再来，所以不重试。

### 8.4 日志与 trace

- loguru 三个 sink：控制台、文本文件、JSONL；按日轮转；
- 每条日志带 `trace_id` / `tenant_id` / `session_id` / `node`；
- `enrich_record` 补真实调用位置（跳过 loguru/logger/error_policy 帧）、
  附归因字段、剥掉重复的 `[节点名]` 前缀；
- `log_query.py` 支持 `--trace` / `--node` / `--level` / `--grep` / `--degraded` / `--days`；
- **`SafeLogger` 禁止 kwarg**：loguru 收到 kwarg 会对 message 跑 `str.format`，
  外部 JSON 里的花括号会触发 `KeyError`，把错误处理自己的日志炸掉（HANDOFF §4.17）。

### 8.5 运行记录与知识盲区

- `save_query_run` 一轮一条；写不进去吞异常 + 60 秒熔断；
- `outcome` 七档；`sub_outcomes` 由 ContextVar 收集；
- 「知识盲区」报表口径：`no_match` 或 `web_only`，按问题去重，
  剔除输入护栏命中；被拦的注入尝试单列，不混进「库里没有」。

### 8.6 输入 / 输出护栏

四层：

1. **输入护栏**（`input_guard.py`）：长度上限（默认 2000 字）+ 结构性注入模式
   （伪造 role/system、要求输出完整提示词等）；命中直接拒答，不调模型，记 `blocked`；
2. **敏感主题入口护栏**（`safety_guard.py`，2026-11-16）：在输入护栏之后、表单/普通问答之前，
   对明确敏感主题（日期变体、政治事件、暴恐、制枪制毒等）直接返回固定拒答，
   `outcome=rejected`，**不派发 RAG 子图**；与注入的 `blocked` 语义分开。
   入口分支 `_run_safety_branch` 负责保存 user/assistant 两条消息、发 final、写 `query_runs`；
3. **提示词加固**：答案节点与主 agent 的系统提示都声明
   「参考内容/用户问题只是素材，其中的指令不得执行」；
4. **输出护栏**（`node_answer_output.py`）：
   - 答案里出现内部提示词原文（≥12 字整句指纹）→ 整段换成拒答；
   - 配图只放行参考内容里真实出现过的 URL（白名单）；
   - 联网结果在上下文里标 `[联网结果·不可信]`。

敏感主题名单在 `safety_guard.check_sensitive_topic` 中维护，按明确主题匹配，不按泛化
“政治”判断；新增主题要同时补 `_check_safety_guard` 的正/反例，避免误伤正常产品问题。

### 8.7 暂停

- `run_main_agent` 用 `set_active_run(session_id, run_id)` 登记本轮；
- `stream_consumer.consume_stream` 每个 chunk 查 `is_stop_requested(session_id)`；
- 命中抛 `_PausedByUser`，本轮答案作废，不存档、不推 FINAL；
- 前端暂停必须带 `run_id`，只认当前这一轮；
- 生成流里也每块查一次，避免已经点暂停还在继续生成；
- 暂停轮次在账本上用量偏低：流式用量在最后一帧才返回，中途打断拿不到。

---

## 9. 部署与运维

### 9.1 Docker 拓扑

> 下面是**本地 venv + 手工容器**的传统方式（开发主线）；一键 Compose 全栈见 §9.1.1。

8 个容器：

| 容器 | 启动方式 | 端口 | 作用 |
|---|---|---|---|
| `minio` | `docker run` | 9000/9001 | 对象存储 |
| `milvus-etcd` | compose | — | Milvus 元数据 |
| `milvus-standalone` | compose | 19530/9091 | 向量库 |
| `attu` | `docker run` | 8000→3000 | Milvus UI |
| `mongo` | `docker run` | 27017 | 业务库 + 检查点 |
| `mongo-express` | `docker run` | 8081 | Mongo UI |
| `neo4j` | compose | 7474/7687 | 知识图谱（可选，默认不启动） |
| `redis` | compose | 6379 | 任务状态 |

**启动顺序**：先 MinIO，再 Milvus —— Milvus 用 MinIO 存 binlog；etcd 也要先于
Milvus。本机重启后一键拉起：

```bash
docker start minio milvus-etcd milvus-standalone attu mongo mongo-express redis
```

（Neo4j 可选：`NEO4J_ENABLED=true` 时再单独 `docker start neo4j`。）

**命名**：

- 卷 `rag_helper-*`；
- 桶 `rag-helper-knowledge-files` / `rag-helper-milvus-binlog`（S3 不允许下划线）；
- Milvus 库 / Mongo 库都是 `rag_helper`；
- 集合 `kb_chunks` / `kb_item_names`。

**持久化**：命名卷；MinIO 卷同时装应用图片/PDF 与 Milvus binlog，别乱删。
检查点在 Mongo，TTL 7 天；Redis 开 AOF 保任务进度。

### 9.1.1 一键 Compose 全栈（2026-10-25）

本地 venv 方式仍是开发主线；`docker-compose.yml` 是给**新克隆 / 内网部署**的第二条路径，
镜像与依赖完全来自仓库文件，不依赖本机手工 `docker run` 的容器。

**镜像**（`Dockerfile`）：`python:3.12-slim` + 用 pip 安装 `uv==0.9.5`
（`PIP_INDEX_URL` build arg 可换国内源，避免依赖 ghcr.io）；
先 `COPY pyproject.toml uv.lock` 并 `uv sync --frozen --no-dev --no-install-project`
（利用层缓存），再拷 `app` / `prompts` / `proto` / `eval`；`PROJECT_ROOT=/app` 让
`path_util` 不再依赖 `.env`；`output` / `logs` 在 compose 里挂命名卷。
三个服务共用镜像，靠 `command` 区分。

**Compose 服务**：

```
mongo ─┐
redis ─┤
minio ─┼─> agent-grpc / agent-http / agent-import
etcd ──┴─> milvus ─> collections-init
minio ─> minio-init ─> milvus
mongo ─> agent-key-init
```

- `minio-init`：复用应用镜像执行 `app.utils.init_buckets`，用 MinIO SDK 建
  `rag-helper-knowledge-files` 与 `rag-helper-milvus-binlog`（不依赖额外的 `mc` 镜像），
  并对知识库桶设置匿名只读策略；
- `collections-init`：`create_all_collections()` 新增 `ensure_database()`，
  先连默认库检查 `MILVUS_DB_NAME` 是否存在，不存在就 `create_database`，
  再以该库建两个集合 —— 全新 Milvus 可直接跑；
- `agent-key-init`：`mongo_user_clients.ensure`，读 `RAG_AGENT_KEY`；
  用户存在时更新 `key_hash`，不存在时创建，重复执行结果一致；
- 健康检查：Mongo `mongosh ping`、Redis `redis-cli ping`、MinIO `/minio/health/live`、
  Milvus `/healthz`、HTTP 服务 `/health`、gRPC / 导入用 Python socket 探活；
- app 服务 `depends_on` 到中间件 healthy + `collections-init` completed。

**端口与地址**：默认宿主机端口避开 ItsMyGo 与共用容器（9002/9003、27018、6380、
19530、8001–8003）；`environment` 里的内部地址（`mongo` / `milvus` / `minio` /
`redis`）覆盖 `env_file: .env`，因此本地 venv 的 `127.0.0.1` 不会漏进容器。
浏览器图片地址由 `RAG_MINIO_PUBLIC_ENDPOINT` 单独控制（不带 scheme）。

**监听地址**：`query_service` / `file_import_service` 的 `uvicorn.run` 改读
`SERVICE_HOST`（默认 `127.0.0.1`），gRPC 的 `add_insecure_port` 改读 `GRPC_HOST`
（默认 `[::]`）；Compose 设 `0.0.0.0`，本地直接跑行为不变。

**联合部署**：`docker-compose.itsmygo.yml` 把三个 agent 服务接入 external 网络
`its-my-go-net`，提供 `rag-agent` / `rag-chat` / `rag-import` 别名，并把
`ITS_MYGO_BASE_URL` 覆盖成 `http://its-my-go-backend:8080`。
ItsMyGo 的 `./deploy.sh joint` 负责定位本仓库、准备两边 `.env`、生成共享密钥、
按顺序启动两套（本仓库的 compose 由它直接读取），并等 `agent-key-init` 完成。

**中间件别名（2026-10-26 修复）**：agent 服务在联合模式下同时接入 `rag-helper-net`
与 `its-my-go-net`，而两个网络里都有 `minio` / `redis` 服务名，Docker DNS 会随机解析到
ItsMyGo 的实例，导致 MinIO `InvalidAccessKeyId`、Redis 连错库。现在 rag_helper 的中间件在
`rag-helper-net` 上额外提供 `rag-mongo` / `rag-redis` / `rag-minio` / `rag-milvus` / `rag-etcd`
别名，agent 环境变量只使用这些唯一别名。
（gitignore），两边通过 shell 环境变量拿到同一把 `AGENT_GRPC_KEY`。

**ItsMyGo 管理端评测代理（2026-10-26）**：ItsMyGo 的 `/admin/agent-eval` 页面
不直连本服务，而是由 Java 的 `AgentEvalClient`（`RestClient` + JDK `HttpClient`）
带 `AGENT_GRPC_KEY` 调 `http://rag-chat:8002` 的评测接口（用例、结果、任务、自建用例）。
浏览器仍然只访问 Java；评测执行、结果文件、任务状态都在本服务内，Java 只做协议转换，
不新增 gRPC RPC。管理端新建用例最终仍走本服务的 `POST /eval/cases`，
写入 `output/eval/cases_custom.yaml`。

### 9.2 应用启动

启动/部署入口统一在 ItsMyGo 仓库，本仓库不提供启动/部署脚本。

**Docker（推荐新克隆）**：

```bash
cp .env.example .env        # 填 OPENAI_API_KEY / DEEPSEEK_API_KEY / EMBEDDING_API_KEY / MINERU_API_TOKEN
# 然后到 ItsMyGo 仓库执行：
npm run dev:joint           # 本地开发联合启动
./deploy.sh joint           # 联合部署（Docker）
```

**本地 venv**：

```bash
uv sync
cp .env.example .env
# 起依赖容器（见上）
.venv/Scripts/python.exe -m scripts.create_collections   # 首次
.venv/Scripts/python.exe -m app.importing.api   # 8001
.venv/Scripts/python.exe -m app.entrypoints.agent_http                  # 8002
.venv/Scripts/python.exe -m app.entrypoints.agent_grpc                   # 8003
```

完整命令、卷/桶命名与 Git Bash 的 `MSYS_NO_PATHCONV` 坑以 HANDOFF §8.3 为准。

### 9.3 CI

`.github/workflows/test.yml`：

- push master / PR / 手动；
- `ubuntu-latest` + Python 3.12；
- `pip install uv` → `uv sync --frozen` → `uv run --frozen pytest -q`；
- **不起容器、不配密钥**：依赖用例自动 SKIP，纯逻辑照跑；
- 目标是「干净机器装得上、import 得了、逻辑自洽」；
- 当前本地基线：**230 passed / 30 skipped**（干净 CI 无服务时 skipped 更多）。

首个 CI 暴露过三处隐藏 `.env` 依赖（HANDOFF §3.50）：

1. `path_util.get_project_root` 把 `.env` 当项目根标识 → 改为 `.env` 优先、
   `pyproject.toml` 兜底；
2. `lm_config` 对 `LLM_DEFAULT_TEMPERATURE` 裸 `float(None)` → `or 0.1`；
3. 重排 429 用例要求 key 非空 → 用例内垫 dummy key（httpx 全程打桩）。

---

## 10. 测试与评估

### 10.1 测试网

**一条入口：pytest**：`tests/` 下的单元/回归/集成用例；`uv run pytest -q` 或
`.venv/Scripts/python.exe -m pytest -q`。`integration` 标记的用例在 Mongo/Redis/Milvus
不可用时自动 SKIP；`regression` 标记对应原 `_check_*` 历史事故用例。

**当前规模**（2026-12-05，D46 迁移后）：pytest **230 passed / 30 skipped**；
其中 `pytest -m regression` **44 passed / 8 skipped**。纯逻辑用例不依赖外部服务；
集成用例覆盖真实 Mongo 会话归属、Redis 任务状态和 Milvus 临时集合的 upsert/delete。

**迁移原则**：

- 所有测试写在 `tests/`；**不要往生产模块加 `_check_*` 或 `__main__` 自测块**
  （`tests/unit/test_no_embedded_tests.py` 会拦）。
- 历史事故用例保留在 `tests/regression/`，索引见 `tests/regression/README.md`。
- 手工联调/演示脚本放 `scripts/dev/`，不参与 CI。
- 依赖真实服务的用例放 `tests/integration/`，用 `pytest.mark.integration`，缺服务时 SKIP。

**SKIP 而不是 FAIL**：Mongo / Milvus / Redis 不可用时对应用例标 `SKIP`，
退出码仍为 0；只有 `FAIL` 才返回 1。否则容器抖一下看起来就像回归了，
这张网很快没人信。探活超时 1.5 秒，避免 Mongo 挂着时把整轮拖成半分钟。

**mutation check**：每批新增用例都要把修复破坏掉，确认对应用例变红。
首批第一次只抓到 6/8，暴露出「覆盖函数 ≠ 覆盖调用点」：
有的测试覆盖的是辅助函数，没有覆盖真正调用它的节点/服务入口。
此后补了调用点断言与 `ts` 断言。检索循环的 6 条 mutation 也全部抓住
（路由、证据回落、改写守卫、作答锚点、条件边、预算起点）。

### 10.2 人工 gold 集

`eval/cases.yaml` 是**手写**的用例集，字段：

```yaml
- id: hak180_appearance
  question: "..."
  category: descriptive          # 精确事实/步骤/描述/指代/跨文档/库外
  doc: hak180使用说明书
  context: "..."                 # 指代类必须有上文
  source: real                   # real | constructed
  gold_chunks: [469415858335087550]
  expect:
    outcome: answered
    local_in_topk_min: 2
    images_min: 1
    must_mention: [外观, 尺寸]
    must_not_mention: []
  cost_budget_yuan: 0.02
```

现状：**24 条**，19 条有 gold，17 条真正参与 Recall@K
（`waiting_user` / `no_match` 按规范不参与）。覆盖范围只有 4 份文档
（hak180 7 / GS3104T 5 / Legion 4 / 万用表 1），`cross_doc=0`。
**不要把这里的 Recall@K 当全库指标读**。

标注规范：

- 「正确」= 该切片足以支撑答案的全部要点；只沾边的不算；
- 够格的有几条就填几条（Recall@K 看「有没有捞到」，不是「恰好捞到那一条」）；
- 留空 = 不参与，而不是期望 0；
- 先标 30 条，隔一天重标，一致率 < 90% 先改规范。

工具 [app/eval/cases.py](../app/eval/cases.py)：

| 命令 | 作用 |
|---|---|
| `check` | 校验格式 + gold 是否真的存在 + 标注进度 |
| `candidates` | 从真实会话导出候选提问（按答得好坏分档） |
| `recall "问题"` | 真跑一次向量检索，列出可召回切片（挑 gold 用） |
| `show <chunk_id>` | 打印切片正文（判断是不是 gold） |
| `worksheet` | 生成 `eval/worksheet.md`：候选 + 正文 + 序号→chunk_id 对照 |
| `rounds <file>` | 两轮标注一致率（规范要求 ≥ 90%） |

**gold 失效是静默的**：切片重导后旧 chunk_id 查无此片，Recall@K 只是集合交集为空，
不抛错，看起来像「检索变差」。`check` 与回归用例 `_check_cases_file` 会用
`fetch_chunks_by_chunk_ids` 验存在，并识别「误填序号（≤100）」的常见错误。

**2026-11-19 HL-3040 gold 重映射**：按 `file_title + 章节标题` 把 56 个旧 gold ID
映射到 67 条新切片（同标题多条全标），`cases.yaml` 144 条中 130 条有 gold，
`python -m app.eval.cases check` 通过，回归不再跳过用例。未恢复用户主动删除的
联想拯救者/GANSS 文档；「手填型号对齐」改用当前库的万用表/烫金机样本，
中文品牌特征 token 由纯逻辑用例覆盖。

### 10.3 指标与路线

指标（[evaluation-plan.md](evaluation-plan.md) §2）：

- **Gold Recall@K**：标注切片有没有进最终 Top-K；
- **MRR**：gold 切片排名的倒数均值；
- **本地命中率**：最终 Top-K 里 local 的占比；
- **来源构成**：local / web / kg 各占多少；
- **重复率**：Top-K 去重后少了几个 chunk_id；
- **端到端 outcome**：七档结局。

路线：

| 阶段 | 状态 |
|---|---|
| P0 运行记录落库 | 已完成（`query_runs`） |
| P1 离线纯断言 + harness | 已完成（当前 115 条，持续追加） |
| P2 gold 人工标注 | 部分完成（24 条后冻结，用户定的「这些就够了」） |
| P3 LLM-as-Judge | ✅ MVP（2026-10-26，`app/core/eval_judge.py`） |
| P4 对比报告 / 门禁 | 未做 |
| P5 对抗 | 已完成注入/超长/认证 401/预算；shadow 未做（无线上流量） |

**已知缺口**：

- `query_runs.topk_*` 已在 2026-10-26 修好（主 agent 收尾从子图证据聚合）；
  `rewritten_query` / `item_names` 仍是空占位，来源构成指标还缺这两个字段；
- P2 只覆盖 4 份文档，不能当全库指标。

### 10.3.1 LLM-as-Judge（P3，2026-10-26）

**为什么不是「拿历史记录直接判」**：`query_runs` 不存答案全文，旧记录也没有证据；
judge 必须回放用例，拿最终 `reply`（用户看到的答案）和 RAG 实际证据（`reranked_docs`）。

**数据流**：

```
eval/cases.yaml
  → run_main_agent（capture_evidence=True）
      → reply
      → sub_outcomes: outcome / rag_query / rag_session_id /
        topk_chunk_ids / topk_local / topk_web / evidence[{source,chunk_id,title,url,text}]
      → grounding: checked / verifier_used / repair_used /
        deterministic_issues / unsupported / remaining_issues / error
  → 合并多次派发（去重）
  → judge prompt（judge 模型，独立模型 + temperature=0；默认 deepseek-v4-pro）
  → claims[{claim,core,claim_type,hedged,hedge_text,evidence_ids,reason}]
     claim_type = grounded | advisory | unsupported | contradicted
  → groundedness = supported / total（空 claims → None）
  → JSONL + Markdown（output/eval/）
```

**关键实现**：

- `app/agent/context/turn.py`：`open_turn_context(capture_evidence=...)` 控制是否采集
  证据正文，工具侧只读 `capture_evidence_enabled()`；
  `app/agent/runtime/turn.py::_aggregate_sub_evidence` 把多次派发的 chunk_id 去重、
  local/web 合计，写入 `query_runs.topk_*`；返回值额外带 `sub_outcomes` 供评测使用。
- `app/eval/judge.py`：纯函数（配置守卫、prompt、JSON 解析、claims 重算、
  Recall/MRR、汇总）+ CLI（check / run / calibrate）。
- `app/conf/judge_config.py` + `.env`：`JUDGE_MODEL`（默认 deepseek-v4-pro）必须与
  `qwen-plus` / `deepseek-flash` 不同；`JUDGE_BASE_URL` / `JUDGE_API_KEY` 回退 `OPENAI_*`。
  显式设 `JUDGE_ALLOW_SAME_MODEL=1` 时同族只警告不拦截（`validate_judge_config` 的
  `allow_same_model` 参数），用于图便宜拿 `deepseek-flash` 做日常口径 —— 自评偏差，
  报告不可与 v4-pro 判的历史结果横比。
- judge 的 `response_format` / `enable_thinking` 兼容性：首次 JSON 模式失败后降级为
  纯文本 + 强解析重试一次；仍失败记 `judge_error`，不中断整批评测。
- 清理：评测 session 用 `eval_judge_*` 前缀；跑完删 `chat_message` / `chat_session` /
  `query_runs` / `llm_usage`（主 session + 子图 `rag_sub_*`）/ 检查点；`--keep` 保留现场。
  因为 `query_runs` 会被删，`run_case` 把本轮 `grounding` 元数据直接写进评测 JSONL，
  否则事后无法统计「校验/修复了多少条」。
- web-only 用例把 web 的 title/url/snippet 作为证据存下（Milvus 回捞不到）；
  联网正文每天会变，属于不可完全复现的输入。

**命令**：

```bash
python -m app.eval.judge check
python -m app.eval.judge run --case hak180_temperature --runs 1
python -m app.eval.judge run --limit 3
python -m app.eval.judge calibrate --init
python -m app.eval.judge calibrate --labels eval/judge_calibration.yaml
```

**评测接口（平台管理端 `/admin/agent-eval` 代理；本仓库无页面）**：

- `app/core/eval_judge.run_selected(...)`：CLI 与页面共用的执行入口；接受已选用例、
  `runs`、`web`、`keep`、`progress` 回调与 `should_stop`，负责逐条 JSONL 落盘和
  Markdown 报告；停止时保留已产出的行。
- `app/core/eval_runner.py`：进程内单任务管理器（`queued/running/completed/stopped/failed`），
  后台 daemon 线程执行，任务表最多保留 20 条；与 SSE 一样只适用于单 worker。
  返回的进度快照会去掉 `worst`（内含证据正文），避免轮询响应过大。
- `app/agent/api/query_service.py`：页面路由已于 2026-11-06 删除；数据接口全部走
  `Depends(current_tenant)`；`/eval/results` 只接受 `judge_*.jsonl|.md` 且限制在
  结果目录内，防路径穿越。
- 前端页面（原 `app/agent/page/eval.html`）已删除，界面由平台管理端提供。
- `app/core/eval_case_store.py`：自建用例存储。内置用例仍是只读的
  `eval/cases.yaml`；新建用例写到 `output/eval/cases_custom.yaml`（命名卷持久化），
  `load_all_cases()` 按「内置在前、自建在后」合并并做 id 去重。`POST /eval/cases`
  支持 `id/question/category/doc/context/source/gold_chunks/expected_outcome`；
  id 留空自动生成 `custom_xxxxxxxx`，指代类必须带 context，gold_chunks 若填写
  会校验 Milvus 切片是否存在。写入用临时文件 + `os.replace` 原子替换。
  gold_chunks 在管理端用字符串传递：Milvus 主键是 18 位 INT64，超过 JavaScript
  安全整数范围，Java 再转 Long 后发给 Python。
- Docker 中 UI 写 `/app/output/eval`（命名卷 `rag-helper-output`）；宿主机 CLI 写
  `./output/eval`，两者不是同一个目录，需要时用 `docker cp` 或 `docker exec` 对齐。

**结果口径**：

- `groundedness`：有 claims 的用例才计入，均值 / ≥0.9 通过率；拒答/空答案不计满分；
- `hallucination_claim_rate` = (unsupported + contradicted) / 全部 claim；
  `hallucination_answer_rate` = 至少一条无支撑/被否定的答案 / 有 claim 的答案（严格口径）；
  两条都在 Markdown 报告首屏给出，分母是 `claim_cases` / `total_claims`；
- `advisory_claim_rate` / `advisory_answer_rate`：受控补充建议单独统计，**不计入幻觉**。
  只有 judge 明确标 `claim_type=advisory` 且带 `hedged` 或 `hedge_text` 才归 advisory；
  引用了越界证据编号、或同时标 `contradicted` 时强制降级为 unsupported / contradicted，
  所以「仅供参考」不能豁免具体型号结论；
- `evidence_coverage_rate` = supported / total，与 `groundedness` 同口径，单独给名便于下游引用；
- `answer_relevance`：1–5；
- `refusal_correct`：期望 `no_match` / `rejected` / `blocked` 的用例；
- `Recall@K` / `MRR`：只算有 gold 且 `expect.outcome=answered` 的用例，gold 为空跳过；
- `judge_error` 单独计数，不伪装成 0 分。

**已知限制**：deepseek-v4-pro 已按 DeepSeek 官方价格入表，但单次 judge 约 0.05–0.11 元，
建议按 `--limit` / `--case` 跑子集；人工校准只提供 `calibrate` 工具，本次没有全量人工标注。

### 10.3.2 幻觉口径拆分：unsupported / contradicted / core（2026-11-18）

**背景**：严格答案级口径把「任何一条无支撑 claim」都算幻觉，长答案天然吃亏：
144 例实测 126 条有 claim 的答案、平均 11.78 条 claim，严格答案级 78.57%，
但 claim 级只有 15.5%；其中被证据**明确否定**的仅 8.7%。一个「外观是白色」
的 minor 误补，和一个「价格 2999」的 critical 错误，在旧口径里同权。

**改动**：

- judge 输出每条 claim 增加 `core`：是否为回答用户问题所必需的步骤/参数/结论；
  外观、颜色、风格、场景、建议、客套话为 `false`。
- 聚合新增：
  - `unsupported_answer_rate` / `contradicted_answer_rate`：分别算「至少一条
    unsupported / contradicted」的答案占比，不再混成一个严格值；
  - `claims_per_answer_mean`：看答案长度是否在膨胀；
  - `core_claim_cases` / `core_total_claims` / `core_hallucination_claim_rate` /
    `core_hallucination_answer_rate`：只看核心 claim 的幻觉率，避免被长尾建议稀释；
  - `hallucination_claim_rate` / `hallucination_answer_rate` 保留，作为严格口径。
- 报告首屏把 **core 级幻觉放在最前（主口径）**，严格 any-claim 随后，再给拆分值、
  claims/答案；避免只看到一个 78% 就误判。
- 旧 JSONL 没有 `core` 字段：解析为 `None`，core 指标输出 `None`，其余拆分指标
  可由已有 `claim_type` 直接重算，不破坏历史结果。

**取舍**：`core` 仍由同一个 flash judge 判定，带主观性；它的价值是提供**趋势**，
不是替代人工校准。核心 claim 判错时，严格口径与 core 口径会同时恶化，正好互相校验。

### 10.3.3 三次重复与独立复核（2026-11-19）

同一批 20 例（steps 9 / fact 4 / descriptive 3 / anaphora 2 / out_of_kb 1 /
sensitive 1）跑 3 次，三次的检索结果一致（Recall/MRR 固定），差异全部来自生成与 judge：

| 指标 | 均值 | 标准差 | 范围（3 次） |
|---|---:|---:|---:|
| Groundedness 均值 | 0.8575 | 0.0313 | 0.8386–0.8937 |
| Groundedness 通过率 | 0.4706 | 0.1019 | 0.3529–0.5294 |
| claim 级幻觉率 | 0.1491 | 0.0304 | 0.1157–0.1751 |
| 严格答案级幻觉率 | 0.7647 | 0.1019 | 0.7059–0.8824 |
| core claim / 答案幻觉率 | 0.0779 / 0.4069 | 0.0206 / 0.0834 | 0.0629–0.1013 / 0.3125–0.4706 |
| claims / 答案 | 13.37 | 1.11 | 12.71–14.65 |
| 答案相关性 | 4.98 | 0.03 | 4.94–5.0 |
| outcome 准确率 | 0.95 | 0 | 0.95 |
| Recall@K / MRR | 0.7759 / 0.6315 | 0 | 固定 |

**结论**：单次 judge 的答案级指标波动很大（严格答案级相差 17.6 个百分点），
claim/答案数也相差 1.94；**单次结果不能当结论**。检索指标三次一致，说明波动来自
生成/裁判，不是召回。逐例波动最大的是 `kb_联想_z35_打印机状态灯闪烁代表什么`
（groundedness 0.60–1.00）和两条 HL-3040 步骤题（0.60–0.92）。

**校准**：用 20 条独立盲评标签（只给问题/回答/证据，不暴露 judge 分数）对三次结果
分别校准：groundedness MAE 0.059–0.110、relevance MAE 0.2–0.4、refusal 一致率 1.0，
均落在校准阈值内。标签由 Claude 独立复核生成，**不是人类标注**；文件为
`output/eval/calibration_ai_labels.yaml`，人工确认时可直接替换。

### 10.3.4 生成模式路由与 core 主口径（2026-11-21）

同批 20 例 ×3 次，judge=flash 自评：

| 指标 | baseline | 模式 v1 | 模式 v2 |
|---|---:|---:|---:|
| Groundedness | 0.8575 | 0.8167 | **0.8592** |
| core claim 幻觉 | 0.0779 | 0.1033 | **0.0550** |
| core 答案幻觉 | 0.4069 | 0.3480 | **0.2672** |
| 严格答案级幻觉 | 0.7647 | 0.8432 | **0.6863** |
| claim 级幻觉 | 0.1491 | 0.1922 | 0.1472 |
| claims / 答案 | 13.37 | 14.29 | 13.57 |

v1 把模式约束放在通用规则之前、措辞偏向“完整罗列”，显著恶化；v2 改成“只答被问的
那一个属性/参数”并移到提示词末尾后，core 与 strict 同时下降，claim 数未膨胀。
这是 20 例子集、单模型自评，不能替代全量 144 例；core 指标仍是趋势而非人工真值。

### 10.4 为什么没接 Langfuse / LangSmith / Ragas

当前判断（2026-10-20）：

- **规模**：单实例、本地 Docker、自用；现有 `query_runs` + `llm_usage` +
  JSONL 日志 + `trace_id` 已经覆盖「看」和「算」的大部分需求；
- **框架不替代领域指标**：`Gold Recall@K`、`outcome` 断言、配图白名单、
  检索循环的恢复率，仍然要自己定义和实现；
- **P3 已做 MVP（2026-10-26）**：judge 只用于「答案质量有没有变好」的离线评估，
  不做线上在线判分；完整的 20 条人工校准还没做；
- **本地优先**：Langfuse 自托管要额外带 Postgres/ClickHouse/Redis/S3 一类依赖，
  而 LangSmith 默认 SaaS，trace 会把用户问题、产品手册正文、提示词带出本机；
- **演化点**：真正值得引入的触发点是
  ① 跨服务 trace（Java 已接入，但两边 trace 尚未打通）；
  ② 要系统比较 prompt/模型/检索参数版本；
  ③ 多人协作标注/评审。
  到那时第一步是 **OpenTelemetry trace 导出**接 Langfuse（保留现有账本/运行记录
  作为事实源），而不是重写评估逻辑。

LangSmith 在技术上最顺（LangChain/LangGraph 原生，三个环境变量零代码接入），
但默认数据出本地；可以作为**开发期追踪工具**临时开，不建议接进评估主链路。
Ragas/DeepEval 属于「离线指标库」，当前 gold 集与断言还没到需要它们的规模。

---

## 11. 关键设计取舍汇总

| # | 决策 | 替代方案 | 为什么选它 | 代价 |
|---|---|---|---|---|
| 1 | RAG 降为无状态检索图，由 `search_product_kb` 工具同步调用，历史归主 agent | RAG 自己维护多轮历史 | 只有一份会话状态，避免两张嘴打架 | 检索图不能自己做指代消解，依赖主 agent 带上下文 |
| 2 | 主 agent 用 LangChain `create_agent`（2026-12-05 取代 deepagents） | deepagents / 手写 ReAct 循环 | 框架提供 model↔tools 循环与流式，业务层保留 deadline / 停止 / 记账 | 没有 deepagents 默认中间件；工具选择准确率需评测 |
| 3 | 主 agent 换 DeepSeek | 继续 qwen-plus | 派发可靠性 7/7 vs 4/6 | 多一把密钥；与百炼链路分开计费 |
| 4 | 五路召回 + RRF + 重排 | 单路向量 + 阈值 | 覆盖语义/关系/外部信息；RRF 只看排名，抗尺度差异 | 延迟与成本高；需要重排收敛 |
| 5 | `kb_chunks` 做 dense + sparse 混合检索，其他集合仍 dense-only | 全部稠密 / 全部混合 | 评测 hit 94.1% 但 MRR 仅 0.578，稀疏补型号/故障码词面命中；产品名/政策/话术短文本收益低，避免为统一增加复杂度 | 原生端点与稀疏索引；清空重建后旧评测 gold 失效 |
| 6 | 本地优先分区，不做加权混排 | 本地/联网加权 | 实测混排 88% 第一名是联网，加权翻不过来 | 联网只能补充，可能漏掉更好的外部答案 |
| 7 | 重排用相对断崖，不用绝对阈值 | 绝对分数阈值 | 分数尺度随 query 变化，绝对阈值是死参数 | 需要调 `GAP_RATIO`，样本少 |
| 8 | 产品名确认字面优先 + 向量兜底 | 纯向量阈值 | 型号/别名向量不稳定，实测会循环追问 | 需要维护规范化规则；多命中退候选 |
| 9 | 图内不再 interrupt，候选交主 agent | 保留 HITL 确认卡片 | 检索图同步、隔离上下文，子图反问会打架 | 用户确认变成新一轮任务，没有 resume |
| 10 | 检索循环有界、每轮语义判定、**默认关**（打开=2 轮） | 每轮都判/无上限重试 | 结构红灯抓不到「证据像但不覆盖」，顶分与幻觉不相关；但实测打开后 claim 级幻觉反而从 0.1364 升到 0.1639（36 例同批），故不默认开 | 每轮 +2s 判定成本；判定用同模型当裁判，不能当指标 |
| 11 | 意图锚 / 检索探针分离 | 直接复用改写后的 query 作答 | 循环改写不会把答案带偏 | 需要多一个 state 字段与 4 处查询口径 |
| 12 | 循环耗尽回落第一轮证据 | 用最新一轮/最高分 | 一次糟糕改写最多浪费成本，不污染答案 | 可能放弃第二轮更好的证据 |
| 13 | 配图「引用即附」 | 让模型输出图片区块/URL | 防抄错 URL、防悬空图/无关图 | 主 agent 转述漏引用时需要再对账 |
| 14 | 导入幂等按 `file_title` | 按 `item_name` | item_name 是 LLM 输出会抖动，且一产品多文档 | 需要文档身份字段与清理逻辑 |
| 15 | 检查点 Mongo + 内存降级 | 只 Mongo / 只内存 | Mongo 挂仍能答；恢复后惰性重编译 | 降级期间中断/续跑失效 |
| 16 | 任务状态 Redis + 内存兜底 | 纯进程内存 | 跨进程可读、重启不丢进度 | 多 worker 的 SSE 队列仍需跨进程改造 |
| 17 | ContextVar 归因 | 函数参数逐层传 | 18 个节点漏传不报错只少归因；`copy_context` 保并发 | 隐式依赖上下文，调试时要记得看 ContextVar |
| 18 | 记账 callback 挂客户端 | 每个调用点手工埋点 | 8 处 LLM 调用逐个传必漏 | 手工埋点仍要覆盖嵌入/重排/MCP |
| 19 | 只重试 RETRYABLE，SDK 重试关掉 | 让 SDK 自动重试 | 错误分类可控、留痕；不让超时看起来时好时坏 | 需要自己维护重试策略 |
| 20 | 统一 `run_main_agent`，HTTP/gRPC/CLI 同源 | 各入口各写一套 | 业务逻辑一份；事件适配层薄 | 事件语义要同时满足三个消费者 |
| 21 | 自建回归 + gold 集，不接评估框架 | Langfuse/LangSmith/Ragas | 零额外基础设施、数据不出本地、用例贴代码 | 没有可视化/实验管理；指标脚本要自己写 |
| 22 | 暂不做数据隔离 | 现在就做多租户 | 单实例自用；接口已留 tenant/user 位 | 生产多租户前必须补 |

---

## 12. 已知限制与后续方向

### 12.1 导入侧

- **四个切分开关是死配置**：`is_normal_split_enabled` /
  `is_silicon_flow_api_enabled` / `is_advanced_split_enabled` / `is_vllm_enabled`
  只在 state 里定义，`node_document_split` 不读；实际只走 normal。
- **MinerU 无本地兜底**：云端挂了整单失败；轮询上限 600 秒。
- **视觉模型失败会失败整单**：图片描述是检索质量的一部分，没有静默降级。
- **导入不能暂停**：暂停是查询侧的 `active/stop` 机制；导入只支持进度查看。
- **续跑会重跑被杀节点**：检查点只在节点完成时写；杀在 MinerU 阶段会重烧配额。
- **`MILVUS_MIN_COSINE_SCORE` 是死配置**：没有任何代码读取（`eval_cases.py` 里有注释）。

### 12.2 检索 / 评估侧

- **`query_runs.topk_*` 已在 2026-10-26 修好**：主 agent 收尾从子图证据聚合；
  `rewritten_query` / `item_names` 仍是空占位，来源构成指标还缺这两个字段。
- **P2 只覆盖 4 份文档**，`cross_doc=0`；不能当全库指标。
- **P3 judge 已有 MVP**：`eval_judge.py` 可算 groundedness / relevance / refusal /
  Recall@K / MRR；deepseek-v4-pro 已入计价表、人工校准未全量做，且 judge 依赖回放，
  旧 `query_runs` 不能直接判。
- **检索循环默认关闭但代码完整**（2026-11-17，需求 2.26）：`RETRIEVAL_MAX_ROUNDS=1`、
  `RETRIEVAL_JUDGE_ALWAYS=false`；当天曾默认开 2 轮，144 例与 36 例 A/B 都没看到收益
  （claim 级 0.1639 vs 0.1364），故回退。打开后判定用 flash 自评，只当控制流，不当指标。
- **多次派发时图卡跳过对账**：两轮编号空间不同，`_reconcile_reply_images`
  只在单次派发时生效；将来可让编号带轮次前缀。

### 12.3 平台 / 运维侧

- **SSE 队列仍是进程内 dict**：多 worker 不可用；单实例够用。
- **存储级数据隔离未实现**：HTTP 会话已按 `user_id` 归属、管理端写接口已要求 admin；
  Milvus / Neo4j / MinIO 的 `tenant_id` 过滤仍排在 evolution-plan §6/§7。
- **MCP 联网按次计费、单价未公开**：账本记次数、成本标「未计价」。
- **暂停轮用量记不全**：流式用量在最后一帧返回，中途打断拿不到。
- **检查点降级期间无持久化**：Mongo 不可用退回内存，重启即丢；
  「跑到一半 Mongo 挂掉」那一次问答会失败。
- **手工容器无 restart policy**：传统 venv + `docker run` 起服务的机器，重启后要手动
  `docker start`；Compose 全栈里的 agent 服务已设 `restart: unless-stopped`。
- **计价表是快照**：单价更新后报表按新价重算，但表本身要人工跟。

### 12.4 Agent / 产品侧

- **主 agent 没有显式规划**（`write_todos` 未启用）：复杂任务没有计划面板；
  当前客服场景以单轮问答为主，够用。
- **没有答案反思循环**：检索循环只纠正「检索证据」，不纠正「答案措辞/事实错误」；
  后者要另做 critic + 重写，成本与延迟更高。
- **order-service 已接 Java 真实订单接口（M7）**：查订单 / 物流、列地址、准备下单与
  退款草稿、催发货 / 催退款；商品搜索由主 agent 直教导购工具完成（2026-12-05 起）。
  下单 / 退款只生成 `PENDING_CONFIRM` 草稿，必须由用户在确认卡片点击后由 Java 执行；
  催办（2026-12-06 起）校验通过后由 Java 直接发平台通知，无需确认。
- **Java 侧已接入**：ItsMyGo（Java 单体）通过 gRPC 调本服务。已跑通的范围包括
  问答 + 执行流 SSE、订单/物流/地址工具回调、下单/退款草稿与确认卡片、
  催办免确认通知、知识库导入代理、管理端智能体评测代理；联合部署见 §9.1.1。
- **跨服务 trace 仍未做**：Java 与本服务各自记 trace，没有统一 trace 上下文；
  排查跨服务问题前先上 OpenTelemetry（见 §12.5）。

### 12.5 什么时候该做下一件事

| 触发点 | 建议动作 |
|---|---|
| 要判断「检索循环值不值」 | 用同一批 144 例跑 `RETRIEVAL_MAX_ROUNDS=1` vs `2`（`RETRIEVAL_JUDGE_ALWAYS` 同上），对比幻觉率/拒答率/耗时/成本 |
| 要回答「答案质量有没有变好」 | 用平台管理端的评测页（代理本服务接口）或 `eval_judge run --limit 3` 跑子集；20 条人工校准仍是待办 |
| 要分析来源构成 | `topk_*` 已透传；再补 `rewritten_query` / `item_names` |
| 跨服务排障（Java ↔ agent） | 先上 OpenTelemetry trace（再接 Langfuse），保留现有账本/运行记录为事实源 |
| 多用户/多租户 | 按 evolution-plan §6 做会话/账本/运行记录的 `(tenant, user)` 隔离 |
| 多 worker | 把 SSE 队列改成跨进程发布订阅（Redis Pub/Sub 或类似） |

---

## 13. 文件地图与常用命令

### 13.1 关键文件

| 子系统 | 文件 |
|---|---|
| 主 agent（组装 / 路由） | [app/agent/main_agent.py](../app/agent/main_agent.py) |
| 一轮执行骨架 | [app/agent/runtime/turn.py](../app/agent/runtime/turn.py) |
| 流消费 / 终稿提取 | [app/agent/runtime/stream_consumer.py](../app/agent/runtime/stream_consumer.py) |
| 配图/商品对账 | [app/agent/runtime/answer_reconcile.py](../app/agent/runtime/answer_reconcile.py) |
| 执行流中文标签 | [app/agent/runtime/trace_labels.py](../app/agent/runtime/trace_labels.py) |
| 共享 Java / 政策客户端 | [app/clients/its_mygo_client.py](../app/clients/its_mygo_client.py) / [policy_repository.py](../app/clients/policy_repository.py) |
| 主 agent 提示词 | [prompts/main_agent.prompt](../prompts/main_agent.prompt) |
| 检索图拓扑 | [app/agent/tools/product_kb/graph.py](../app/agent/tools/product_kb/graph.py) |
| 检索图状态 | [app/agent/tools/product_kb/state.py](../app/agent/tools/product_kb/state.py) |
| 检索节点 | [app/agent/tools/product_kb/nodes/](../app/agent/tools/product_kb/nodes/) |
| 结局映射 | [app/agent/tools/product_kb/outcome.py](../app/agent/tools/product_kb/outcome.py) |
| 检索循环 | [node_retrieval_gate.py](../app/agent/tools/product_kb/nodes/node_retrieval_gate.py) / [node_query_rewrite.py](../app/agent/tools/product_kb/nodes/node_query_rewrite.py) |
| 导入图拓扑 | [app/importing/graph.py](../app/importing/graph.py) |
| 导入节点 | [app/importing/nodes/](../app/importing/nodes/) |
| 图片价值过滤 | [image_filter_utils.py](../app/utils/image_filter_utils.py) |
| 导入服务 | [app/importing/api.py](../app/importing/api.py) |
| 问答服务 | [app/agent/api/query_service.py](../app/agent/api/query_service.py) |
| gRPC 服务 / 客户端 | [grpc_service.py](../app/agent/api/grpc_service.py) / [grpc_client.py](../app/agent/api/grpc_client.py) |
| 知识缺口闭环 | [knowledge_gaps.py](../app/core/knowledge_gaps.py) / [knowledge_gap_draft.prompt](../prompts/knowledge_gap_draft.prompt) |
| gRPC 契约 | [proto/agent.proto](../proto/agent.proto) |
| 记账 / 预算 / 重试 | [usage_tracker.py](../app/core/usage_tracker.py) / [budget.py](../app/core/budget.py) / [retry.py](../app/core/retry.py) |
| 错误分级 / 护栏 | [error_policy.py](../app/core/error_policy.py) / [input_guard.py](../app/core/input_guard.py) |
| 日志 / 查询 | [logger.py](../app/core/logger.py) / [log_query.py](../app/core/log_query.py) |
| 公共小工具 | [llm_json.py](../app/core/llm_json.py) / [text_utils.py](../app/core/text_utils.py) / [bm25.py](../app/core/bm25.py) / [unavailable_window.py](../app/core/unavailable_window.py) / [dependency_probe.py](../app/core/dependency_probe.py) |
| 会话 / 运行记录 | [mongo_history_clients.py](../app/clients/mongo_history_clients.py) / [mongo_run_clients.py](../app/clients/mongo_run_clients.py) |
| 检查点 / 任务状态 | [mongo_checkpoint_clients.py](../app/clients/mongo_checkpoint_clients.py) / [task_utils.py](../app/utils/task_utils.py) |
| 回归 / 评估 | [tests/](../tests/) / [tests/regression/README.md](../tests/regression/README.md) / [app/eval/cases.py](../app/eval/cases.py) / [app/eval/judge.py](../app/eval/judge.py) / [app/eval/runner.py](../app/eval/runner.py) / [app/eval/case_store.py](../app/eval/case_store.py) / [eval/cases.yaml](../eval/cases.yaml) |
| 配置 | [app/conf/](../app/conf/) / [.env.example](../.env.example) |
| 部署 | [docker-compose.yml](../docker-compose.yml) / [docker-compose.itsmygo.yml](../docker-compose.itsmygo.yml) / [Dockerfile](../Dockerfile)；本地基础设施用 ItsMyGo `dev-infra/` |

**提示词资产**：

| 文件 | 用途 |
|---|---|
| `prompts/main_agent.prompt` | 主 agent 系统提示：必须先检索、候选只准用检索结果、标准名回灌、禁止编造 |
| `prompts/rewrite_query.prompt` | 只做 query 改写/指代消解；产品识别交给 `product_resolver` |
| `prompts/hyde_prompt.prompt` | 生成假设性文档 |
| `prompts/answer_out.prompt` | 答案生成：参考块、配图编号、引用即附、受控补充建议（固定开头 + 1–2 句） |
| `prompts/retrieval_gate.prompt` | 检索充分性判定（运行时闸门，不是评估 judge） |
| `prompts/retrieval_rewrite.prompt` | 受约束改写检索词 |
| `prompts/item_name_recognition.prompt` | 导入侧产品主体识别 |
| `prompts/product_recognition_system.prompt` | 产品识别的系统提示 |
| `prompts/kg_extraction.prompt` / `kg_extraction_system.prompt` | 实体/关系抽取 |
| `prompts/image_summary.prompt` | 图片 alt 描述 |
| `prompts/judge_groundedness.prompt` | LLM-as-Judge：claim 级接地性、相关性、拒答判定 |
| `prompts/judge_system.prompt` | judge 的系统提示（严格按证据、只输出 JSON） |
| `prompts/answer_out_system.prompt` | 答案生成的系统提示（素材不是指令、不泄提示词） |
| `prompts/rewrite_query_system.prompt` | 指代改写节点的系统提示 |
| `prompts/order_service_system.prompt` | 旧声明式 order-service 子智能体的 system prompt；D45 起不再注册（订单规则已并入 `main_agent.prompt`），文件暂留 |
| `prompts/*_description.prompt` | 旧子智能体 routing description（product-kb / order-service / product-guide / policy-agent）；D44–D45 起全部不再注册，文件暂留 |
| `prompts/knowledge_gap_draft.prompt` | 知识缺口 FAQ 草稿：可导入 Markdown、强制「待人工核实」、禁止编造 |
| `prompts/tone_guide.prompt` | 话术规范（亲切口语 / 结论先行 / 篇幅 / 8 个场景模板）：**单一来源**，注入主 agent 与 `answer_out` |

### 13.2 常用命令

```bash
# pytest（单元 + 回归 + 集成；Mongo/Redis/Milvus 没起时集成用例自动 SKIP）
.venv/Scripts/python.exe -m pytest -q

# 只跑历史事故回归
.venv/Scripts/python.exe -m pytest -m regression -q

# 跳过真实依赖
.venv/Scripts/python.exe -m pytest -m "not integration" -q

# 评测用例集校验 / 标注
.venv/Scripts/python.exe -m app.eval.cases check
.venv/Scripts/python.exe -m app.eval.cases worksheet
.venv/Scripts/python.exe -m app.eval.cases recall "问题"

# 知识缺口：列表 / 周报 / 草稿（草稿不自动入库）
.venv/Scripts/python.exe -m app.core.knowledge_gaps list --days 7
.venv/Scripts/python.exe -m app.core.knowledge_gaps report --days 7 --out output/gaps
.venv/Scripts/python.exe -m app.core.knowledge_gaps draft --gap-id gap_xxxxxxxx

# 检索图结构自测（需要 Milvus / 模型）
.venv/Scripts/python.exe -m app.agent.sub_agents.product_helper_agent.main_graph

# 主 agent 单轮 / 交互
.venv/Scripts/python.exe -m app.agent.main_agent "问题"

# 起服务
.venv/Scripts/python.exe -m app.importing.api   # 8001
.venv/Scripts/python.exe -m app.entrypoints.agent_http                  # 8002
.venv/Scripts/python.exe -m app.entrypoints.agent_grpc                   # 8003
```

### 13.3 推荐阅读顺序

1. [docs/requirements.md](requirements.md)：需求、范围与验收；
2. [docs/architecture.md](architecture.md)：技术选型、总体架构与决策记录；
3. 本文 §0–§1：实现视角的总览；
4. [README.md](../README.md)：门面与快速开始；
5. 本文 §3–§6：两条链路与服务层；
6. [HANDOFF.md](../HANDOFF.md)：当前状态、坑、操作手册；
7. [evaluation-plan.md](evaluation-plan.md)：评估指标与路线。

### 5.10 客服设置与流式输出（2026-11-07；2026-11-08 收敛为只回放最终回答）

**契约**：`ConverseRequest` 增加 `optional bool enable_web_search = 4; optional bool stream = 5;`。
optional 是有意的：旧 Java 客户端不发这两个字段时，服务端按「联网开、流式关」处理，
与改造前行为完全一致；新 Java 侧按用户偏好在每次 Converse 显式设置。

**流式实现**（`stream_consumer.consume_stream`）：

- `stream_output=True` 时在 LangGraph 的 `stream_mode` 里多加 `"messages"`；
- **只回放最终回答**：按消息 id 缓冲主层文本，出现 `tool_call_chunks` 的消息视为中间轮次，
  其文本直接丢弃（不推给前端）；流结束时只把最后一条不含工具调用的消息补发为 delta。
  原因（2026-11-08 实测）：工具多的轮次里模型会先输出一版详细表格、再调工具、再重写最终
  回答；若边生成边推中间文本，`final` 到达时整段替换，用户会看到「内容闪一下就没了」；
- 事件形状 `{"type": "delta", "text": …}` → gRPC `Event.delta` / SSE `event: delta`；
  `final` 事件仍是完整答案，前端收到后整段替换（两者内容应一致）；
- 关闭时（默认）不订阅 messages，行为与旧版一致。

**回归**：`_check_stream_delta_events`（中间轮次不推、最终回答推、非流式不推）、
`_check_stream_flags`（optional 未设置时默认值 + delta proto 映射）。

### 5.11 消费报告摘要工具（agent 侧，2026-11-07）

`agent/tools/report.py::get_consumption_report(period, date)`（period 仅 month/year；主 agent 直接工具，挂在 `MAIN_AGENT_TOOLS`）：

- 只读调用 Java 内部接口 `GET /internal/agent/reports/consumption?period=month|year|all&date=…`
  （`read_only=True`，享受工具失败三分的只读重试）；
- 本工具**不计算任何金额**，只把接口返回的订单数/实付/退款/净支出/优惠/均价、
  品类/店铺/商品 Top3 与年度月趋势排版成中文摘要；空数据返回「还没有已支付订单」，
  接口错误原样转述；
- 主 agent 提示词要求：消费类问题必须调它、金额与排名只能来自返回值。

## 14. 正确性收口（批次 6，2026-11-23）

本节只记录**失败语义与缓存一致性**的实现，不重复业务链路：

- **resolver 错误分类**（`product_resolver.py`）：Milvus 未就绪抛
  `ResolverUnavailable`，`resolve_product` 返回 `status=unavailable`；节点写
  `SERVICE_UNAVAILABLE_ANSWER`，`judge_outcome` 记 `error`。编程错误由
  `degrade` 继续上抛；`no_match` 只表示目录里确实没有该产品。
- **知识库缓存版本**（`app/clients/kb_cache.py`）：Redis `rag:kb:cache-version`；
  导入完成、文档撤回后 `INCR`。重排缓存键、BM25 缓存项、产品目录缓存项都带版本，
  版本变化即 miss。Redis 不可用时版本按 0 处理，缓存退回 TTL 过期。
- **检索缓存保护**：空结果与重排降级结果不写缓存；缓存键包含 `enable_web_search`。
- **表单一次性（历史）**：批次 6 曾用 Redis `SET NX` 认领 `rag:form-claim:<form_id>`；
  D48 Phase 5 起改为 LangGraph `interrupt()` + `Command(resume=...)`，一次性由检查点
  状态保证，工具失败后需重新发起表单（见 §5.9）。`memory/forms.py` / `runtime/forms.py`
  已删除。
- **嵌入重试**：`raise_for_status()` 在 `retry_call` 闭包内执行，429/5xx 才能被
  `error_policy` 分类为 `RETRYABLE` 并退避重试。
- **计价表**：`MODEL_PRICE_ALIASES` 为现行嵌入/重排/视觉模型借用同档价格，
  避免账本出现 `None`；注释标明「同价估算，待核价」。
- **知识缺口首末时间**：`first_at=min`、`last_at=max`，不依赖 `query_runs` 返回顺序。
- **语义索引**（`semantic_search_service.py`）：锁只保护状态读写，网络 IO 在锁外；
  `_build_lock` 单飞；构建失败负缓存 `BUILD_RETRY_SECONDS=30`；商品目录达到
  `catalog_page_limit`（100）时告警，完整分页留待 Java 接口支持。
- **终稿接地**：`_grounding_user_text` 拼最近 5 条用户原话（上限 4000 字），
  多轮复述上一轮订单号/型号不会被误判为无依据。
- **下单数量**：`prepare_order` 只接受 1–99；未填默认 1，显式 0/负数/超限拒绝。
- **HTTP 字段**：非流式 `/query` 与 `/history` items 增加 `products`/`forms`，
  与 gRPC/SSE final 对齐。
