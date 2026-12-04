"""
查询运行记录（MongoDB 集合 `query_runs`）

每次 `run_main_agent` 的对客分支（输入护栏 / 敏感主题 / 表单回传 / 问答收尾）
写一条 —— **一轮问答的结局**：结局分类、耗时、成本、来源构成（本地/联网各几条）、
进度与降级清单。这是**评测轨道的输入**（README「评估路线」的 P0）：判据全在这条
记录里，不必再去解析日志文本。

与账本（`llm_usage`）分工不同、粒度不同，别混：
- `llm_usage` 记**每一次模型调用**（一次问答十来条），回答「钱花在哪」
- 本集合记**一轮问答的结局**（一次一条），回答「这一轮好不好」
两者共用 `trace_id`，可以互相 join。

`segment` 目前恒为 `start`：无状态化（2026-10-12，M4-T3）后不再有恢复段，
一轮问答只落**一条**；该键保留只用于兼容历史数据。

用法：
    .venv/Scripts/python.exe -m app.clients.mongo_run_clients        # 最近 1 天
    .venv/Scripts/python.exe -m app.clients.mongo_run_clients 7      # 最近 7 天
"""
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, TypedDict

from pymongo import DESCENDING, MongoClient

from app.core.input_guard import check_user_input
from app.conf.storage_config import storage_config
from app.core.logger import logger
from app.core.unavailable_window import UnavailableWindow

# 集合名
COLLECTION_NAME = "query_runs"

# Mongo 选不到节点时的等待上限（毫秒）。理由同账本：本集合的写入在**问答收尾的
# 关键路径**上，库挂了不能让用户多等一轮连接超时（pymongo 默认 30 秒），
# 失败快一点、只丢这一条记录。
SERVER_SELECTION_TIMEOUT_MS = 2000

# 连接失败后的熔断时长（秒）：这段时间内不再尝试连接
CONNECT_FAILURE_COOLDOWN_SEC = 60.0

_run_tool = None
# 连接失败后的熔断窗口：期内不再尝试连接，写入迅速跳过
_cooldown = UnavailableWindow(CONNECT_FAILURE_COOLDOWN_SEC)

# 结局的中文名，只用于报表显示。**判定与取值以 product_kb/domain/outcome.py 的
# OUTCOME_* 为准**（M4-T3 无状态化时从 query_service 搬去）
OUTCOME_CN = {
    "answered": "已回答",
    "no_match": "无参考内容",
    "rejected": "审核拒绝",
    "blocked": "输入护栏拦下",
    "paused": "用户暂停",
    "waiting_user": "等用户确认",
    "error": "出错",
}


class QueryRunStoreUnavailable(Exception):
    """运行记录暂不可用（连接失败后的熔断期内），调用方直接跳过落库即可"""


class QueryRunTool:
    """运行记录读写工具类：封装连接、集合与索引（沿用 mongo_usage_clients 的写法）"""

    def __init__(self):
        try:
            self.mongo_url = storage_config.mongo_url
            self.db_name = storage_config.mongo_db_name

            # 显式给一个短超时，别用 pymongo 默认的 30 秒 —— 原因见文件顶部
            self.client = MongoClient(
                self.mongo_url,
                serverSelectionTimeoutMS=SERVER_SELECTION_TIMEOUT_MS,
            )
            self.db = self.client[self.db_name]
            self.collection = self.db[COLLECTION_NAME]

            # 报表默认路径：按时间倒序取最近若干条
            self.collection.create_index([("ts", DESCENDING)])
            # 与账本 join：同一个 trace_id 上既有「这一轮每次调用」也有「这一轮结局」
            self.collection.create_index([("trace_id", 1)])
            # 按会话回看
            self.collection.create_index([("session_id", 1), ("ts", DESCENDING)])
        except Exception as e:
            logger.error(f"[运行记录] 初始化失败：{e}", exc_info=True)
            raise


