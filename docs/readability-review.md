# Python 代码可读性审查（2026-12-04）

> 范围：`app/` 全部 184 个 `.py`（27,415 行）+ `tests/`。
> 方法：按 12 个区域并行审查 → 每条结论由独立 agent 打开源码复核 → 只保留「问题真实且改动值得做」的条目。
> 判断标准：可读性收益 = **下一个维护者少花时间**，不是「代码更漂亮」。
> 结论：29 条「现在值得做」、42 条「以后」、1 条「不建议」。本文只展开「现在」。

---

## 0. 一句话结论

这个项目的注释质量高于平均水平，真正拖慢阅读的不是「注释少」，而是三类结构性成本：

1. **配置与依赖说谎**：读签名、读 `.env` 看不出真实取值（import 期改全局配置、ContextVar 隐式传参、宽泛 except 吞掉堆栈）。
2. **数据形状靠约定**：裸 dict 跨模块流转，同一概念多套键名，拼错只静默变空（产品解析结果、检索文档、运行记录、导入切片）。
3. **死代码与实验残留**：文件里同时躺着新旧两套流程，读者无法判断哪套生效。

项目级杠杆只有两条：**ruff 只开了语法级规则**（`E4/E7/E9/F`，环境里甚至没装）、**没有类型检查器**。先修这两条，比逐文件改注释收益大得多。

---

## P0：低成本、低风险，建议先做（S / low）

### 1. `mongo_history_clients.py`：三套日志写法，其中一处会抛 NameError

- 文件头 `import logging`（8 处 stdlib logging），第 106 行却调用从未导入的 `logger`。
- `get_session_owner` 的 except 分支一执行就 `NameError`，把 Mongo 抖动升级成 500；调用方 `query_service._effective_user_id` 在管理端读他人会话时必经此处。
- `logging.info` 因 root logger 默认 WARNING 被静默丢弃；`logging.error` 只到 stderr，不进 `logs/app_*.log`，没有 trace_id。
- 改法：加 `from app.core.logger import logger`，8 处换成 `logger.*`；第 394 行是 `%s` 风格，必须改 f-string（loguru 用 `{}`，盲替换会留下字面 `%s` 并丢掉异常）。`mongo_dedup_clients.py` 的 2 处同样处理。
- 这是本次审查里唯一**确定会抛异常**的可读性问题，先修。

### 2. `policy_service.py:20-27`：宽泛 except 把 bug 伪装成服务抖动

```python
except Exception as exc:
    logger.warning(f"[policy_kb] 检索失败，降级：{exc}")
    return _DEGRADED
```

- 没有堆栈、没有 query；`AttributeError` 和 Milvus 抖动在线上长得一样。
- 与项目 `error_policy.py`、`its_mygo_client.py` 明写的约定相反。
- 改法：`logger.warning(f"[policy_kb] 检索失败，降级：{type(exc).__name__}: {exc}，query={q!r}", exc_info=True)`；不要改成 `degrade()`（FATAL 会上抛，打断整轮对话）。

### 3. `node_rerank.py:65`：import 期改写全局配置

- 模块顶层 `pipeline_config.web_max_slots = 2`，让 `.env` 的 `WEB_MAX_SLOTS` **永远不生效**。
- `pipeline_config.py:122` 与 `.env.example:175` 都宣称它可调，注释也指向它——配置在说谎。
- 实测：`WEB_MAX_SLOTS=7` → import `pipeline_config` 后是 7 → import `node_rerank` 后立刻变 2。
- 改法：删这一行，保留 `pipeline_config` 字段（默认值 2，`.env` 可覆盖），并在原注释里写明「不要 import 期改写」。`.env.example` **保留**——删掉赋值后它才真正生效，「可调」不再是谎言；同时保留默认 2，产品规则不变。

### 4. `node_item_name_confirm.py:210-487`：274 行死代码（占文件 37%）

