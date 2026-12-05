"""手工联调脚本：原 app/importing/nodes/node_pdf_to_md.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.importing.nodes.node_pdf_to_md as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# 生产模块已不保留这些导入（D46），脚本自行声明
import os

from app.importing.state import create_default_state


logger.info(f"[{NODE_NAME}] [__main__] ===== 开始node_pdf_to_md节点单元测试 =====")

from app.utils.path_util import PROJECT_ROOT
logger.info(f"[{NODE_NAME}] [__main__] 测试获取根地址：{PROJECT_ROOT}")

test_pdf_name = os.path.join("doc", "hak180使用说明书.pdf")
test_pdf_path = os.path.join(PROJECT_ROOT, test_pdf_name)

# 构造测试状态
test_state = create_default_state(
    task_id="test_pdf2md_task_001",
    pdf_path=test_pdf_path,
    local_dir=os.path.join(PROJECT_ROOT, "output")
)

node_pdf_to_md(test_state)

logger.info(f"[{NODE_NAME}] [__main__] ===== 结束node_pdf_to_md节点单元测试 =====")