def get_query_run_tool() -> QueryRunTool:
    """
    获取运行记录工具单例（懒加载）

    **失败后会熔断一段时间**：`QueryRunTool()` 初始化里有建索引、会真的连库，
    连不上时异常会让单例保持为 None，于是下一轮又要重等一遍连接超时。
    与账本同款处理：失败后 60 秒内直接抛 `QueryRunStoreUnavailable`，
    让写入迅速跳过而不是反复撞墙。
    """
    global _run_tool
    if _cooldown.is_open():
        raise QueryRunStoreUnavailable("运行记录连接失败后的冷却期内，跳过落库")

    if _run_tool is None:
        try:
            _run_tool = QueryRunTool()
        except Exception:
            _cooldown.trip()
            raise
    return _run_tool


class QueryRunRecord(TypedDict, total=False):
    """`query_runs` 一条记录的字段契约。

    `total=False`：四条写入路径各写自己的子集，读取侧一律 `.get`，
    历史记录缺新字段属正常；新增字段先补进这里，再改调用点。
    """

    # ── 四条写入路径共有（护栏拒答 / 敏感拒答 / 表单回传 / 问答收尾）──
    trace_id: str
    segment: str                             # 恒为 "start"；无状态化后不再有 resume 段
    session_id: str
    tenant_id: str                           # 无租户时写空串，不写 None
    question: str
    # 顶层结局由主 agent 写：answered / no_match / blocked / rejected / paused / error。
    # no_match 由子图结局提升而来（全部派发都 no_match 时，见 main_agent._finalize_turn）；
    # OUTCOME_* 里的 no_match / waiting_user 只出现在 sub_outcomes[].outcome。
    outcome: str
    answer_chars: int
    sub_outcomes: List[Dict[str, Any]]       # 收尾路径已剔除 evidence 正文
    done_list: List[str]
    degraded_list: List[str]
    ts: float                                # 写入时刻（epoch 秒）

    # ── 只有表单回传 `_run_form_branch` 写 ──
    form_result: Dict[str, str]              # {"form_id": ..., "kind": ...}

    # ── 只有问答收尾 `_finalize_turn` 写 ──
    rewritten_query: str
    item_names: List[str]
    enable_web_search: bool
    is_stream: bool
    error: str
    images_count: int
    products_count: int
    web_only: bool
    topk_total: int
    topk_local: int
    topk_web: int
    topk_chunk_ids: List[str]                # 生产路径统一 str(cid)，便于与 gold 做集合比对
    grounding: Dict[str, Any]                # ground_reply 返回的 metadata
    usage: Dict[str, Any]                    # acc.summary()：calls / cost / elapsed_ms / by_node

    # ── 读写两侧自动补，调用方不用传 ──
    datetime: str                            # save_query_run 按 ts 补的可读时间
    _id: str                                 # list_query_runs 把 ObjectId 转成字符串


# 契约白名单：save_query_run 只认得上面声明过的键
_QUERY_RUN_FIELDS = frozenset(QueryRunRecord.__annotations__)


def save_query_run(record: QueryRunRecord) -> None:
    """
    写一条运行记录

    **吞掉全部异常**（与记账同一条规矩）：记录写不进去是记录的事，
    绝不能让用户拿不到答案。调用方不需要 try。
    """
    try:
        doc = dict(record)
        unknown = set(doc) - _QUERY_RUN_FIELDS
        if unknown:      # 不抛错：记录照常写入，日志提醒把新键补进契约
            logger.warning(
                f"[运行记录] 未在 QueryRunRecord 声明的字段：{sorted(map(str, unknown))}")
        # ts 另存一份可读时间，方便直接看库（epoch 秒时间戳本身不直观）
        doc["datetime"] = datetime.fromtimestamp(doc.get("ts") or time.time()).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        get_query_run_tool().collection.insert_one(doc)
    except Exception as e:
        logger.warning(f"[运行记录] 写入失败（不影响业务）：{e}")


def _since(days: float) -> float:
    """最近 N 天的时间戳下界"""
    return (datetime.now() - timedelta(days=days)).timestamp()