- 2026-11-16 实体链接改造后，生产路径只调 `step_3` 和 `step_6`；`step_4_vectorize_and_query`、`step_5_align_item_names`、`_norm_name/_name_tokens/_match_one/_load_std_names/_literal_match` 全不在运行路径。
- 它们只被 `tests/regression/test_item_name_confirm_checks.py` 引用，而该用例标了 `integration`，CI 不跑。
- 读者按 docstring「4 步」和 `step_3..step_6` 的命名，会以为这些步骤正在执行。
- 改法：删除 210-487 与只为它们存在的 import；同一提交删测试里的 `_check_item_name_alignment` / `MILVUS_CHECKS` / `test_confirm_milvus`（该文件用 `globals().update(vars(...))` 动态取符号，只删源码不改测试会在运行期抛 NameError）。`product_resolver._check_product_resolver` 已覆盖别名/型号/部件/变体。
- 回滚交给 git，不要另建 `legacy_*` 模块。

### 5. `order_action_service.py:96-104, 241-262`：预检失败靠中文文案判成败

- `precheck_items` / `precheck_order_status` 把 `ToolError` 用 f-string 摊平成普通 `str`，丢掉 `.kind`；`batch_result` 与 `forms.py:249` 再用 `is_failure_text()` 匹配 `"预检未通过"` 前缀判断成功失败。
- 改一句提示文案，失败就会被算进成功，批量汇总数字静默错；现有测试只覆盖 Java 400 的失败单，没覆盖预检失败。
- 改法：三处预检失败 `return ToolError("business", f"...")`（`ToolError` 是 `str` 子类，文案、真值判断、现有断言都不变），`batch_result` / `forms.py` 自动走 `isinstance` 分支；补一条「预检失败计入失败」的回归。
- 同文件 55-89 行 `capped` 分支（目录被截断时跳过校验）没有任何注释，读起来像漏校验；补 2-3 行中文说明「Java 确认下单时终判」即可，不要抽函数。

### 6. `node_pdf_to_md.py`：实验脚本残留

- `file_path = ["demo.pdf"]` 定义后从未使用；`"data_id": "abcd"` 无说明；轮询地址硬编码 `https://mineru.net/...`，申请上传却用 `mineru_config.base_url`；`step1` 校验 `pdf_path` 却报「local_dir 不存在」；函数名 `vaildate` 拼错；空路径只记日志不 raise，最后在 `open()` 报 `IsADirectoryError`。
- 改法（纯清理，一次提交）：删死变量与重复 import；轮询 URL 改用 `mineru_config.base_url`（当前值等价）；改报错文案与函数名；`data_id` 补一行注释。
- 轮询只处理 `state == 'done'`，失败时空转到 600 秒超时——这是**行为修复**，单独一次 fix + 测试，不混进清理。

### 7. `judge.py:534-548`：同一条模型输出解析两遍

- `_judge_once` 已解析好 dict，`judge_answer` 又抠出 5 个键、`json.dumps`、交给 `parse_judge_output` 再解析一次；第一遍的 warnings 被丢弃，第 537 行 `evidence_count` 是无人读的死赋值。
- 后果：`parse_judge_output` 以后新增字段，在 `judge_answer` 这条实际路径上会被静默丢掉。
- 改法：`_judge_once(..., evidence_count: int = 0)`，把 `len(evidence or [])` 传进去，只解析一次。`_judge_once` 全仓只有一个调用点。

### 8. `minio_clients.py:15-63`：import 时建连接、建桶、设匿名可读策略

- `import app.clients.minio_clients` 会同步做网络 I/O 并修改远端状态；MinIO 没起时实测耗时 **9.76 秒**，`import app.importing.api` 总耗时 23 秒，pytest 收集也要陪着等。
- 失败后全局置 `None`，进程不重启永远不恢复；同包 mongo/redis 都是懒加载 + 熔断，这是唯一反例。
- 改法：整段搬进 `_init_minio()`，`get_minio_client()` 首次调用才执行；**必须**加 `_minio_initialized` 标志（否则失败后每次调用都重连 10 秒）和 `threading.Lock`（避免两个线程同时 `bucket_exists → make_bucket`，第二个抛 `BucketAlreadyOwnedByYou` 被吞成 None）。
- 调用方全部已通过 `get_minio_client()` 取值，对外零影响。

