"""app.importing.nodes.node_document_split 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.importing.nodes.node_document_split as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_heading_path() -> list:
    """回归：section_path 用真实 Markdown 标题层级，不再退化成单标题。"""
    problems = []
    md = (
        "前言\n"
        "# 手册\n"
        "开头\n"
        "## 3 安装\n"
        "安装正文\n"
        "### 3.1 全幅\n"
        "全幅步骤\n"
        "## 4 维护\n"
        "维护正文\n"
    )
    secs, _ = step2_split_by_title(md, "某文档")
    by_title = {s.get("title"): s for s in secs}
    expected = {
        "## 3 安装": "# 手册 > ## 3 安装",
        "### 3.1 全幅": "# 手册 > ## 3 安装 > ### 3.1 全幅",
        "## 4 维护": "# 手册 > ## 4 维护",
    }
    for title, path in expected.items():
        got = (by_title.get(title) or {}).get("heading_path")
        if got != path:
            problems.append(f"{title} 的 heading_path 应为 {path!r}，实得 {got!r}")
    if (by_title.get("某文档") or {}).get("heading_path"):
        problems.append("前言不应凭空生成标题路径")

    section = {
        "title": "### 3.1 全幅",
        "heading_path": "# 手册 > ## 3 安装 > ### 3.1 全幅",
        "content": "很长的一步。" * 100,
        "file_title": "某文档",
    }
    subs = split_long_section(section, 300)
    if len(subs) <= 1:
        problems.append("长章节没有被切开，测试样本无效")
    if any(s.get("heading_path") != section["heading_path"] for s in subs):
        problems.append("长章节切分后丢了 heading_path")
    return problems


def _check_preamble_kept() -> list:
    """
    离线自测：**第一个标题之前的内容不能丢**（纯逻辑，不依赖任何服务）

    守的回归（2026-10-06 实测踩到）：`step2_split_by_title` 遇到第一个标题时
    `current_title` 还是空串，那个 `if current_title:` 不成立，攒着前言的那个
    `current_lines` 被下一行直接覆盖 —— **不报错、不告警，整段消失**。

    代价实测：GS3104T 键盘说明书丢了 **2804 字（占全文 79%）**，而用户要问的
    「灯光样式怎么调」答案正在里面 —— 用户以为是「检索不准」，**其实是库里根本没有**。
    同一批还有 Aolynk(466 字)、万用表(283 字) 中招。
    说明书最常见的开头恰好是**一张没有标题的规格/图例表**，所以「表格多的文档」命中率特别高。

    三类都要覆盖，缺一不可：

    - 有前言 + 有标题（绝大多数手册）
    - **整篇一个标题都没有**（否则整份文档都进不了库）
    - 没有前言（别反过来凭空塞一个空段）

    :return: 问题描述列表，空表示通过
    """
    problems = []

    def _joined(secs):
        return "\n".join(s.get("content") or "" for s in secs)

    # 1. 有前言：前言与标题下的正文都要在，且恰好两段
    secs, _ = step2_split_by_title(
        "开头这段没有标题\n第二行也一样\n\n# 第一个标题\n标题下的正文\n", "某文档")
    text = _joined(secs)
    if "开头这段没有标题" not in text:
        problems.append("第一个标题之前的内容被丢了（前言整段消失）")
    if "标题下的正文" not in text:
        problems.append("标题下的正文被丢了")
    if len(secs) != 2:
        problems.append(f"应切出 2 段（前言 + 标题段），实际 {len(secs)}")

    # 2. 整篇没有标题：不能一段都不产出（否则整份文档进不了库）
    secs2, _ = step2_split_by_title("整篇都没有标题\n只有正文\n", "无标题文档")
    if not secs2 or "整篇都没有标题" not in _joined(secs2):
        problems.append("整篇没有标题时内容被丢了")

    # 3. 没有前言：不该凭空多出一个空段
    secs3, _ = step2_split_by_title("# 只有标题\n正文\n", "某文档")
    if len(secs3) != 1:
        problems.append(f"无前言时应只有 1 段，实际 {len(secs3)}")
    if any(not (s.get("content") or "").strip() for s in secs3):
        problems.append("产生了空段落")
    return problems


PURE_CHECKS = [
    ("_check_heading_path", _check_heading_path),
    ("_check_preamble_kept", _check_preamble_kept),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_document_split_pure(name, fn, assert_passed):
    assert_passed(fn)
