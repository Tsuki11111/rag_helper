"""app.utils.auth_utils 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.utils.auth_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_auth_required() -> list:
    """
    回归用例：**受保护接口必须挡住没密钥 / 坏密钥的调用**（要 Mongo）

    这里只断言认证层：没密钥要拒、坏密钥要拒、有效密钥要放行。
    数据隔离层面的越权（A 读 B 的会话）由 HTTP 会话归属校验负责，
    见 `tests/unit/test_session_user_resolution.py`。

    :return: 问题描述列表，空表示通过
    """
    problems = []
    from app.clients.mongo_user_clients import get_user_tool

    # ① 没带密钥
    try:
        current_tenant(authorization=None, kb_session=None)
        problems.append("没带密钥竟然通过了")
    except HTTPException as e:
        if e.status_code != 401:
            problems.append(f"没带密钥应 401，实得 {e.status_code}")

    # ② 密钥无效 / 已撤销
    try:
        current_tenant(authorization="Bearer 这个密钥不可能存在", kb_session=None)
        problems.append("无效密钥竟然通过了")
    except HTTPException as e:
        if e.status_code != 401:
            problems.append(f"无效密钥应 401，实得 {e.status_code}")

    # ③ 有效密钥要放行 —— 临时建一个用户，用完撤销（别动用户自己的密钥）
    from app.clients.mongo_user_clients import create_user, get_user_tool
    name = "selftest_auth"
    try:
        get_user_tool().collection.delete_many({"name": name})   # 清掉上次残留
        raw_key = create_user(name, role="viewer", tenant_id="t_selftest")["raw_key"]
        user = current_tenant(authorization=f"Bearer {raw_key}", kb_session=None)
        if not user or not user.get("tenant_id"):
            problems.append(f"有效密钥没返回租户标识：{user!r}")
        if not user or not user.get("user_id"):
            problems.append(f"有效密钥没返回 user_id：{user!r}")
    except Exception as e:
        problems.append(f"有效密钥这条路抛异常：{type(e).__name__}: {e}")
    finally:
        try:
            # **删掉**，不是只 `revoke_user` —— 撤销只是打个标记，那会在用户的 `users`
            # 表里留一条名为 `selftest_auth` 的垃圾记录（踩过：跑完回归后表里多一条）
            get_user_tool().collection.delete_many({"name": name})
        except Exception:
            pass
    return problems


MONGO_CHECKS = [
    ("_check_auth_required", _check_auth_required),
]

@pytest.mark.regression
@pytest.mark.integration
@pytest.mark.parametrize("name,fn", MONGO_CHECKS, ids=[n for n, _ in MONGO_CHECKS])
def test_auth_utils_mongo(name, fn, mongo_ready, assert_passed):
    assert_passed(fn)