### 9. `sse_utils.py`：SSE 主通道用 print 输出

- 15 处活跃 `print`，不进 loguru、没有级别/时间/trace；catch-all 只 print 消息、丢异常栈；4 处注释掉的 print。
- gRPC 模式下 `push_to_session` 每个流式分片都会打一行 `[SSE] Warning: No queue found...`。
- 改法：换成 `logger.info/debug`，catch-all 用 `logger.exception`，删注释掉的 print。第 70 行「没队列」在 gRPC 模式是常态，**用 debug 不用 warning**，否则只是把 stdout 刷屏换成日志刷屏。

### 10. `domain/outcome.py:9`：领域层反向 import 应用层

- `from application.nodes.node_answer_output import FALLBACK_ANSWER`，导入 `domain.outcome` 会连带加载提示词、Milvus/LLM 客户端（实测 11.3 秒 vs 0.6 秒），并规定答案节点永远不能回头 import outcome。
- 改法：把 `FALLBACK_ANSWER` 搬到 `domain/outcome.py` 的 `SERVICE_UNAVAILABLE_ANSWER` 旁边（逐字不变），节点改为从 domain 导入。只搬这一个常量；`NO_MATCH_ANSWER` 领域层从未引用，不要顺手搬。
- 附带修掉慢的根因：`product_kb/__init__.py` 原本在包级导出 `build_product_kb_subagent`，任何子模块导入都会拉起 deepagents。清空这个副作用后，`domain.outcome` 导入从 6.5 秒降到 0.44 秒。

### 11. `tests/regression/test_item_name_confirm_checks.py:198-215`：`__SKIP__` 在 pytest 下会误红

- `__SKIP__` 字符串只有 `app/core/regression.py` 的旧 runner 解析；pytest 侧没有任何 hook，`assert fn() == []` 会把它算失败。
- 迁移遗留（460b3c8 把检查迁到 tests 后消费者断开）。
- 改法：**不要**在 check 函数里 `pytest.skip()`（`Skipped` 继承 `BaseException`，regression runner 的 `except Exception` 抓不住，会掀翻整个 runner，也破坏「空列表 = 通过」的统一契约）。在 pytest 边界加一个 `_assert_passed(fn)`：有 `__SKIP__` 且无真实问题时 `pytest.skip()`，否则 `assert rest == []`。检查函数一行不动。
- `conftest.py` 的 `pytest.skip("MongoDB 不可用")` 至少补异常类型，区分 `InvalidURI` 与 `ServerSelectionTimeout`。

### 12. `app/conf`：环境变量解析复制 15 份，两套语义

- `_int` 8 份、`_num` 5 份、`_bool` 2 份；pipeline/grounding/product_guide 的 `_int` 是 `max(1, int(float(raw)))`，service/storage/policy 是纯 `int(raw)`。新配置项照抄邻居会继承不同的边界行为。
- 改法：新增 `app/conf/env.py`，提供 `read_int(name, default, minimum=None) / read_float / read_bool`；各 conf 文件保留原函数签名，只把函数体换成一行包装，40+ 个调用点零改动。用 `int(float(raw))` 保住 pipeline 现行为。**不要**合并 `load_dotenv()`（每个 conf 可独立导入是刻意的）。

### 13. `regression.py:41-233`：CASES 清单的注释已与条目脱节

- 191 行、49 条、79 行注释无空行分隔；460b3c8 注销 73 个检查后注释原样留下，出现成片「注释描述已注销用例、下面紧跟另一条」。
- `DEP_CN["redis"]` 与 `_probe_redis` 是死代码（没有任何 case 依赖 redis），`c[3]` 是魔法下标。
- 改法：删退役话题注释（55-56、61-62、79-81、86-92、97-99、115、126-136、181-182），保留与 case 对得上的；删 redis 探针；`c[3]` 改 `used = {dep for *_, dep in CASES}`。NamedTuple 可选、排后面。

### 14. `document_admin.py:411-413` 与 `importing/api.py:556,604`：docstring 写错存储

