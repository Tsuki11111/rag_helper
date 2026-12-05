"""手工联调脚本：原 app/agent/capabilities/product_kb/domain/state.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.agent.capabilities.product_kb.domain.state as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


state = create_query_default_state(
    session_id="test_001",
    original_query="华为P60怎么样?",
    is_stream=False
)
print("初始化状态：", state)

# 复制状态
new_state = copy_query_state(
    state,
    original_query="修改后的问题"
)
print("复制后的状态：", new_state)