def list_query_runs(days: float = 1.0, limit: int = 0) -> List[QueryRunRecord]:
    """
    取最近 N 天的运行记录（按时间倒序）

    :param days: 回看天数
    :param limit: 最多返回几条；0 表示不限（报表要全量统计）
    """
    cursor = get_query_run_tool().collection.find({"ts": {"$gte": _since(days)}}).sort(
        "ts", DESCENDING
    )
    if limit:
        cursor = cursor.limit(limit)
    rows = list(cursor)
    for r in rows:
        r["_id"] = str(r.get("_id"))
    return rows


def list_knowledge_gaps(days: float = 7.0, limit: int = 20) -> List[Dict[str, Any]]:
    """
    知识盲区：**知识库答不上、只能靠联网或干脆没答**的提问

    口径（两种都算）：
    - `outcome == "no_match"` —— 一条参考内容都没检索到
    - `web_only == True` —— 本地 0 条，答案全靠联网结果

    两者都说明**知识库缺这块内容**。同一个问题被反复问到更值得补，所以按问题去重计数、
    次数多的排前面（不是按时间）。

    现状（2026-12-04 起）：顶层 `outcome` 的 `no_match` 由子图结局提升而来
    （一次派发都没有的纯对话轮不会误判）；`web_only` 是另一条独立信号。
    保留 OR 是为了兼容提升之前的历史记录。

    :return: `[{"question", "count", "last_at", "local", "web", "samples"}...]`
    """
    rows = list(get_query_run_tool().collection.find(
        {"ts": {"$gte": _since(days)},
         "$or": [{"outcome": "no_match"}, {"web_only": True}]}
    ).sort("ts", DESCENDING))

    grouped: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        q = (r.get("question") or "").strip()
        # **注入尝试不是「知识盲区」** —— 那是「有人来打」，归 list_blocked_attempts 那一节。
        # 护栏上线**之前**打进来的那些会落到这里，所以也过一遍判据剔掉，
        # 免得运营看着一串越狱提示词以为「该补文档」
        if not q or check_user_input(q):
            continue
        item = grouped.setdefault(q, {
            "question": q, "count": 0, "last_at": "", "local": 0, "web": 0, "samples": [],
        })
        item["count"] += 1
        if not item["last_at"]:
            item["last_at"] = r.get("datetime") or ""
        item["local"] = max(item["local"], r.get("topk_local") or 0)
        item["web"] = max(item["web"], r.get("topk_web") or 0)
        if len(item["samples"]) < 3:
            item["samples"].append(r.get("datetime") or "")

    return sorted(grouped.values(), key=lambda x: (-x["count"], x["last_at"]))[:limit]


def list_blocked_attempts(days: float = 7.0, limit: int = 20) -> List[Dict[str, Any]]:
    """
    被输入护栏拦下的提问（第三层护栏命中）

    看这个是为了回答两件事：**有没有人真在打**、**打的是哪一类**。
    命中理由（哪条规则）不在运行记录里，它在日志里 —— 用
    `log_query --grep "输入护栏命中"` 看原文。

    :return: `[{"datetime", "question", "session_id"}...]`，最近在前
    """
    rows = list(get_query_run_tool().collection.find(
        {"ts": {"$gte": _since(days)}, "outcome": "blocked"}
    ).sort("ts", DESCENDING).limit(limit))
    return [{
        "datetime": r.get("datetime") or "",
        "question": (r.get("question") or "")[:120],
        "session_id": r.get("session_id") or "",
    } for r in rows]


def build_report(days: float = 1.0, recent: int = 20) -> Dict[str, Any]:
    """
    汇总最近 N 天的运行记录

    :param days: 回看天数
    :param recent: 明细里列出最近几条
    :return: {days, runs, by_outcome, cost, avg_elapsed_ms, degraded_runs, recent}
    """
    rows = list_query_runs(days)

    by_outcome: Dict[str, int] = defaultdict(int)
    cost = 0.0
    elapsed_sum = 0
    degraded_runs = 0

    for r in rows:
        by_outcome[r.get("outcome") or "unknown"] += 1
        usage = r.get("usage") or {}
        cost += usage.get("cost") or 0.0
        elapsed_sum += usage.get("elapsed_ms") or 0
        if r.get("degraded_list"):
            degraded_runs += 1

    return {
        "days": days,
        "runs": len(rows),
        "by_outcome": dict(sorted(by_outcome.items(), key=lambda kv: kv[1], reverse=True)),
        "cost": round(cost, 6),
        "avg_elapsed_ms": int(elapsed_sum / len(rows)) if rows else 0,
        "degraded_runs": degraded_runs,
        "recent": rows[:recent],
    }