- 写着「Milvus、SQLite、output、MinIO」「四处」，实际是 MongoDB、五处（Milvus/Neo4j/MinIO/Mongo/本地 output）。`implementation.md:484` 已是正确表述。
- 改法：只改文档，零风险。
- 顺带一个真 bug（单独立 fix）：`_revoke_milvus` 某集合删除抛异常时只把 `"失败：{e}"` 塞进 detail，仍返回 `{"ok": True}`，导致 `success=true`、前端显示「已撤回」，但切片还在。

### 15. `importing/state.py:46,79`、`node_item_name_recognition.py:64`：死字段

- `embeddings_content` 声明 + 默认值，全仓无读写，还把 `implementation.md:213-214` 带错。
- `state.get("file_name", "")` 兜底：全仓无人写这个键，永远取不到；真正生效的是下一行 `chunks[0]["file_title"]`。
- 改法：删两处死字段与兜底，同一提交修正 `implementation.md` 对应段落。

### 16. `mongo_history_clients.py:187-196`、`main_agent.py:513-524`：类型注解与重复构造

- 五个 `List[...]` 参数默认 `None`，三个 `str` 参数默认 `None`，标注全错。
- `main_agent` 把 `ProductCard` 的 10 个键逐个 `str(x or "")` 手工拼一遍，字段集靠人记。
- 改法：参数改 `Optional[...]`；`main_agent` 改 `ProductCard(...).to_dict()`（`formatter.py:68` 已有同款写法）。以后 `ProductCard` 加字段，这里漏写会当场 `TypeError`，而不是静默少键。

### 17. `task_utils.py:177/203/224`：表达式 lambda 承载副作用

- `lambda: _mem_sets.setdefault(key, {}).__setitem__(member, None)` 需要读者同时懂 `setdefault` 返回值和 dunder 赋值。
- 改法：只把这 3 处改成具名局部函数 `def mem_op(): ...`，纯读的 lambda 保持原样；不要抽 `_MemoryTaskStore` 类，也不改 `_run` 参数顺序（4 处 `lambda: None` 的内存写入在调用前已完成，套不进「mem_op 是降级路径」的模型）。

### 18. `node_retrieval_gate.py`：`retry` 一词两义

- `verdict == "retry"` 表示「判定器认为证据不足」，`next == "retry"` 表示「路由真的再检索一轮」；两者共存于同一个 `retrieval_judge` dict，gate 还专门写了一段 `stop_reason` 解释「verdict=retry 但 next=answer」。
- 改法：先只做消歧重命名——键 `next` → `next_route`，路由值 `"retry"` → `"retrieve"`，约 10 处，全在本链路内，不经过 gRPC、不接 checkpointer。TypedDict/Literal 作为可选的第二步（本仓库没有类型检查器，只在 IDE 生效）。

### 19. `node_item_name_recognition.py:244-366`：docstring 与返回契约不符

- 第 254 行写「幂等策略（两层）」，函数体已到「幂等性处理3」（先来先占）。
- 第 262 行写「True 表示已写入，False 表示跳过」，但 skip 分支实际 `return True`；`importing/api.py` 的 `_import_result_problem` 要求 `item_name_saved is True`，谁照 docstring「修正」成 False，产品导入会整体失败。
- 改法：修 docstring（三层、返回契约）；删 342/360 两处冗余 `state["item_name"] = item_name`（`step_4` 第 200 行已无条件写），去掉 `state` 参数；311-315 三引号块改 `#` 注释。三函数拆分留到要改策略时。

---

## P1：结构性改动，收益高但要单独排期（M）

### 20. `main_agent.py:202-335`：`_rag_task` 134 行做 5 件事

- 组子图 state、父子两套记账（**两次重复 `invoke` + `snapshot`**）、57 行结局/证据采集（最深 5 层）、配图收集、兜底文案。
- 只做两处同文件纯搬运：
  1. `_invoke_rag_subgraph(state_in, sid) -> (final, stage_ms, sub_usage)`，消掉重复 invoke；
  2. `_build_sub_outcome(final, *, question, sid, sub_usage, stage_ms, capture) -> dict`，把 16 键采集搬成纯函数。
