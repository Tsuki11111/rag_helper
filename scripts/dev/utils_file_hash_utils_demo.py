"""手工联调脚本：原 app/utils/file_hash_utils.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.utils.file_hash_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""本地测试：对指定文件计算哈希"""
import sys as _sys
if len(_sys.argv) > 1:
    logger.info(calc_file_hash(_sys.argv[1]))
else:
    logger.info("用法：python -m app.utils.file_hash_utils <文件路径>")
