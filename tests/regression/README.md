# 回归用例索引

本目录承接原 `app/core/regression.py` 的 CASES 清单（2026-12-05 D46 迁出）。
每条用例的来历见对应测试函数 docstring；清单本身只保留「曾经坏过什么」。

| 用例 | 原模块 | 依赖 | 现在的位置 |
|---|---|---|---|
| 产品实体解析：别名/型号/部件/未知 | `app.agent.capabilities.product_kb.application.product_resolver` | 纯逻辑 | `test_product_resolver_checks.py` |
| 重排：本地必在榜、联网封顶 | `app.agent.capabilities.product_kb.application.nodes.node_rerank` | 纯逻辑 | `test_node_rerank_checks.py` |
| RRF 融合不重复、多路命中累加 | `app.agent.capabilities.product_kb.application.nodes.node_rrf` | 纯逻辑 | `test_node_rrf_checks.py` |
| BM25 检索：排序、型号与产品过滤 | `app.lm.bm25_utils` | 纯逻辑 | `test_bm25_utils_checks.py` |
| 切分不丢第一个标题前的内容 | `app.importing.nodes.node_document_split` | 纯逻辑 | `test_document_split_checks.py` |
| 切分保留真实标题层级路径 | `app.importing.nodes.node_document_split` | 纯逻辑 | `test_document_split_checks.py` |
| 终稿接地：高风险 token 核对 | `app.agent.runtime.grounding` | 纯逻辑 | `test_grounding_checks.py` |
| 终稿接地：校验与修复接线 | `app.agent.runtime.grounding` | 纯逻辑 | `test_grounding_checks.py` |
| 检索循环：路由与证据回落 | `app.agent.capabilities.product_kb.application.nodes.node_retrieval_gate` | 纯逻辑 | `test_node_retrieval_gate_checks.py` |
| 检索循环：改写词硬约束 | `app.agent.capabilities.product_kb.application.nodes.node_query_rewrite` | 纯逻辑 | `test_node_query_rewrite_checks.py` |
| 检索循环：整轮预算起点不被子图重置 | `app.core.budget` | 纯逻辑 | `test_budget_checks.py` |
| 状态→结局的映射与优先序 | `app.agent.capabilities.product_kb.domain.outcome` | 纯逻辑 | `test_outcome_checks.py` |
| 步骤序号图判定（宁漏勿错） | `app.utils.image_filter_utils` | 纯逻辑 | `test_image_filter_utils_checks.py` |
| 输入护栏拦下注入写法且不误伤 | `app.core.input_guard` | 纯逻辑 | `test_input_guard_checks.py` |
| 敏感主题入口直接拒答且不误伤 | `app.core.safety_guard` | 纯逻辑 | `test_safety_guard_checks.py` |
| 重试只重试暂时性故障、429 认 Retry-After | `app.core.retry` | 纯逻辑 | `test_retry_checks.py` |
| 重排遇 429 真的会重试 | `app.lm.reranker_utils` | 纯逻辑 | `test_reranker_utils_checks.py` |
| 知识盲区的聚合口径 | `app.clients.mongo_run_clients` | mongo | `test_mongo_run_clients_checks.py` |
| 删会话时清掉该会话的检查点 | `app.agent.api.query_service` | mongo | `test_query_service_checks.py` |
| 评测用例集本身没被改坏 | `app.eval.cases` | milvus | `test_eval_cases_checks.py` |
| 自建评测用例落盘与合并 | `app.eval.case_store` | 纯逻辑 | `test_case_store_checks.py` |
| 没密钥 / 坏密钥一律 401 | `app.utils.auth_utils` | mongo | `test_auth_utils_checks.py` |
| 主 agent 模型调用接上重试 | `app.lm.lm_utils` | 纯逻辑 | `test_lm_utils_checks.py` |
| 计价表四档与型号兼容 | `app.conf.pricing_config` | 纯逻辑 | `test_pricing_config_checks.py` |
| 订单查询：票据与格式化 | `app.agent.capabilities.order_service.api.query` | 纯逻辑 | `test_order_query_checks.py` |
| Neo4j 开关默认关闭 | `app.clients.neo4j_clients` | 纯逻辑 | `test_neo4j_clients_checks.py` |
| 下单确认回复 | `app.agent.capabilities.order_service.application.graphs.order_confirmed` | 纯逻辑 | `test_order_confirmed_graph_checks.py` |
| 催发货执行图 | `app.agent.capabilities.order_service.application.graphs.shipment` | 纯逻辑 | `test_shipment_graph_checks.py` |
| 催退款执行图 | `app.agent.capabilities.order_service.application.graphs.refund` | 纯逻辑 | `test_refund_graph_checks.py` |
| 导购工具：搜索/语义回退/分类 | `app.agent.capabilities.product_guide.application.product_guide_service` | 纯逻辑 | `test_product_guide_service_checks.py` |
| 商品语义索引：排序/缓存/降级 | `app.agent.capabilities.product_guide.application.semantic_search_service` | 纯逻辑 | `test_semantic_search_checks.py` |
| 产品名先来先占（导入侧守卫） | `app.importing.nodes.node_item_name_recognition` | 纯逻辑 | `test_item_name_recognition_checks.py` |
| 工具失败分类与只读重试 | `app.clients.its_mygo_client` | 纯逻辑 | `test_its_mygo_client_checks.py` |
| 会话内表单：下发与回传 | `app.agent.runtime.forms` | 纯逻辑 | `test_forms_checks.py` |
| 消费报告工具：排版与降级 | `app.agent.tools.report_tools` | 纯逻辑 | `test_report_tools_checks.py` |
| 客服话术库：排版与降级 | `app.agent.tools.tone_faq` | 纯逻辑 | `test_tone_faq_checks.py` |
| 客服话术库：Milvus 检索（需已导入） | `app.agent.tools.tone_faq` | milvus | `test_tone_faq_checks.py` |
| 平台政策库：排版与降级 | `app.agent.capabilities.policy_agent.application.policy_service` | 纯逻辑 | `test_policy_service_checks.py` |
| 用户画像工具：排版与降级 | `app.agent.capabilities.product_guide.infrastructure.profile_tools` | 纯逻辑 | `test_profile_tools_checks.py` |
| 平台政策库：Milvus 检索（需已导入） | `app.clients.policy_repository` | milvus | `test_policy_repository_checks.py` |
| 政策导入：章节切片字段 | `app.importing.nodes.node_policy_chunks` | 纯逻辑 | `test_policy_chunks_checks.py` |
| 政策导入：Milvus 行构造 | `app.importing.nodes.node_import_policy_milvus` | 纯逻辑 | `test_import_policy_milvus_checks.py` |
| 嵌入：原生端点与 sparse 转换 | `app.lm.embedding_utils` | 纯逻辑 | `test_embedding_utils_checks.py` |
| 嵌入：hybrid 失败回退 dense | `app.clients.milvus_clients` | 纯逻辑 | `test_milvus_clients_checks.py` |
| 嵌入：chunks 含 sparse 字段 | `scripts.create_collections` | milvus | `test_create_collections_checks.py` |
| 切片身份：稳定键与章节定位 | `app.utils.chunk_identity` | 纯逻辑 | `test_chunk_identity_checks.py` |
| 管理端写接口：require_admin 接线 | `app/core/regression.py`（已删除） | 纯逻辑 | `test_project_wiring_checks.py` |
| 运行镜像：scripts 与 MinIO 回环 | `app/core/regression.py`（已删除） | 纯逻辑 | `test_project_wiring_checks.py` |
| 配置边界：业务目录不直接读 env | `app/core/regression.py`（已删除） | 纯逻辑 | `test_project_wiring_checks.py` |
| 运行记录：Mongo 往返 | `app.clients.mongo_run_clients` | mongo | `test_mongo_run_clients_checks.py` |

运行方式：`pytest -m regression`；需要真实依赖的用例已标 `@pytest.mark.integration`，缺服务自动 SKIP。