- `_rag_task` 降到约 55-60 行，读起来是「建 state → 调子图 → 记结局 → 收配图 → 兜底 → 返回」一条线。
- **不要**做 `SubOutcome(TypedDict)`（没有类型检查器，还要改 `eval/judge.py` 等消费方），也不要把 4 行兜底话术抽出去。

### 21. `main_agent.py:954` 与 9 处 return：`run_main_agent` 返回契约靠人肉维护

- docstring 只列 8 个键，实际最多 12 个；9 处 return 各拼一份，键集合不同（guard/safety 6 个、form 11 个、finalize 12 个、internal_event 最少 3 个）。
- 表单分支返回值恒 `"answered"`，运行记录却写 `"answered" if ok else "error"`——口径分裂，**不要**在重构里顺带改，单独讨论。
- 改法：照抄 `events.py` 的 `FINAL_FIELDS + build_final_event` 模式：定义 `TURN_RESULT_FIELDS` + `build_turn_result(**overrides)`，9 处 return 统一走它；加一条 pytest 断言每个键都存在（写法同 `test_event_checks.py`）。`outcome` 不要默认成 `"answered"`，避免忘传也显得成功。

### 22. `product_resolver.py`：产品解析结果 3 套键集

- `empty_result` 7 键、`_confirmed` 12 键、`_candidates` 10 键；`node_item_name_confirm.py:693-703` 又重拼第 4 套。`product_ids` 与 `model_names` 全仓零读取，`product_ids` 还把模块注释带偏成「用 product_id 过滤」。
- 改法：声明 `ResolvedProduct(TypedDict)`，三个构造器补齐全部键；删两个死字段并修正注释；把 693-703 抽成 `_align_result_from_resolved(resolved)` 并写一行字段映射。**不要**改 `item_names` 键名，也不要让 `step_6` 直接消费 resolver 结构（会连带 3 个测试文件）。

### 23. `importing/state.py`：切片 DTO 无形状

- `chunks: list`，字段全靠 7 个节点各自 `chunk.get("...")`；同一份切片还叫 `chunks_json_data` / `texts_to_embed` / `sections` / `usable`。
- 改法：定义 `Chunk(TypedDict, total=False)`，按「切分/产品名/向量/稳定键/政策」分组注释，`chunks: List[Chunk]`；只给真正收发切片列表的 step 函数加注解。**不要**同一提交重命名那 4 个变量（纯装饰、撑大 diff），也**不要**改 dataclass（破坏 LangGraph 检查点与 Milvus payload）。

### 24. `mongo_run_clients.py`：`query_runs` 26 个字段无契约

- `save_query_run(record: Dict[str, Any])`；4 处写入 11/11/12/25 键，读取侧全 `.get`。注释里的 `segment=resume` 已过期。
- 改法：定义 `QueryRunRecord(TypedDict, total=False)`（26 字段 + `datetime`，按写入路径分组注释），只改 `save_query_run` / `list_query_runs` 两个签名，4 个调用点一字不动；再加 5 行白名单 warning，未知键记日志不抛错。**不要**做 `build_query_run_record(**overrides)`（仍是裸 dict，拼错照样静默）。

### 25. `its_mygo_client.py:45-128`：`call()` 84 行，三份重试收尾

- 同一段「还有次数就退避，否则返回 transient」在 76-79、92-95、118-121 各写一遍，只差日志文案。
- 改法：抽一个模块级 `_retry_pause(attempt, attempts) -> bool`，三处改为 `if _retry_pause(...): continue; return None, ToolError(...)`；顺手 `-> tuple` 改 `tuple[Any, str]`。
- **先补一条 body code 503 的回归**（现有六例不覆盖 115-121 分支）。不要用 `_is_transient(resp)`（诱导二次解析 body），也不要 `Literal["GET","POST"]`（与 `.upper()` 冲突）。

### 26. `node_answer_output.py:606-764`：单节点 159 行

