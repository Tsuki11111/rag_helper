"""手工联调脚本：原 app/importing/nodes/node_md_img.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.importing.nodes.node_md_img as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""本地测试入口：单独运行该文件时，执行MD图片处理全流程测试"""
from app.utils.path_util import PROJECT_ROOT
logger.info(f"[{NODE_NAME}] [__main__] 本地测试 - 项目根目录：{PROJECT_ROOT}")

# 测试MD文件路径（需手动将测试文件放入对应目录）
test_md_name = os.path.join(r"output\hak180使用说明书", "hak180使用说明书.md")
test_md_path = os.path.join(PROJECT_ROOT, test_md_name)

# 校验测试文件是否存在
if not os.path.exists(test_md_path):
    logger.error(f"[{NODE_NAME}] [__main__] 本地测试 - 测试文件不存在：{test_md_path}")
    logger.info(f"[{NODE_NAME}] [__main__] 请检查文件路径，或手动将测试MD文件放入项目根目录的output目录下")
else:
    # 构造测试状态对象，模拟流程入参
    test_state = {
        "md_path": test_md_path,
        "task_id": "test_task_123456",
        "md_content": ""
    }
    logger.info(f"[{NODE_NAME}] [__main__] 开始本地测试 - MD图片处理全流程")
    # 执行核心处理流程
    result_state = node_md_img(test_state)