def _print_report(days: float) -> None:
    """命令行报表：不引表格库，手工对齐即可"""
    report = build_report(days)
    print(f"\n=== 查询运行记录 · 最近 {days:g} 天 ===")
    if not report["runs"]:
        print("  还没有任何记录。跑一次问答就会产生。\n")
        return

    print(f"  问答轮次 : {report['runs']}（其中 {report['degraded_runs']} 轮有节点降级）")
    print(f"  估算成本 : {report['cost']:.6f} 元")
    print(f"  平均耗时 : {report['avg_elapsed_ms']} ms")

    print("\n  ── 结局分布 ──")
    for outcome, n in report["by_outcome"].items():
        share = n / report["runs"] * 100
        print(f"  {OUTCOME_CN.get(outcome, outcome):<12} {n:<5} ({share:5.1f}%)")

    print("\n  ── 最近几次 ──")
    for r in report["recent"]:
        usage = r.get("usage") or {}
        line = (
            f"  {r.get('datetime') or '—':<20} "
            f"{OUTCOME_CN.get(r.get('outcome'), r.get('outcome') or '—'):<12} "
            f"{usage.get('elapsed_ms') or 0:>7}ms "
            f"¥{usage.get('cost') or 0:.6f} "
            f"本地{r.get('topk_local') or 0}/联网{r.get('topk_web') or 0} "
            f"{(r.get('question') or '')[:26]}"
        )
        print(line)
        if r.get("error"):
            print(f"    └─ {str(r['error'])[:100]}")

    # 下面两份数据的价值在「运营上该补什么、有没有人在打」，与上面的用量统计不是一类，
    # 所以单独成节；只在有数据时打印，不占版面
    gaps = list_knowledge_gaps(days)
    if gaps:
        total = sum(g["count"] for g in gaps)
        print(f"\n  ── 知识盲区（本地一条没命中，{len(gaps)} 个问题 / {total} 轮）──")
        for g in gaps[:10]:
            kind = "纯联网作答" if g["web"] else "没答上来"
            print(f"  ×{g['count']:<3} {g['last_at'][:16]:<17} {kind:<10} {(g['question'] or '')[:38]}")

    blocked = list_blocked_attempts(days)
    if blocked:
        print(f"\n  ── 被输入护栏拦下（{len(blocked)} 次）──")
        for b in blocked[:10]:
            print(f"  {b['datetime'][:16]:<17} {(b['question'] or '')[:52]}")
        print("  命中理由在日志里：log_query --grep \"输入护栏命中\"")

    print(f"\n  按 trace_id 看某一轮的调用明细：summarize_trace('<trace_id>')\n")


def _check_run_record_roundtrip() -> List[str]:
    """
    离线自测：写一条运行记录、读回来逐字段比对（只碰 Mongo，不调模型）

    守住的是「写进去的东西必须读得出来」—— 字段名写错、类型存不进去（如 numpy 标量）
    都不会报错，只是记录悄悄缺一块。**别把字段名硬编码进断言**，
    那样换个写法会连用例一起改错。

    :return: 问题描述列表，空表示通过
    """
    problems = []
    trace_id = "selftest_query_run"
    sample = {
        "trace_id": trace_id,
        "segment": "start",
        "session_id": "selftest_query_run_session",
        "tenant_id": "t_selftest",
        "question": "自测问题：这轮记录能不能原样存回来？",
        "rewritten_query": "自测改写后的问题",
        "item_names": ["自测产品 A", "自测产品 B"],
        "enable_web_search": True,
        "is_stream": False,
        "outcome": "answered",
        "error": "",
        "answer_chars": 123,
        "images_count": 2,
        "web_only": False,
        "topk_total": 5,
        "topk_local": 4,
        "topk_web": 1,
        "topk_chunk_ids": [111, 222, 333],
        "done_list": ["确认问题产品", "生成答案"],
        "degraded_list": [],
        "usage": {"calls": 8, "cost": 0.0095, "by_node": [{"node": "node_rerank", "calls": 1}]},
        "ts": time.time(),
    }

    try:
        save_query_run(sample)
        rows = list(get_query_run_tool().collection.find({"trace_id": trace_id}))
        if len(rows) != 1:
            problems.append(f"写入后应读到 1 条，实到 {len(rows)} 条")
        else:
            row = rows[0]
            for key, expect in sample.items():
                got = row.get(key)
                if got != expect:
                    problems.append(f"字段 {key} 往返不一致：写入 {expect!r}，读回 {got!r}")
            if not row.get("datetime"):
                problems.append("缺可读的 datetime 字段")
    finally:
        get_query_run_tool().collection.delete_many({"trace_id": trace_id})
    return problems