- 一个 try 里串了前置短路、无证据兜底、章节扩展、8 参数 prompt、模型生成与流式、泄漏护栏、异常分级、任务记账。
- 验证结论是「later」：拆分本身有行为风险，而现有回归覆盖有限。**若要做**，先补节点级测试，再按「预检/生成/推送」三段抽，不要一次大改。

### 27. `query_service.py` 与 `grpc_service.py` 的事件分发

- 两个桥接层各写一份 `if event.type == ...`，新增事件只补一条链路很容易漏。`events.py` 已有 `FINAL_FIELDS` 收口，可把事件类型也收成枚举/常量。
- 验证结论是「later」：改动跨 HTTP/gRPC 两条链路，需要契约级回归。

---

## P2：项目级杠杆（比逐文件改注释收益更大）

### 28. 让 ruff 真正生效

- `pyproject.toml` 只开 `E4/E7/E9/F`，`E501` 忽略；环境里 `uv run ruff` 报 `program not found`，CI 只跑 pytest + regression——**配置了但没执行**。
- 建议顺序：
  1. 把 `ruff` 加进 `[dependency-groups] dev`，CI 加一步 `uv run --frozen ruff check .`；
  2. 先修当前 10 个 F401（`main_agent.py` 8 个、`graph.py` 1 个 `usage_context`、`mongo_checkpoint_clients.py` 1 个 `os`）；
  3. 再逐批开 `I`（import 排序）、`B`（bugbear）、`UP`（pyupgrade）、`SIM`、`RUF`；每开一批单独提交，避免一次性大 diff。

### 29. 引入类型检查（先窄后宽）

- 仓库没有 `pyrightconfig.json` / `mypy.ini`，`pyproject` 的 dev 依赖只有 pytest。
- 不建议全仓开：先只检查 `app/clients/`、`app/agent/capabilities/*/domain/`、`app/importing/state.py` 这些「形状契约」最集中的地方，用 `pyright --level error` 起步；跑通后再扩大。
- 这一条与 P1 的 TypedDict 改动是配套的：没有检查器，TypedDict 只提供 IDE 补全，不会在 CI 拦错误。

### 30. 测试跳过语义统一

- `__SKIP__`、`return []`、`problems.append`、conftest 的 `except Exception: return False` 四种写法并存。
- 已在 P0 #11 给最小改法；长期把 `_assert_passed` 放进 `tests/conftest.py`，各 `*_checks.py` 复用。

### 31. 文档与代码一致性

- `docs/structure.md` §8 已列 5 条结构待办（core/utils 拆分、main_agent 拆分、product_kb ports 等），本次审查确认仍然有效，不重复列。
- 已知过期点（2026-12-04 复核）：`embeddings_content`、`segment=resume`、
  SQLite/四处、「字面匹配优先」均已在第 1～3 批顺手修正，当前无已知过期点。
  改代码时发现新的过期点继续顺手修正，不要单独开文档 PR。

---

## 不建议做（审查中明确否掉的）

1. **`query_service.query()` 81 行判「不建议改」**：它确实是 Controller 方法 + 两个分支，但流式/非流式返回结构本就不同，强行合并会让两条流程更难读。
2. **不要为统一而统一**：`rrf_chunks` / `kg_chunks` 是 RRF 之前的原始切片，不是 `RetrievedDoc`；把三处文档构造硬统一成 `build_local_doc` 需要额外开关，复杂度大于收益。
3. **不要用 dataclass 替换所有 `{"ok": ...}` 结果 dict**：`document_admin` 的 dataclass 会给失败分支补出不存在字段、吞掉 `disabled`，响应体反而变形；写清契约注释即可。
4. **不要给 3-5 行、单次使用的代码造类/Protocol/工厂**：`_product_missing_is_acceptable(capped)`、`_MemoryTaskStore`、`DraftResult` 都属于这一类。
5. **不要一次重构 8 个导入节点**：先修死字段与注释，TypedDict 单独一次提交。

---

## 建议的执行顺序