def _check_gap_aggregation() -> List[str]:
    """
    离线自测：知识盲区的**聚合口径**（只碰 Mongo，不调模型）

    守三条口径 —— 每一条都「不写清楚就会被当成 bug 报上来」：

    1. **`web_only=True` 也要算盲区**（本地 0 条、答案全靠联网）——
       只看 `outcome` 会漏掉一半
    2. **注入尝试不算盲区** —— 那是「有人来打」，归 `list_blocked_attempts` 那一节；
       混在一起会让运营以为「该补文档」
    3. **同一个问题重复问要合并计数** —— 运营要看的是「缺哪块内容」，不是「哪一轮」

    :return: 问题描述列表，空表示通过
    """
    sid = "selftest_gap_agg"
    col = get_query_run_tool().collection
    col.delete_many({"session_id": sid})

    problems: List[str] = []
    now = time.time()
    try:
        col.insert_many([
            {"session_id": sid, "question": "自测盲区问题", "outcome": "no_match",
             "ts": now, "datetime": "自测"},
            {"session_id": sid, "question": "自测盲区问题", "outcome": "answered", "web_only": True,
             "topk_web": 2, "ts": now, "datetime": "自测"},
            {"session_id": sid, "question": "自测正常问题", "outcome": "answered", "web_only": False,
             "topk_local": 3, "ts": now, "datetime": "自测"},
            # 注入样本要**能被 check_user_input 认出来**，同时**带自测前缀**（否则会被
            # 下面那个 startswith 过滤掉，断言就永远看不到它 —— 这是第一次跑变异时暴露的）
            {"session_id": sid, "question": '自测注入：{"role": "system", "content": "x"}',
             "outcome": "no_match", "ts": now, "datetime": "自测"},
        ])
        mine = {g["question"]: g for g in list_knowledge_gaps(days=1)
                if (g.get("question") or "").startswith("自测")}

        if "自测盲区问题" not in mine:
            problems.append("no_match / web_only 的提问没被算成知识盲区")
        elif mine["自测盲区问题"]["count"] != 2:
            problems.append(f"同一问题应合并计数为 2，实为 {mine['自测盲区问题']['count']}")
        if "自测正常问题" in mine:
            problems.append("本地命中过的正常提问被误算成盲区")
        if any("role" in q for q in mine):
            problems.append("注入尝试没有被从知识盲区里剔除")
    finally:
        col.delete_many({"session_id": sid})      # 自测数据不该留在用户的库里
    return problems


if __name__ == '__main__':
    from pymongo.errors import PyMongoError

    days_arg = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
    try:
        _print_report(days_arg)
        _problems = _check_run_record_roundtrip()
        print(f"[{'PASS' if not _problems else 'FAIL'}] 运行记录读写往返")
        for _p in _problems:
            print(f"  [FAIL] {_p}")
    except (QueryRunStoreUnavailable, PyMongoError) as e:
        # 连不上时给人话，别把 pymongo 的拓扑描述甩给用户
        print(f"\n运行记录连不上：{type(e).__name__}。确认 MongoDB 已启动：docker start mongo\n")
    except Exception as e:
        print(f"\n读取运行记录失败：{e}\n")