| 批次 | 内容 | 验证 |
|---|---|---|
| 第 1 批（半天） | P0 #1、#2、#3、#8、#9、#10、#14、#15 | `pytest -q` + 导入耗时对比 + `ruff --select F,E9` |
| 第 2 批（1 天） | P0 #4、#5、#7、#11、#12、#13、#16、#17、#18、#19 | 每项独立提交；`pytest tests/regression` + `python -m app.core.regression` |
| 第 3 批（2-3 天） | P1 #20、#21、#22、#23、#24、#25 | 先补测试再动结构；`pytest -q` + 真实问答冒烟 |
| 第 4 批（持续） | P2 #28、#29、#30 | CI 加 ruff；pyright 先窄范围 |

原则：**一次只做一个主题，一个逻辑自洽的改动一次提交**；重构不混进功能改动；每批结束跑全量测试 + 一次真实问答。

---

## 完成记录（2026-12-04）

| 批次 | 提交 | 验证 |
|---|---|---|
| 第 1 批 | `0937b4e` | `pytest -q` 128 passed / 23 skipped |
| 第 2 批 | `bb074f7` `3478d58` `2c4ed49` `a310c21` `8afc3f9` `3e212a4` `1bd8706` `98525a2` | `pytest -q` 128 / 22；`app.core.regression` 42 通过 / 7 跳过 |
| 第 3 批 | `3ed8534`（#20）`ef06249`（#21）`2a5d768`（#24）`b2dd0af`（#22）`bbb9b33`（#23）`4456450` + `012fb72`（#25） | `pytest -q` 150 / 22；`app.core.regression` 42 / 7 / 0；每项独立提交，新增 6 个单测/回归用例文件或检查 |
| 顺带修复 | `9116f2b` | `agent_pb2_grpc.py` 的 RPC 注释乱码（protoc 按 GBK 读 UTF-8 proto 所致），从 proto 重新生成 |
| 第三批审查收尾 | `375abcb`（测试）+ `4592f04`（注释）+ `a5e33c7`（文档） | `pytest -q` 155 / 22；`app.core.regression` 42 / 7 / 0 |
| 知识缺口顶层 no_match | `614dd5a` | 全部子图派发都 no_match 时提升为顶层结局，见 HANDOFF §3.132；`pytest -q` 156 / 22 |
| 第 4 批 #30 测试跳过语义 | `1fee827` | `__SKIP__` 语义收口到 `tests/conftest.py` 的 `assert_passed` fixture，7 个检查入口复用；`pytest -q` 157 / 22，见 HANDOFF §3.133 |
| 框架复用审计 | `0fb6136` `1a53808` `710d5da` `eea9f0c` `edbfe08` `0365ac2` | 6 项重复实现收口：LLM JSON 解析、死限速器、BM25 打分、熔断窗口、文本工具、依赖探活；`pytest -q` 169 / 22；`app.core.regression` 42 / 7 / 0；见 HANDOFF §3.134 |

第 3 批每项都按复核意见先补测试再动结构；`capture_evidence` 接线、返回键集、
解析器键集、切片字段读取、运行记录字段、重试退避序列都有自动断言。
独立复核后又补了一轮断言加固与文档校正（见上方几行），并记录了知识缺口报表的
既有语义缺口（顶层 `outcome` 不写 `no_match`）；该缺口随后已按用户决定修复
（HANDOFF §3.132）。

**真实问答冒烟（2026-12-05 补跑）**：dev-infra 拉起 Mongo/Redis/Milvus 后，主 agent
真跑两轮问答 —— 首轮「Brother HAK 180 烫金机怎么安装烫金膜盒？」→ `answered`
（topk_local=10、topk_web=0、9 次模型调用），追问「那半幅的呢？」→ `answered`
（正确给出半幅安装要点，多轮上下文生效，10 次调用）；输入护栏 → `blocked`、
敏感主题 → `rejected`（两者均 0 次模型调用）。返回值 `sub_outcomes` 16 键、
落库 15 键（evidence 已剥离），`query_runs` 与 `llm_usage` 记账口径不变；
`chat_message` / `query_runs` / `llm_usage` / Redis 测试数据已按 `smoke_` 前缀清理干净。
HTTP 层：`/health` 200、未登录 `/sessions` 401、错密钥 `/login` 401。

